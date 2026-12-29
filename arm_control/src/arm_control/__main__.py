"""本体调试命令，使用 python -m arm_control --help 查看用法。"""

import argparse
import sys

from .payloads import append_measurement, history_path
from .robot import DEFAULT_IP, ArmController, ArmError, ArmStatus


def print_status(status: ArmStatus) -> None:
    names = {0: "切换中", 1: "运动中", 2: "READY", 3: "暂停", 4: "停止", 5: "待就绪"}
    modes = {0: "位置控制", 2: "零力拖动"}
    firmware = ".".join(map(str, status.firmware))
    print(f"xArm7 {'仿真' if status.simulated else '实机'}，固件 {firmware}")
    print(
        f"模式 {status.mode} ({modes.get(status.mode, '其他模式')})，"
        f"状态 {status.state} ({names.get(status.state, '未知')})，"
        f"队列 {status.queued}，错误 {status.error}，警告 {status.warning}"
    )
    level = status.teach_sensitivity
    print(f"手动灵敏度 {level} 档" if level in range(1, 6) else "手动灵敏度未确认")
    print("电机反馈 J1…J7 (1=使能，0=失能)", *status.motor_enable_states)
    print("抱闸反馈 J1…J7 (1=释放，0=抱紧)", *status.motor_brake_states)
    print("关节角 J1…J7 (°)       ", *(f"{v:.4f}" for v in status.joints_deg))
    print("TCP XYZ / RPY (mm / °) ", *(f"{v:.4f}" for v in status.tcp_mm_deg))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m arm_control", description="xArm7 本体调试"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    status = commands.add_parser("status", help="只读查询关节角、TCP 和控制器状态")
    enable = commands.add_parser(
        "enable", help="使能七轴电机，回读抱闸反馈，不切换到就绪"
    )
    disable = commands.add_parser(
        "disable", help="失能七轴电机，回读抱闸反馈，操作前确认机械臂已静止"
    )
    ready = commands.add_parser(
        "ready", help="确认停止原因已消除后，从状态 4 或 5 请求就绪"
    )
    freedrive = commands.add_parser(
        "freedrive",
        help="启动零力拖动，使用 --off 退出",
        description="启动前请核对安装方向、TCP 负载和重心。停止拖动后用 --off 退出。",
        allow_abbrev=False,
    )
    options = freedrive.add_mutually_exclusive_group()
    options.add_argument(
        "--sensitivity",
        type=int,
        choices=range(1, 6),
        help="手动灵敏度，档位越高拖动越轻，省略时沿用当前档位",
    )
    options.add_argument(
        "--off", action="store_true", help="退出零力拖动，恢复位置控制"
    )
    home = commands.add_parser(
        "home",
        help="回到自定义 HOME，默认离线预览",
        description="默认预览 home.toml 中的七轴目标。执行前请确认整条路径无障碍物。",
        allow_abbrev=False,
    )
    home.add_argument(
        "--joints",
        type=float,
        nargs=7,
        metavar=("J1", "J2", "J3", "J4", "J5", "J6", "J7"),
        help="仅本次覆盖 HOME，按 J1 到 J7 指定绝对角度，单位为度",
    )
    load_notice = (
        "末端负载辨识会让机械臂自动执行一系列动作。须水平正装，"
        "工具固定牢靠、线缆留有余量，整个工作范围无人且无障碍物，急停可用。"
        "结果按负载名追加到本地记录，不写入控制器负载或标定 TCP 偏移。"
    )
    identify = commands.add_parser(
        "identify-load",
        help="电流法辨识末端负载，默认离线查看说明",
        description=load_notice,
        allow_abbrev=False,
    )
    identify.add_argument(
        "--name",
        default="unassigned",
        help="负载名称，例如 jodell_gripper。省略时记录在 unassigned 目录",
    )
    jog = commands.add_parser("jog", help="单关节点动，默认只预览", allow_abbrev=False)
    for command in (status, enable, disable, ready, freedrive, home, identify, jog):
        command.add_argument(
            "--ip", default=DEFAULT_IP, help=f"控制盒 IPv4，默认 {DEFAULT_IP}"
        )
    jog.add_argument("--joint", type=int, choices=range(1, 8), required=True)
    jog.add_argument(
        "--delta", type=float, required=True, help="增量角度，范围 ±1°，不能为零"
    )
    for command in (home, identify, jog):
        command.add_argument(
            "--execute", action="store_true", help="实际运动，须先确认现场安全"
        )
    args = parser.parse_args(argv)

    try:
        if args.command == "identify-load":
            print(load_notice, flush=True)
            path = history_path(args.name)
            print(f"负载记录文件 {path}", flush=True)
            if not args.execute:
                print(
                    "仅离线说明，未连接控制盒。请先确认位置模式 0、状态 2、七轴使能且松闸。"
                )
                print("现场确认安全后，追加 --execute 启动辨识。")
                return 0
            # 先确认记录文件可以追加，再连接机械臂。
            path.parent.mkdir(parents=True, exist_ok=True)
            with (
                path.open("a", encoding="utf-8") as history,
                ArmController(args.ip) as arm,
            ):
                print(
                    f"正在检查 {arm.ip}，检查通过后自动开始辨识，请保持远离。",
                    flush=True,
                )
                result = arm.identify_load(
                    execute=True,
                    on_progress=lambda value: print("辨识进度", value, flush=True),
                )
                append_measurement(history, result, arm.firmware)
            mass, x, y, z = result
            print(f"末端负载质量 {mass:.4f} kg")
            print(f"重心 XYZ（法兰坐标系，mm） {x:.3f} {y:.3f} {z:.3f}")
            print(f"已追加记录到 {path}，未写入负载参数，未修改 TCP 偏移。")
            return 0
        if args.command == "home":
            target = ArmController.home_target(args.joints)
            print("HOME 目标 J1…J7 (°)", *target, flush=True)
            if not args.execute:
                print("仅离线预览，未连接控制盒，未检查实际路径。")
                return 0
        with ArmController(args.ip) as arm:
            if args.command == "home":
                measured = arm.home(target, execute=True)
                print("HOME 已到位，回读 J1…J7 (°)", *(f"{v:.4f}" for v in measured))
            elif args.command == "jog":
                angle = arm.jog(args.joint, args.delta, execute=args.execute)
                label = (
                    "执行后回读" if args.execute else "仅预览，未下发运动指令，预计目标"
                )
                print(f"{label} J{args.joint} = {angle:.4f}°")
            elif args.command == "enable":
                print_status(arm.enable())
            elif args.command == "disable":
                print_status(arm.disable())
            elif args.command == "ready":
                print_status(arm.ready())
            elif args.command == "freedrive":
                if args.off:
                    print_status(arm.exit_freedrive())
                else:
                    print_status(arm.freedrive(sensitivity=args.sensitivity))
                    print(
                        f"零力拖动已开启。停止拖动并保持静止后，用 pixi run freedrive --off --ip {arm.ip} 退出。"
                    )
            else:
                print_status(arm.status())
    except (ArmError, ValueError, OSError) as exc:
        print(f"操作失败，{exc}", file=sys.stderr)
        if args.command == "freedrive":
            print(
                "请保持对机械臂的支撑，对同一控制盒运行 pixi run status 核对模式和状态。",
                file=sys.stderr,
            )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
