"""通过 UFACTORY Python SDK 调试 xArm7。角度用度，距离用毫米。"""

import tomllib
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from ipaddress import IPv4Address
from math import isfinite
from pathlib import Path
from threading import Event
from time import monotonic, sleep
from typing import Self

from xarm.wrapper import XArmAPI

DEFAULT_IP = "192.168.1.208"
HOME_CONFIG = Path(__file__).with_name("home.toml")
JOINT_TOLERANCE_DEG = 0.05


class ArmError(RuntimeError):
    """SDK 调用失败，或控制器反馈不满足操作条件。"""


def _check(operation: str, code: int) -> None:
    if code != 0:
        raise ArmError(f"{operation} 失败，SDK 返回码 {code}")


def _read(operation: str, result):
    code, value = result
    _check(operation, code)
    return value


def _axis_bits(name: str, values) -> tuple[int, ...]:
    # SDK 上报的第八位为保留位。缺少任何一个关节的反馈都不能判定失能。
    bits = tuple((values or ())[:7])
    if len(bits) != 7 or any(bit not in (0, 1) for bit in bits):
        raise ArmError(f"{name} 的七轴反馈无效，收到 {bits}")
    return bits


@dataclass(frozen=True)
class ArmStatus:
    firmware: tuple[int, ...]
    mode: int
    state: int
    error: int
    warning: int
    queued: int
    motor_enable_states: tuple[int, ...]
    motor_brake_states: tuple[int, ...]
    simulated: bool
    joints_deg: tuple[float, ...]
    tcp_mm_deg: tuple[float, ...]
    teach_sensitivity: int

    @property
    def enabled(self) -> bool:
        return self.motor_enable_states == (1,) * 7

    @property
    def brakes_released(self) -> bool:
        return self.motor_brake_states == (1,) * 7

    def require_idle(
        self,
        allowed_states: tuple[int, ...],
        *,
        allowed_modes: tuple[int, ...] = (0,),
        require_enabled: bool = True,
    ) -> None:
        if self.simulated:
            raise ArmError("控制器处于仿真模式，未操作实机")
        if self.error or self.warning:
            raise ArmError(f"请先排查控制器错误 {self.error} 和警告 {self.warning}")
        if (
            self.mode not in allowed_modes
            or self.state not in allowed_states
            or self.queued != 0
        ):
            raise ArmError(
                f"要求模式 {allowed_modes}、状态 {allowed_states}、空队列。"
                f"实际模式 {self.mode}，状态 {self.state}，排队 {self.queued}"
            )
        if require_enabled and (not self.enabled or not self.brakes_released):
            raise ArmError("七轴未全部使能或抱闸未全部释放，请现场检查")


