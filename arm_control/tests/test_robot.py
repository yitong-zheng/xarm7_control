"""替换 SDK 和上报事件，所有用例均离线执行。"""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime
from pathlib import Path
from unittest.mock import call, patch

from arm_control.__main__ import main

from arm_control import ArmController, ArmError


class ControllerTest(unittest.TestCase):
    def setUp(self):
        # 模拟测量值只写到本次测试的临时目录。
        self.payloads = (
            Path(self.enterContext(tempfile.TemporaryDirectory())) / "payloads"
        )
        self.enterContext(patch("arm_control.payloads.PAYLOADS_DIR", self.payloads))
        self.sdk = self.enterContext(patch("arm_control.robot.XArmAPI")).return_value
        self.report = self.enterContext(patch("arm_control.robot.Event")).return_value
        self.sleep = self.enterContext(patch("arm_control.robot.sleep"))
        self.report.wait.return_value = True
        self.configure_idle_arm()

    def configure_idle_arm(self):
        self.sdk.configure_mock(
            connected=True,
            axis=7,
            device_type=7,
            version_number=(2, 8, 2),
            is_simulation_robot=False,
            mode=0,
            teach_sensitivity=3,
            gravity_direction=[0, 0, -1],
            only_check_result=0,
            motor_enable_states=[1] * 7 + [0],
            motor_brake_states=[1] * 7 + [0],
        )
        self.sdk.get_state.return_value = (0, 2)
        self.sdk.get_cmdnum.return_value = (0, 0)
        self.sdk.get_err_warn_code.return_value = (0, [0, 0])
        self.sdk.get_servo_angle.return_value = (0, [0.0] * 7)
        self.sdk.get_position.return_value = (0, [200, 0, 120, 180, 0, 0])
        self.sdk.is_joint_limit.return_value = (0, False)
        self.sdk.set_state.return_value = 0
        self.sdk.set_servo_angle.return_value = 0

    def assert_read_only(self):
        allowed = ("connect", "disconnect", "register_report_callback")
        for name, _, _ in self.sdk.method_calls:
            self.assertTrue(
                name.startswith("get_") or name in allowed,
                f"出现非读取调用 {name}",
            )

    def test_status_and_already_ready_do_not_write(self):
        with ArmController() as arm:
            self.assertEqual(arm.status().tcp_mm_deg[0], 200)
            self.assertEqual(arm.ready().state, 2)
        self.sdk.get_servo_angle.assert_called_with(is_real=True, is_radian=False)
        self.sdk.disconnect.assert_called_once()
        self.assert_read_only()

    def set_drive_feedback(self, enabled):
        # 保留位故意与七轴相反，确保程序只判定 J1 到 J7。
        self.sdk.motor_enable_states = [int(enabled)] * 7 + [int(not enabled)]
        self.sdk.motor_brake_states = self.sdk.motor_enable_states.copy()

    def test_cli_enable_from_stopped_only_switches_motors(self):
        self.set_drive_feedback(False)
        self.sdk.get_state.return_value = (0, 4)

        def switch(enable):
            self.set_drive_feedback(enable)
            self.sdk.get_state.return_value = (0, 5)
            return 0

        self.sdk.motion_enable.side_effect = switch
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(main(["enable", "--ip", "192.168.1.208"]), 0)
        self.sdk.motion_enable.assert_called_once_with(enable=True)
        self.assertIn("1 1 1 1 1 1 1", output.getvalue())
        self.sdk.set_mode.assert_not_called()
        self.sdk.set_state.assert_not_called()
        self.sdk.set_servo_attach.assert_not_called()
        self.sdk.set_servo_angle.assert_not_called()

    def test_cli_disable_waits_for_brake_feedback(self):
        def switch(enable):
            self.sdk.motor_enable_states = [int(enable)] * 7
            self.sdk.get_state.return_value = (0, 4)
            return 0

        def next_frame(_):
            if self.sdk.motion_enable.called:
                self.sdk.motor_brake_states = [0] * 7

        self.sdk.motion_enable.side_effect = switch
        self.sleep.side_effect = next_frame
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(main(["disable"]), 0)
        self.sdk.motion_enable.assert_called_once_with(enable=False)
        self.assertEqual(output.getvalue().count("0 0 0 0 0 0 0"), 2)
        self.sdk.set_servo_detach.assert_not_called()
        self.sdk.set_state.assert_not_called()
        self.sdk.set_mode.assert_not_called()
        self.sdk.set_servo_angle.assert_not_called()

    def test_matching_drive_feedback_skips_repeated_commands(self):
        with ArmController() as arm:
            self.assertTrue(arm.enable().enabled)
            self.set_drive_feedback(False)
            status = arm.disable()
            self.assertEqual(status.motor_enable_states, (0,) * 7)
            self.assertEqual(status.motor_brake_states, (0,) * 7)
        self.assert_read_only()

    def test_disable_rejects_partial_motor_or_brake_confirmation(self):
        for field in ("motor_enable_states", "motor_brake_states"):
            with self.subTest(field=field):
                self.set_drive_feedback(True)
                self.sdk.motion_enable.reset_mock()

                def partial_feedback(enable, field=field):
                    self.set_drive_feedback(enable)
                    getattr(self.sdk, field)[6] = 1
                    return 0

                self.sdk.motion_enable.side_effect = partial_feedback
                with (
                    patch("arm_control.robot.monotonic", side_effect=[0, 4]),
                    ArmController() as arm,
                    self.assertRaisesRegex(ArmError, "未确认"),
                ):
                    arm.disable()
                self.sdk.motion_enable.assert_called_once_with(enable=False)

    def test_drive_switch_rejects_unsafe_or_incomplete_feedback(self):
        for changes in (
            {"mode": 2},
            {"is_simulation_robot": True},
            {"get_state.return_value": (0, 1)},
            {"get_state.return_value": (0, 3)},
            {"get_cmdnum.return_value": (0, 1)},
            {"get_err_warn_code.return_value": (0, [23, 0])},
            {"motor_brake_states": [1] * 6},
            {"motor_enable_states": [1] * 6 + [2]},
        ):
            with self.subTest(changes=changes):
                self.configure_idle_arm()
                self.sdk.configure_mock(**changes)
                with ArmController() as arm, self.assertRaises(ArmError):
                    arm.disable()
        self.assert_read_only()

    def test_enable_rechecks_stationary_and_does_not_clear_faults(self):
        self.set_drive_feedback(False)
        self.sdk.get_servo_angle.side_effect = [(0, [0] * 7), (0, [0.1] * 7)]
        with ArmController() as arm, self.assertRaises(ArmError):
            arm.enable()
        self.assert_read_only()

    def test_sdk_rejection_does_not_retry_or_force_brakes(self):
        self.sdk.motion_enable.return_value = 9
        with ArmController() as arm, self.assertRaisesRegex(ArmError, "返回码 9"):
            arm.disable()
        self.sdk.motion_enable.assert_called_once_with(enable=False)
        self.sdk.set_servo_detach.assert_not_called()
        self.sdk.disconnect.assert_called_once()

    def test_ready_only_sets_state_once_and_waits_for_feedback(self):
        self.sdk.get_state.side_effect = [(0, 5), (0, 5), (0, 0), (0, 2)]
        with ArmController() as arm:
            self.assertEqual(arm.ready().state, 2)
        self.sdk.set_state.assert_called_once_with(state=0)
        self.sdk.motion_enable.assert_not_called()
        self.sdk.set_mode.assert_not_called()
        self.sdk.set_servo_angle.assert_not_called()

    def test_cli_ready_from_stopped_after_enable(self):
        # 使能和松闸已确认，控制器仍上报停止。请求后有一帧旧反馈。
        self.sdk.get_state.side_effect = [(0, 4), (0, 4), (0, 4), (0, 2)]
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(main(["ready"]), 0)
        self.assertIn("状态 2 (READY)", output.getvalue())
        self.sdk.set_state.assert_called_once_with(state=0)
        self.sdk.motion_enable.assert_not_called()
        self.sdk.clean_error.assert_not_called()
        self.sdk.set_mode.assert_not_called()
        self.sdk.set_servo_angle.assert_not_called()

    def test_persistent_stop_is_not_retried(self):
        self.sdk.get_state.return_value = (0, 4)
        with (
            patch("arm_control.robot.monotonic", side_effect=[0, 3]),
            ArmController() as arm,
            self.assertRaisesRegex(ArmError, "未确认"),
        ):
            arm.ready()
        self.sdk.set_state.assert_called_once_with(state=0)

    def test_new_stop_during_ready_precheck_is_not_overridden(self):
        self.sdk.get_state.side_effect = [(0, 5), (0, 4)]
        with ArmController() as arm, self.assertRaises(ArmError):
            arm.ready()
        self.assert_read_only()

    def test_ready_refuses_unsafe_states(self):
        cases = [
            {"get_state.return_value": (0, 1)},
            {"get_state.return_value": (0, 3)},
            {
                "get_state.return_value": (0, 4),
                "get_err_warn_code.return_value": (0, [23, 0]),
            },
            {"get_state.return_value": (0, 4), "motor_enable_states": [0] * 7},
            {"get_state.return_value": (0, 4), "motor_brake_states": [0] * 7},
            {"get_cmdnum.return_value": (0, 1)},
            {"get_err_warn_code.return_value": (0, [23, 0])},
            {"get_err_warn_code.return_value": (0, [0, 2])},
            {"motor_enable_states": [1] * 6 + [0]},
            {"motor_brake_states": [0] + [1] * 6},
            {"mode": 2},
            {"axis": 6},
            {"is_simulation_robot": True},
        ]
        for changes in cases:
            with self.subTest(changes=changes):
                self.configure_idle_arm()
                self.sdk.get_state.return_value = (0, 5)
                self.sdk.configure_mock(**changes)
                with ArmController() as arm, self.assertRaises(ArmError):
                    arm.ready()
        self.assert_read_only()

    def test_no_live_report_and_failed_read_are_not_ignored(self):
        with ArmController() as arm:
            self.report.wait.return_value = False
            with self.assertRaises(ArmError):
                arm.ready()
            self.report.wait.return_value = True
            self.sdk.get_servo_angle.return_value = (-1, [0.0] * 7)
            with self.assertRaisesRegex(ArmError, "get_servo_angle"):
                arm.ready()
        self.assert_read_only()

    def test_failed_ready_does_not_retry(self):
        self.sdk.get_state.return_value = (0, 5)
        self.sdk.set_state.return_value = 9
        with self.assertRaisesRegex(ArmError, "返回码 9"), ArmController() as arm:
            arm.ready()
        self.sdk.set_state.assert_called_once_with(state=0)
        self.sdk.disconnect.assert_called_once()

    def simulate_mode_changes(self):
        def set_sensitivity(value):
            self.sdk.teach_sensitivity = value
            self.sdk.get_state.return_value = (0, 5)
            return 0

        def set_mode(mode, detection_param=0):
            self.sdk.mode = mode
            self.sdk.get_state.return_value = (0, 5)
            return 0

        def set_state(state):
            self.assertEqual(state, 0)
            self.sdk.get_state.return_value = (0, 2)
            return 0

        self.sdk.set_teach_sensitivity.side_effect = set_sensitivity
        self.sdk.set_mode.side_effect = set_mode
        self.sdk.set_state.side_effect = set_state

    def test_cli_freedrive_and_exit(self):
        self.simulate_mode_changes()
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(main(["freedrive", "--sensitivity", "5"]), 0)
            self.assertEqual(main(["freedrive", "--off"]), 0)
        self.assertIn("模式 2 (零力拖动)", output.getvalue())
        self.assertIn("手动灵敏度 5 档", output.getvalue())
        self.assertIn("模式 0 (位置控制)", output.getvalue())
        writes = [c for c in self.sdk.method_calls if c[0].startswith("set_")]
        self.assertEqual(
            writes,
            [
                call.set_teach_sensitivity(5),
                call.set_mode(2, detection_param=0),
                call.set_state(state=0),
                call.set_mode(0),
                call.set_state(state=0),
            ],
        )
        self.sdk.motion_enable.assert_not_called()
        self.sdk.save_conf.assert_not_called()

    def test_freedrive_preserves_current_level_and_skips_reentry(self):
        self.simulate_mode_changes()
        self.sdk.teach_sensitivity = 1
        with ArmController() as arm:
            self.assertEqual(arm.freedrive().teach_sensitivity, 1)
            self.assertEqual(arm.freedrive(1).mode, 2)
            with self.assertRaisesRegex(ArmError, "--off"):
                arm.freedrive(3)
            with self.assertRaises(ArmError):
                arm.ready()
        self.sdk.set_mode.assert_called_once_with(2, detection_param=0)
        self.sdk.set_teach_sensitivity.assert_not_called()
        self.sdk.set_state.assert_called_once_with(state=0)

    def test_freedrive_invalid_arguments_do_not_connect(self):
        for args in (
            ["--sensitivity", "0"],
            ["--sensitivity", "6"],
            ["--sensitivity", "2.5"],
            ["--off", "--sensitivity", "2"],
        ):
            with (
                self.subTest(args=args),
                redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit),
            ):
                main(["freedrive", *args])
        self.sdk.connect.assert_not_called()

    def test_freedrive_rejects_unready_or_unsafe_input_before_writes(self):
        with ArmController() as arm:
            for value in (0, 6, 2.5, True):
                with self.subTest(value=value), self.assertRaises(ValueError):
                    arm.freedrive(value)
            for changes in (
                {"mode": 1},
                {"get_state.return_value": (0, 4)},
                {"get_state.return_value": (0, 5)},
                {"get_cmdnum.return_value": (0, 1)},
                {"motor_enable_states": [0] * 7},
                {"motor_brake_states": [0] * 7},
                {"get_err_warn_code.return_value": (0, [0, 1])},
            ):
                self.configure_idle_arm()
                self.sdk.configure_mock(**changes)
                with self.subTest(changes=changes), self.assertRaises(ArmError):
                    arm.freedrive(4)
        self.assert_read_only()

    def test_unconfirmed_sensitivity_never_switches_mode(self):
        self.sdk.set_teach_sensitivity.return_value = 0
        with (
            patch("arm_control.robot.monotonic", side_effect=[0, 3]),
            ArmController() as arm,
            self.assertRaisesRegex(ArmError, "未确认"),
        ):
            arm.freedrive(4)
        self.sdk.set_teach_sensitivity.assert_called_once_with(4)
        self.sdk.set_mode.assert_not_called()
        self.sdk.set_state.assert_not_called()

    def test_unconfirmed_mode_never_requests_ready(self):
        self.sdk.set_mode.return_value = 0
        with (
            patch("arm_control.robot.monotonic", side_effect=[0, 3]),
            ArmController() as arm,
            self.assertRaisesRegex(ArmError, "未确认"),
        ):
            arm.freedrive()
        self.sdk.set_mode.assert_called_once_with(2, detection_param=0)
        self.sdk.set_state.assert_not_called()

    def test_stop_during_freedrive_switch_is_not_cleared(self):
        def stop(mode, detection_param=0):
            self.sdk.mode = mode
            self.sdk.get_state.return_value = (0, 4)
            return 0

        self.sdk.set_mode.side_effect = stop
        with ArmController() as arm, self.assertRaises(ArmError):
            arm.freedrive()
        self.sdk.set_mode.assert_called_once()
        self.sdk.set_state.assert_not_called()

    def test_freedrive_does_not_report_success_without_ready_feedback(self):
        self.simulate_mode_changes()
        self.sdk.set_state.side_effect = None  # 返回码为 0，实际仍为状态 5
        with (
            patch("arm_control.robot.monotonic", side_effect=[0, 0, 3]),
            ArmController() as arm,
            self.assertRaisesRegex(ArmError, "未确认"),
        ):
            arm.freedrive()
        self.sdk.set_state.assert_called_once_with(state=0)

    def test_freedrive_exit_requires_stationary_arm(self):
        self.sdk.mode = 2
        self.sdk.get_servo_angle.side_effect = [(0, [0] * 7), (0, [0.15] * 7)]
        with ArmController() as arm, self.assertRaises(ArmError):
            arm.exit_freedrive()
        self.assert_read_only()

    def test_cli_jog_defaults_to_preview(self):
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(main(["jog", "--joint", "7", "--delta", "-0.5"]), 0)
        self.assertIn("仅预览", output.getvalue())
        self.assertIn("J7 = -0.5000°", output.getvalue())
        self.assert_read_only()

    def test_invalid_steps_never_move(self):
        with ArmController() as arm:
            for joint, step in [(0, 1), (8, 1), (1, 0), (1, 1.1), (1, float("nan"))]:
                with (
                    self.subTest(joint=joint, step=step),
                    self.assertRaises(ValueError),
                ):
                    arm.jog(joint, step, execute=True)
        self.assert_read_only()

    def test_jog_does_not_enable_or_override_a_limit(self):
        with ArmController() as arm:
            self.sdk.get_state.return_value = (0, 5)
            with self.assertRaises(ArmError):
                arm.jog(7, 1, execute=True)
            self.sdk.get_state.return_value = (0, 2)
            self.sdk.is_joint_limit.return_value = (0, True)
            with self.assertRaises(ArmError):
                arm.jog(7, 1, execute=True)
        self.sdk.set_state.assert_not_called()
        self.sdk.set_servo_angle.assert_not_called()

    def test_drift_during_recheck_blocks_command(self):
        self.sdk.get_servo_angle.side_effect = [(0, [0] * 7), (0, [0.2] * 7)]
        with ArmController() as arm, self.assertRaises(ArmError):
            arm.jog(7, 1, execute=True)
        self.sdk.set_servo_angle.assert_not_called()

    def test_explicit_jog_only_moves_selected_joint(self):
        start = [10] * 7
        target = [10] * 6 + [9.5]
        self.sdk.get_servo_angle.side_effect = [(0, start), (0, start), (0, target)]
        with ArmController() as arm:
            self.assertEqual(arm.jog(7, -0.5, execute=True), 9.5)
        self.sdk.is_joint_limit.assert_called_once_with(target, is_radian=False)
        self.sdk.set_servo_angle.assert_called_once_with(
            angle=[0.0] * 6 + [-0.5],
            relative=True,
            is_radian=False,
            speed=1.0,
            mvacc=5.0,
            wait=True,
            timeout=10,
        )
        self.sdk.set_state.assert_not_called()

    def test_motion_timeout_requests_stop_without_retry(self):
        self.sdk.set_servo_angle.return_value = 100
        with self.assertRaises(ArmError), ArmController() as arm:
            arm.jog(1, 1, execute=True)
        self.sdk.set_servo_angle.assert_called_once()
        self.sdk.set_state.assert_called_once_with(state=4)
        self.sdk.disconnect.assert_called_once()

    def test_home_preview_loads_config_and_override_without_connecting(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        config = Path(folder) / "home.toml"
        config.write_text("joints_deg = [0, -2, 0, 4, 0, 6, 0]")
        self.enterContext(patch("arm_control.robot.HOME_CONFIG", config))
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(main(["home"]), 0)
            self.assertEqual(main(["home", "--joints", *["0"] * 7]), 0)
        self.assertIn("0.0 -2.0 0.0 4.0 0.0 6.0 0.0", output.getvalue())
        self.assertIn("0.0 0.0 0.0 0.0 0.0 0.0 0.0", output.getvalue())
        self.assertEqual(ArmController().home(), (0, -2, 0, 4, 0, 6, 0))
        self.sdk.connect.assert_not_called()
        self.assert_read_only()

    def test_invalid_home_never_falls_back_to_zero(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        config = Path(folder) / "home.toml"
        self.enterContext(patch("arm_control.robot.HOME_CONFIG", config))
        for text in (
            "",
            "joints_deg = [1]",
            "joints_deg = [0,0,0,0,0,0,nan]",
            "joints_deg = [true,0,0,0,0,0,0]",
            "joints_deg = [",
        ):
            config.write_text(text)
            with self.subTest(text=text), redirect_stderr(io.StringIO()):
                self.assertEqual(main(["home", "--execute"]), 1)
        self.sdk.connect.assert_not_called()

    def test_cli_home_checks_path_then_moves_to_absolute_joints(self):
        target = [0, -2, 0, 4, 0, 6, 0]
        self.sdk.get_servo_angle.side_effect = [(0, [0.0] * 7)] * 3 + [(0, target)]
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(
                main(["home", "--joints", *map(str, target), "--execute"]), 0
            )
        self.assertIn("HOME 已到位", output.getvalue())
        self.sdk.is_joint_limit.assert_called_once_with(target, is_radian=False)
        params = {
            "angle": target,
            "relative": False,
            "is_radian": False,
            "speed": 5.0,
            "mvacc": 10.0,
        }
        self.assertEqual(
            self.sdk.set_servo_angle.call_args_list,
            [
                call(**params, only_check_type=1, wait=False),
                call(**params, wait=True, timeout=180),
            ],
        )
        self.sdk.motion_enable.assert_not_called()
        self.sdk.system_control.assert_not_called()
        self.sdk.set_state.assert_not_called()

    def test_home_already_at_target_sends_nothing(self):
        with ArmController() as arm:
            self.assertEqual(arm.home([0] * 7, execute=True), (0,) * 7)
        self.assert_read_only()

    def test_home_rejects_unready_unsupported_or_limited_target(self):
        for changes in (
            {"mode": 2},
            {"get_state.return_value": (0, 4)},
            {"motor_enable_states": [0] * 7},
            {"version_number": (1, 10, 0)},
            {"is_joint_limit.return_value": (0, True)},
        ):
            with self.subTest(changes=changes):
                self.configure_idle_arm()
                self.sdk.configure_mock(**changes)
                with ArmController() as arm, self.assertRaises(ArmError):
                    arm.home([1] * 7, execute=True)
        self.sdk.set_servo_angle.assert_not_called()
        self.sdk.set_state.assert_not_called()

    def test_home_path_rejection_prevents_execution(self):
        self.sdk.only_check_result = 21
        with ArmController() as arm, self.assertRaisesRegex(ArmError, "路径预检"):
            arm.home([1] * 7, execute=True)
        self.sdk.set_servo_angle.assert_called_once()
        self.assertEqual(
            self.sdk.set_servo_angle.call_args.kwargs["only_check_type"], 1
        )
        self.sdk.set_state.assert_not_called()

    def test_home_rechecks_start_position_after_preflight(self):
        self.sdk.get_servo_angle.side_effect = [
            (0, [0.0] * 7),
            (0, [0.0] * 7),
            (0, [0.0] * 6 + [0.1]),
        ]
        with ArmController() as arm, self.assertRaisesRegex(ArmError, "关节角发生变化"):
            arm.home([1] * 7, execute=True)
        self.sdk.set_servo_angle.assert_called_once()
        self.assertEqual(
            self.sdk.set_servo_angle.call_args.kwargs["only_check_type"], 1
        )
        self.sdk.set_state.assert_not_called()

    def test_home_motion_timeout_stops_without_retry(self):
        self.sdk.set_servo_angle.side_effect = [0, 100]
        with ArmController() as arm, self.assertRaisesRegex(ArmError, "返回码 100"):
            arm.home([1] * 7, execute=True)
        self.assertEqual(self.sdk.set_servo_angle.call_count, 2)
        self.sdk.set_state.assert_called_once_with(state=4)

    def test_home_requires_every_axis_to_reach_target(self):
        with ArmController() as arm, self.assertRaisesRegex(ArmError, "关节角回读"):
            arm.home([0] * 6 + [0.2], execute=True)
        self.sdk.system_control.assert_not_called()
        self.sdk.motion_enable.assert_not_called()

    def test_identify_load_requires_explicit_execution(self):
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(main(["identify-load"]), 0)
            self.assertEqual(main(["identify-load", "--name", "JODELL gripper"]), 0)
        self.assertIn("jodell_gripper/history.jsonl", output.getvalue())
        self.assertFalse(self.payloads.exists())
        self.assertIn("未连接控制盒", output.getvalue())
        self.assertIn("--execute", output.getvalue())
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            main(["identify-load", "--exec"])
        arm = ArmController()
        for execute in (False, 1, "yes"):
            with self.subTest(execute=execute), self.assertRaises(ValueError):
                arm.identify_load(execute=execute)
        self.sdk.connect.assert_not_called()
        self.assert_read_only()

    def test_cli_identifies_load_with_current_without_setting_or_calibrating(self):
        def identify():
            report = self.sdk.register_iden_progress_changed_callback.call_args.args[0]
            report({"progress": 25})
            return 0, [0.8123, -2.5, 3.25, 48.125]

        self.sdk.iden_tcp_load.side_effect = identify
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(main(["identify-load", "--execute"]), 0)
        self.assertIn("辨识进度 25", output.getvalue())
        self.assertIn("0.8123 kg", output.getvalue())
        self.assertIn("mm） -2.500 3.250 48.125", output.getvalue())
        self.assertIn("未写入负载参数", output.getvalue())
        history = self.payloads / "unassigned/history.jsonl"
        self.assertEqual(json.loads(history.read_text())["payload_id"], "unassigned")
        self.sdk.iden_tcp_load.assert_called_once_with()
        report = self.sdk.register_iden_progress_changed_callback.call_args.args[0]
        self.sdk.release_iden_progress_changed_callback.assert_called_once_with(report)
        self.sdk.disconnect.assert_called_once()
        for name, _, _ in self.sdk.method_calls:
            self.assertTrue(
                name.startswith(("get_", "register_", "release_"))
                or name in ("connect", "disconnect", "iden_tcp_load"),
                f"辨识时出现意外调用 {name}",
            )

    def test_identify_load_appends_by_name_and_preserves_profile(self):
        directory = self.payloads / "jodell_gripper"
        directory.mkdir(parents=True)
        profile = directory / "profile.json"
        original = '{"name":"JODELL gripper","mass_kg":null}'
        profile.write_text(original)
        self.sdk.iden_tcp_load.side_effect = [
            (0, [0.51234567, -2.12345, 3, 44]),
            (0, [0.51, 0, 0, 44]),
            (0, [0.99, 1, 2, 3]),
        ]
        with redirect_stdout(io.StringIO()) as output:
            for name in ("JODELL gripper", "jodell_gripper", "another_tool"):
                self.assertEqual(
                    main(["identify-load", "--name", name, "--execute"]), 0
                )
        history = directory / "history.jsonl"
        self.assertIn(str(history), output.getvalue())
        first, second = map(json.loads, history.read_text().splitlines())
        self.assertEqual(first["payload_id"], "jodell_gripper")
        self.assertEqual(first["mass_kg"], 0.51234567)
        self.assertEqual(first["center_mm"], [-2.12345, 3, 44])
        self.assertEqual(first["frame"], "flange")
        self.assertEqual(first["robot"], "xArm7")
        self.assertEqual(first["firmware"], "2.8.2")
        self.assertEqual(first["method"], "iden_tcp_load")
        self.assertIsNotNone(datetime.fromisoformat(first["recorded_at"]).tzinfo)
        self.assertEqual(second["mass_kg"], 0.51)
        other = self.payloads / "another_tool/history.jsonl"
        self.assertEqual(json.loads(other.read_text())["mass_kg"], 0.99)
        self.assertEqual(profile.read_text(), original)
        self.sdk.set_tcp_load.assert_not_called()
        self.sdk.save_conf.assert_not_called()

    def test_bad_record_destination_prevents_connection(self):
        (self.payloads / "blocked/history.jsonl").mkdir(parents=True)
        (self.payloads / "link").symlink_to(
            self.payloads.parent, target_is_directory=True
        )
        for name in ("", "..", "../tool", "/tmp/tool", "tool/one", "blocked", "link"):
            with (
                self.subTest(name=name),
                redirect_stderr(io.StringIO()),
                redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(
                    main(["identify-load", "--name", name, "--execute"]), 1
                )
        self.sdk.connect.assert_not_called()
        self.sdk.iden_tcp_load.assert_not_called()

    def test_failed_save_reports_measurement_without_repeating_identification(self):
        self.sdk.iden_tcp_load.return_value = (0, [0.6234567, 1, 2, 3])
        with (
            patch("arm_control.payloads.os.fsync", side_effect=OSError("disk full")),
            redirect_stdout(io.StringIO()),
            redirect_stderr(io.StringIO()) as err,
        ):
            self.assertEqual(main(["identify-load", "--name", "tool", "--execute"]), 1)
        self.assertIn("辨识已完成", err.getvalue())
        self.assertIn("0.6234567", err.getvalue())
        self.sdk.iden_tcp_load.assert_called_once_with()
        self.sdk.set_state.assert_not_called()

    def test_identify_load_rejects_wrong_mount_or_unsafe_state(self):
        for changes in (
            {"gravity_direction": [0, 0, 1]},
            {"gravity_direction": [0, -1, 0]},
            {"gravity_direction": None},
            {"mode": 2},
            {"get_state.return_value": (0, 4)},
            {"get_state.return_value": (0, 5)},
            {"get_cmdnum.return_value": (0, 1)},
            {"motor_enable_states": [0] * 7},
            {"motor_brake_states": [0] * 7},
            {"get_err_warn_code.return_value": (0, [0, 1])},
            {"is_simulation_robot": True},
            {"version_number": (1, 7, 99)},
        ):
            self.configure_idle_arm()
            self.sdk.configure_mock(**changes)
            with (
                self.subTest(changes=changes),
                ArmController() as arm,
                self.assertRaises(ArmError),
            ):
                arm.identify_load(execute=True)
        self.assert_read_only()

    def test_identify_load_rechecks_stationarity_before_request(self):
        self.sdk.get_servo_angle.side_effect = [(0, [0] * 7), (0, [0.1] * 7)]
        with ArmController() as arm, self.assertRaisesRegex(ArmError, "关节角发生变化"):
            arm.identify_load(execute=True)
        self.assert_read_only()

    def test_identify_load_postcheck_does_not_request_ready(self):
        self.sdk.iden_tcp_load.return_value = (0, [0.42, 0.1, -2.0, 40.0])
        self.sdk.get_state.side_effect = [(0, 2), (0, 2), (0, 5), (0, 5)]
        with ArmController() as arm:
            self.assertEqual(arm.identify_load(execute=True), (0.42, 0.1, -2.0, 40.0))
        self.sdk.set_state.assert_not_called()
        self.sdk.set_tcp_load.assert_not_called()
        self.sdk.register_iden_progress_changed_callback.assert_not_called()

    def test_identify_load_rejects_postcheck_fault(self):
        self.sdk.iden_tcp_load.return_value = (0, [0.42, 0, 0, 40])
        self.sdk.get_err_warn_code.side_effect = [(0, [0, 0])] * 2 + [(0, [31, 0])]
        with ArmController() as arm, self.assertRaisesRegex(ArmError, "错误 31"):
            arm.identify_load(execute=True)
        self.sdk.iden_tcp_load.assert_called_once_with()
        self.sdk.set_tcp_load.assert_not_called()
        self.sdk.clean_error.assert_not_called()

    def test_identify_load_rejects_invalid_results(self):
        for result in (
            None,
            [1, 2],
            [0, 0, 0, float("nan")],
            [-1, 1, 2, 3],
            [True, 0, 0, 0],
        ):
            self.sdk.iden_tcp_load.return_value = (0, result)
            with (
                self.subTest(result=result),
                ArmController() as arm,
                self.assertRaisesRegex(ArmError, "结果无效"),
            ):
                arm.identify_load(execute=True)
        self.sdk.set_tcp_load.assert_not_called()

    def test_identify_load_exposes_failure_to_stop_without_retrying(self):
        self.sdk.iden_tcp_load.return_value = (100, [])
        self.sdk.set_state.return_value = -1
        with (
            ArmController() as arm,
            self.assertRaisesRegex(
                ArmError, "返回码 100.*软件停止未确认.*返回码 -1.*实体急停"
            ),
        ):
            arm.identify_load(execute=True)
        self.sdk.iden_tcp_load.assert_called_once_with()
        self.sdk.set_state.assert_called_once_with(state=4)

    def test_identify_load_failure_requests_stop_once_and_releases_progress(self):
        for response in (
            (100, [0, 0, 0, 0]),
            TimeoutError("timeout"),
            KeyboardInterrupt(),
        ):
            self.sdk.reset_mock()
            self.sdk.iden_tcp_load.side_effect = [response]
            with (
                self.subTest(response=response),
                redirect_stdout(io.StringIO()) as output,
                redirect_stderr(io.StringIO()) as err,
            ):
                self.assertEqual(main(["identify-load", "--execute"]), 1)
            self.assertIn("已请求软件停止", err.getvalue())
            self.assertNotIn("末端负载质量", output.getvalue())
            self.assertEqual(
                (self.payloads / "unassigned/history.jsonl").read_text(), ""
            )
            self.sdk.iden_tcp_load.assert_called_once_with()
            self.sdk.set_state.assert_called_once_with(state=4)
            report = self.sdk.register_iden_progress_changed_callback.call_args.args[0]
            self.sdk.release_iden_progress_changed_callback.assert_called_once_with(
                report
            )
            self.sdk.disconnect.assert_called_once()
            self.sdk.set_tcp_load.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
