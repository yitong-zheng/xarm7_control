# xArm7 本体控制

本模块使用[工程根目录的 Pixi 环境](../README.md)。以下命令从 `xARM7/` 运行。

## 查询状态

`pixi run status` 通过官方 SDK 读取控制器反馈。默认地址为 `192.168.1.208`。在 Python 中也可以直接读取。

```python
from arm_control import ArmController

with ArmController("192.168.1.208") as arm:
    status = arm.status()
    print(status.joints_deg)   # J1 到 J7，单位为度
    print(status.tcp_mm_deg)   # X、Y、Z（毫米），roll、pitch、yaw（度）
```

退出 `with` 自动断开 SDK 连接。断开连接不会把机械臂切换到停止状态。关节和 TCP 来自先后两次读取，运动中做手眼标定时需另行处理时间同步。

## 七轴使能与失能

先用 `pixi run status` 查看 J1 到 J7 的电机与抱闸反馈。确认机械臂静止、负载有可靠支撑且工作范围无人后，按需选择一条命令。

| 操作 | 命令 | Python 方法 | 预期的七轴反馈 |
| --- | --- | --- | --- |
| 使能 | `pixi run enable` | `arm.enable()` | 电机位全 1，抱闸位全 1（释放） |
| 失能 | `pixi run disable` | `arm.disable()` | 电机位全 0，抱闸位全 0（抱紧） |

两条命令直接操作电机，不自动调用 `ready()`。失能不能代替急停。详见[命令速查与反馈说明](src/arm_control/README.md)。

## 切到就绪

**就绪后控制器能接受运动指令。** 操作前确认现场无人进入工作范围、工具与线缆留有余量、急停可用，且没有其他程序或 Studio 页面同时控制机械臂。

执行 `pixi run ready` 或在已连接的 Python 上下文中调用 `arm.ready()`。程序要求位置模式 0、七轴已使能且抱闸已释放、无错误或警告、指令队列为空。

- 状态 4（停止）时先确认停止原因已消除。状态 4 或 5 下，程序复查静止条件后调用一次 `set_state(0)`，等待反馈变为 2（READY）。
- 状态 2 时直接返回。其他状态下拒绝操作，不自动清错、使能、恢复暂停或切换模式。

详见 [UFACTORY 机械臂状态与模式说明](https://docs.ufactory.cc/zhHans/user_manual/ufactoryStudio/10.motion_mode_and_state.html)。

## 末端负载辨识

`pixi run identify-load --name jodell_gripper` 离线显示[负载记录目录](payloads/README.md)和操作要求。先按[实机操作要求](../README.md#末端负载辨识)确认水平正装、现场安全、机械臂静止且处于位置模式 0、状态 2。**`pixi run identify-load --name jodell_gripper --execute` 会让机械臂自动运动。** 成功后追加到 `payloads/jodell_gripper/history.jsonl`。

在已连接的 Python 上下文中调用 `arm.identify_load(execute=True, on_progress=print)`。返回 `(mass_kg, x_mm, y_mm, z_mm)`，后三项是法兰坐标系下的重心。自动记录由命令行入口负责，直接调用 Python 方法只返回数值。程序不调用负载写入和 TCP 偏移标定接口，详见[命令速查](src/arm_control/README.md#identify-load--末端负载辨识)。

## 零力拖动

先核对安装方向、工具的 TCP 负载及重心，确认七轴均已使能、机械臂静止、模式 0 且状态 2。重力补偿不准确可能导致手臂自行移动，请保持支护，确保急停可用。

| 操作 | Pixi 命令 | Python 方法 |
| --- | --- | --- |
| 沿用当前手动灵敏度启动 | `pixi run freedrive` | `arm.freedrive()` |
| 指定 3 档启动 | `pixi run freedrive --sensitivity 3` | `arm.freedrive(sensitivity=3)` |
| 静止后退出并恢复位置控制 | `pixi run freedrive --off` | `arm.exit_freedrive()` |

手动灵敏度为 1 到 5 的整数，数值越大，拖动越轻。用 `pixi run status` 核对当前灵敏度和模式。启动后应为模式 2、状态 2，退出后应为模式 0、状态 2。更换档位时先退出再启动。详见[命令速查](src/arm_control/README.md)。

## 返回 HOME

`pixi run home` 离线预览 [home.toml](src/arm_control/home.toml) 中的七轴绝对角度，默认全为 0°。Python 可用 `ArmController.home_target()` 读取同一配置。临时指定目标时，使用 `--joints` 按 J1 到 J7 传入七个角度，单位为度。

确认位置模式 0、状态 2、七轴使能且松闸、机械臂静止，整条运动路径安全且急停可用后，使用 `pixi run home --execute` 或在已连接的上下文中调用 `arm.home(execute=True)`。程序回读七个关节角，不自动失能或关机。临时目标只在本次调用有效，执行时必须再次传入。详见[命令速查](src/arm_control/README.md)。

## 单关节点动

下列命令仅根据实际关节角计算目标角，不向控制器发送运动指令。

```bash
pixi run jog --joint 7 --delta 1
```

预览只做角度计算，无法判断路径上是否有障碍物。实际点动前请再次确认现场条件。命令行只有显式追加 `--execute` 才会运动，Python 对应 `arm.jog(joint, delta_deg, execute=True)`。

本调试入口每次仅允许单轴相对转动，绝对增量不超过 1°，请求速度 1°/秒，加速度 5°/秒²。执行前检查就绪反馈和关节限位，执行后回读七轴角度。动作结束后停在目标处，不自动回原位。

运动调用超时、报错或被键盘中断时，程序会尝试软件停止。网络中断时软件停止可能无法送达，紧急情况请使用控制盒实体急停。现场操作前请阅读 [xArm 硬件手册](https://www.ufactory.cc/wp-content/uploads/2025/05/xArm_Hardware_Manual1305_V2.6.0-1.pdf)。