class ArmController:
    """用 with 管理连接。连接和读取状态不会使能、切换模式或发送运动指令。"""

    def __init__(self, ip: str = DEFAULT_IP):
        self.ip = str(IPv4Address(ip))
        self._arm = XArmAPI(self.ip, is_radian=False, do_not_open=True)
        self._report = Event()

    def __enter__(self) -> Self:
        try:
            self._arm.connect()
            if not self._arm.connected:
                raise ArmError("控制通道未连接")
            self._arm.register_report_callback(lambda _: self._report.set())
        except Exception as exc:
            self._arm.disconnect()
            raise ArmError(f"连接 {self.ip} 失败，{exc}") from exc
        return self

    def __exit__(self, *_) -> None:
        self._arm.disconnect()

    def status(self) -> ArmStatus:
        arm = self._arm
        # 模式、电机和抱闸来自主动上报。每次操作都要等到一帧新数据。
        self._report.clear()
        if not arm.connected or not self._report.wait(timeout=2):
            raise ArmError("未收到新的机械臂状态上报，请检查控制盒连接")
        if (arm.axis, arm.device_type) != (7, 7):
            raise ArmError(
                f"目标设备不是 xArm7，轴数 {arm.axis}，类型 {arm.device_type}"
            )

        joints = _read(
            "get_servo_angle", arm.get_servo_angle(is_real=True, is_radian=False)
        )
        tcp = _read("get_position", arm.get_position(is_radian=False))
        if len(joints) != 7 or len(tcp) != 6 or not all(map(isfinite, (*joints, *tcp))):
            raise ArmError("关节角或 TCP 位姿数据无效")
        error, warning = _read("get_err_warn_code", arm.get_err_warn_code())
        queued = _read("get_cmdnum", arm.get_cmdnum())
        state = _read("get_state", arm.get_state())
        return ArmStatus(
            firmware=self.firmware,
            mode=arm.mode,
            state=state,
            error=error,
            warning=warning,
            queued=queued,
            motor_enable_states=_axis_bits("电机使能", arm.motor_enable_states),
            motor_brake_states=_axis_bits("抱闸", arm.motor_brake_states),
            simulated=arm.is_simulation_robot,
            joints_deg=tuple(joints),
            tcp_mm_deg=tuple(tcp),
            teach_sensitivity=arm.teach_sensitivity,
        )

    def _confirm_stationary(
        self, before: ArmStatus, *, require_enabled: bool = True
    ) -> ArmStatus:
        sleep(0.1)
        now = self.status()
        now.require_idle(
            (before.state,),
            allowed_modes=(before.mode,),
            require_enabled=require_enabled,
        )
        if (
            now.motor_enable_states != before.motor_enable_states
            or now.motor_brake_states != before.motor_brake_states
        ):
            raise ArmError("复查时电机或抱闸状态发生变化，请检查其他控制端")
        if any(abs(a - b) > 0.01 for a, b in zip(before.joints_deg, now.joints_deg)):
            raise ArmError("复查时关节角发生变化，请确认机械臂静止且没有其他控制端")
        return now

    def enable(self) -> ArmStatus:
        """使能全部七个关节，不切换模式或请求运动就绪。"""
        return self._set_enabled(True)

    def disable(self) -> ArmStatus:
        """失能全部七个关节，不单独操控抱闸。"""
        return self._set_enabled(False)

    def _set_enabled(self, enabled: bool) -> ArmStatus:
        current = self.status()
        # 停止状态 4 也可切换驱动器，绝不在此调用 set_state(0) 恢复运动。
        current.require_idle((2, 4, 5), require_enabled=False)
        target = (int(enabled),) * 7
        if current.motor_enable_states != target:
            self._confirm_stationary(current, require_enabled=False)
            _check(
                f"motion_enable({enabled})",
                self._arm.motion_enable(enable=enabled),
            )

        # SDK 返回成功只说明调用完成。等待电机与抱闸分别上报，不重发指令。
        deadline = monotonic() + 3
        while True:
            current = self.status()
            current.require_idle((0, 2, 4, 5), require_enabled=False)
            if (
                current.motor_enable_states == target
                and current.motor_brake_states == target
            ):
                return current
            if monotonic() >= deadline:
                action = "使能并松闸" if enabled else "失能并抱紧"
                raise ArmError(
                    f"未确认七轴全部{action}，请现场核查。J1 到 J7 的反馈"
                    f" 电机={current.motor_enable_states}，抱闸={current.motor_brake_states}"
                )
            sleep(0.05)

    def ready(self) -> ArmStatus:
        """明确请求从停止或待就绪状态恢复。已就绪时不重复写入。"""
        current = self.status()
        current.require_idle((2, 4, 5))
        if current.state == 2:
            return current

        self._confirm_stationary(current)
        return self._request_ready(current)

    def _wait_for_feedback(
        self,
        mode: int,
        *,
        sensitivity: int | None = None,
        previous_mode: int | None = None,
        ready_from: int | None = None,
    ) -> ArmStatus:
        # 模式和灵敏度来自异步上报。只允许等待本次切换前后的模式。
        modes = (mode,) if previous_mode is None else (previous_mode, mode)
        # 只有用户明确从停止状态请求 ready 时，才等待旧的状态 4 消退。
        allowed = (0, 2, 4, 5) if ready_from == 4 else (0, 2, 5)
        expected = (2,) if ready_from is not None else (2, 5)
        deadline = monotonic() + 2
        while True:
            current = self.status()
            current.require_idle(allowed, allowed_modes=modes)
            if (
                current.mode == mode
                and current.state in expected
                and (sensitivity is None or current.teach_sensitivity == sensitivity)
            ):
                return current
            if monotonic() >= deadline:
                raise ArmError(
                    f"未确认控制器反馈。当前模式 {current.mode}，状态 {current.state}，"
                    f"手动灵敏度 {current.teach_sensitivity}，请用 pixi run status 复查"
                )
            sleep(0.05)

    def _request_ready(self, before: ArmStatus) -> ArmStatus:
        _check("set_state(0)", self._arm.set_state(state=0))
        return self._wait_for_feedback(
            before.mode,
            sensitivity=before.teach_sensitivity if before.mode == 2 else None,
            ready_from=before.state,
        )

    def freedrive(self, sensitivity: int | None = None) -> ArmStatus:
        """从就绪的位置模式进入零力拖动，省略灵敏度时保留控制器当前档位。"""
        if sensitivity is not None and (
            type(sensitivity) is not int or not 1 <= sensitivity <= 5
        ):
            raise ValueError("手动灵敏度必须是 1 到 5 的整数")

        current = self.status()
        current.require_idle((2,), allowed_modes=(0, 2))
        if sensitivity is None and current.teach_sensitivity not in range(1, 6):
            raise ArmError("手动灵敏度反馈无效，请检查控制器并明确指定 1 至 5 档")
        if current.mode == 2:
            if sensitivity is not None and sensitivity != current.teach_sensitivity:
                raise ArmError(
                    "请先停止拖动并执行 pixi run freedrive --off，再换档启动"
                )
            return current

        self._confirm_stationary(current)
        if sensitivity is not None and sensitivity != current.teach_sensitivity:
            _check(
                "set_teach_sensitivity", self._arm.set_teach_sensitivity(sensitivity)
            )
            current = self._wait_for_feedback(0, sensitivity=sensitivity)
            self._confirm_stationary(current)

        # 保持官方 SDK 的手动模式运动异常检测开启。
        _check("set_mode(2)", self._arm.set_mode(2, detection_param=0))
        changed = self._wait_for_feedback(
            2, previous_mode=0, sensitivity=current.teach_sensitivity
        )
        return self._request_ready(changed)

    def exit_freedrive(self) -> ArmStatus:
        """停止拖动并保持静止后，切回位置控制模式。"""
        current = self.status()
        current.require_idle((2, 5), allowed_modes=(0, 2))
        if current.mode == 0:
            return current
        self._confirm_stationary(current)
        _check("set_mode(0)", self._arm.set_mode(0))
        changed = self._wait_for_feedback(0, previous_mode=2)
        return self._request_ready(changed)

    def jog(self, joint: int, delta_deg: float, *, execute: bool = False) -> float:
        """单关节相对点动。默认返回预计目标角，执行后返回回读角度。"""
        if type(joint) is not int or not 1 <= joint <= 7:
            raise ValueError("关节编号应为 1 到 7")
        if (
            isinstance(delta_deg, bool)
            or not isfinite(delta_deg)
            or not 0 < abs(delta_deg) <= 1
        ):
            raise ValueError("首次调试的单步角度必须非零且不超过 1°")
        current = self.status()
        index = joint - 1
        target = list(current.joints_deg)
        target[index] += delta_deg
        if execute is not True:
            return target[index]

        current.require_idle((2,))
        if current.firmware < (1, 8, 100):
            raise ArmError("当前固件不支持原生相对关节运动")
        # 明确传入七个增量，其他轴保持为零，不依赖 SDK 上次指令的目标角。
        step = [0.0] * 7
        step[index] = delta_deg
        measured = self._move_joints(
            current, target, step=step, speed=1.0, mvacc=5.0, timeout=10
        )
        return measured[index]

    @staticmethod
    def home_target(joints_deg: Sequence[float] | None = None) -> tuple[float, ...]:
        """读取工程 HOME 或指定的临时目标。配置无效时禁止回退到零位。"""
        if joints_deg is None:
            with HOME_CONFIG.open("rb") as config:
                joints_deg = tomllib.load(config).get("joints_deg")
        if (
            not isinstance(joints_deg, Sequence)
            or isinstance(joints_deg, (bytes, bytearray, str))
            or len(joints_deg) != 7
            or not all(
                type(value) in (int, float) and -360 <= value <= 360
                for value in joints_deg
            )
        ):
            raise ValueError(
                "HOME 需要 J1 到 J7 共七个有限角度，单位为度，每轴不超过 ±360°"
            )
        return tuple(float(value) for value in joints_deg)

    def home(
        self, joints_deg: Sequence[float] | None = None, *, execute: bool = False
    ) -> tuple[float, ...]:
        """默认返回 HOME 目标。显式执行时返回到位后的七轴实测角度。"""
        target = self.home_target(joints_deg)
        if execute is not True:
            return target
        current = self.status()
        current.require_idle((2,))
        if all(
            abs(a - b) <= JOINT_TOLERANCE_DEG
            for a, b in zip(current.joints_deg, target)
        ):
            return self._verified_joints(self._confirm_stationary(current), target)
        if current.firmware < (1, 11, 100):
            raise ArmError("当前固件不支持 HOME 路径预检，未发起运动")
        return self._move_joints(
            current, list(target), speed=5.0, mvacc=10.0, timeout=180
        )

    def _move_joints(
        self,
        current: ArmStatus,
        target: list[float],
        *,
        speed: float,
        mvacc: float,
        timeout: int,
        step: list[float] | None = None,
    ) -> tuple[float, ...]:
        limited = _read(
            "is_joint_limit", self._arm.is_joint_limit(target, is_radian=False)
        )
        if limited is not False:
            raise ArmError("关节限位检查未通过")
        self._confirm_stationary(current)

        motion = {
            "angle": target if step is None else step,
            "relative": step is not None,
            "is_radian": False,
            "speed": speed,
            "mvacc": mvacc,
        }
        if step is None:
            # SDK 1.18.21 支持单次路径预检，不改变后续指令的全局检查模式。
            code = self._arm.set_servo_angle(**motion, only_check_type=1, wait=False)
            result = self._arm.only_check_result
            if code != 0 or result != 0:
                raise ArmError(
                    f"HOME 路径预检失败，SDK 返回码 {code}，检查结果 {result}"
                )
            self._confirm_stationary(current)
        try:
            code = self._arm.set_servo_angle(**motion, wait=True, timeout=timeout)
            _check("set_servo_angle", code)
        except (Exception, KeyboardInterrupt):
            # 超时或中断不代表机械臂已经停止。尝试软件停止，不重发运动指令。
            _check("软件停止 set_state(4)", self._arm.set_state(state=4))
            raise
        return self._verified_joints(self.status(), target)

    @staticmethod
    def _verified_joints(
        after: ArmStatus, target: Sequence[float]
    ) -> tuple[float, ...]:
        after.require_idle((2,))
        if any(
            abs(a - b) > JOINT_TOLERANCE_DEG for a, b in zip(after.joints_deg, target)
        ):
            raise ArmError(
                f"关节角回读与目标相差超过 {JOINT_TOLERANCE_DEG}°，请现场检查"
            )
        return after.joints_deg

    def identify_load(
        self,
        *,
        execute: bool = False,
        on_progress: Callable[[int], None] | None = None,
    ) -> tuple[float, float, float, float]:
        """电流法辨识末端负载，返回质量 (kg) 和法兰坐标系下的重心 XYZ (mm)。

        控制器会自动运动。仅在现场确认水平安装且工作空间安全后显式执行。
        本方法不写入负载参数，也不做 TCP 偏移标定。
        """
        if execute is not True:
            raise ValueError("负载辨识会让机械臂运动，确认安全后请传入 execute=True")
        current = self.status()
        current.require_idle((2,))
        if current.firmware < (1, 8, 0):
            raise ArmError("电流法负载辨识要求固件版本至少为 1.8.0")
        self._confirm_stationary(current)
        # 只能核对控制器配置，实际安装方向仍需现场确认。
        gravity = self._arm.gravity_direction
        if tuple(gravity or ()) != (0, 0, -1):
            raise ArmError(
                f"负载辨识要求水平正装，请核对重力方向配置，当前为 {gravity}"
            )

        def report(event):
            if on_progress is not None:
                on_progress(event["progress"])

        if on_progress is not None:
            self._arm.register_iden_progress_changed_callback(report)
        try:
            load = _read("iden_tcp_load", self._arm.iden_tcp_load())
        except (Exception, KeyboardInterrupt) as exc:
            # SDK 调用中断或超时不代表辨识动作已经停止，不重试辨识。
            reason = "键盘中断" if isinstance(exc, KeyboardInterrupt) else str(exc)
            try:
                _check("软件停止 set_state(4)", self._arm.set_state(state=4))
            except Exception as stop_error:
                raise ArmError(
                    f"辨识中断（{reason}），软件停止未确认（{stop_error}）。"
                    "请保持远离，紧急时使用实体急停"
                ) from stop_error
            raise ArmError(f"{reason}，已请求软件停止，请现场确认机械臂已停止") from exc
        finally:
            if on_progress is not None:
                self._arm.release_iden_progress_changed_callback(report)

        self._confirm_stationary(self._wait_for_feedback(0))
        if (
            not isinstance(load, (list, tuple))
            or len(load) != 4
            or not all(type(v) in (int, float) and isfinite(v) for v in load)
            or load[0] < 0
        ):
            raise ArmError(f"末端负载辨识结果无效，收到 {load}")
        mass, x, y, z = load
        return mass, x, y, z

    @property
    def firmware(self) -> tuple[int, ...]:
        """读取 SDK 已缓存的控制器固件版本。"""
        return tuple(self._arm.version_number)
