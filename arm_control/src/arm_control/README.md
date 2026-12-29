# xArm7 本体控制命令速查

在工程根目录 `xARM7/` 运行以下命令。要直接看实现，打开本目录的 [robot.py](./robot.py)，在 VS Code 中按 `Ctrl+Shift+O`，输入命令名跳到对应方法。

| 命令 | 做什么 | 对机械臂的影响 | 实现位置 |
| --- | --- | --- | --- |
| `pixi run check` | 显示 Python、本体控制包和官方 SDK 的版本及本地源码路径 | 离线，不连接控制盒 | [check_env.py](../../examples/check_env.py#L10) |
| `pixi run test` | 运行环境检查和控制逻辑单元测试 | 离线，用模拟对象代替实机 | [test_environment.py](../../tests/test_environment.py)、[test_robot.py](../../tests/test_robot.py) |
| `pixi run status` | 读取控制器状态、手动灵敏度、七轴反馈和 TCP 位姿 | 只读 | [ArmController.status()](./robot.py#L112) |
| `pixi run enable` | 使能全部七个关节 | 直接请求使能，回读电机与抱闸反馈 | [ArmController.enable()](./robot.py#L166) |
| `pixi run disable` | 失能全部七个关节 | 直接请求失能，回读电机与抱闸反馈 | [ArmController.disable()](./robot.py#L170) |
| `pixi run ready` | 满足条件时从状态 4 或 5 请求状态 2（READY） | 可解除控制器停止状态，不发运动指令 | [ArmController.ready()](./robot.py#L204) |
| `pixi run identify-load --name jodell_gripper` | 用关节电流辨识末端质量和重心，按名称记录 | 默认离线显示路径，追加 `--execute` 后机械臂会自动运动 | [ArmController.identify_load()](./robot.py#L419)、[本地记录](./payloads.py#L26) |
| `pixi run freedrive --sensitivity 3` | 以手动灵敏度 3 档启动零力拖动 | 直接切到关节示教模式 2 | [ArmController.freedrive()](./robot.py#L252) |
| `pixi run freedrive --off` | 停止拖动后退出示教 | 切回位置模式 0 并请求就绪 | [ArmController.exit_freedrive()](./robot.py#L285) |
| `pixi run home` | 显示自定义 HOME 的七个绝对关节角 | 默认离线预览，追加 `--execute` 才会请求实机回位 | [ArmController.home()](./robot.py#L344) |
| `pixi run jog --joint 7 --delta 1` | 根据 J7 当前角度计算正向转 1° 后的目标角 | 默认只读预览，追加 `--execute` 才会请求实机运动 | [ArmController.jog()](./robot.py#L296) |

## 从 Pixi 命令找到 Python 代码

以 `pixi run status` 为例，按以下顺序查看。

1. [根目录 pixi.toml 的 tasks 段](../../../pixi.toml#L16) 定义了快捷命令。`status` 对应 `python -m arm_control status`。
2. Python 执行 [`__main__.py` 中的 `main()`](./__main__.py#L28)，解析命令和参数。查询状态时通过 [with ArmController(args.ip)](./__main__.py#L140) 创建连接，随后调用 [arm.status()](./__main__.py#L165)。
3. [robot.py](./robot.py#L90) 中的 `ArmController` 调用官方 `XArmAPI`。读取结果由 [print_status()](./__main__.py#L10) 格式化并输出到终端。

已经进入 `pixi shell` 时，可直接运行对应的 Python 命令。查看帮助不会连接机械臂。

```bash
python -m arm_control --help
python -m arm_control identify-load --help
python -m arm_control freedrive --help
python -m arm_control home --help
python -m arm_control jog --help
```

## status · 读取实机反馈

所有实机命令共用 [默认控制盒 IP](./robot.py#L15) `192.168.1.208`。可以通过 `--ip` 临时指定控制盒。

```bash
pixi run status --ip 192.168.1.208
```

| 终端输出 | 含义 | 数据来源 |
| --- | --- | --- |
| 模式、状态 | 模式 0 表示位置控制，模式 2 表示零力拖动。状态 2 表示当前模式就绪 | `arm.mode`、`get_state()` |
| 手动灵敏度 | 1 至 5 档，档位越高，拖动所需的力越小 | `arm.teach_sensitivity` |
| 队列、错误、警告 | 等待执行的指令数、控制器错误码和警告码 | `get_cmdnum()`、`get_err_warn_code()` |
| 电机反馈 J1…J7 | 按关节顺序显示，1 为使能，0 为失能 | `motor_enable_states` |
| 抱闸反馈 J1…J7 | 按关节顺序显示，1 为释放，0 为抱紧 | `motor_brake_states` |
| J1 到 J7 | 七个关节的实际角度，单位为度 | `get_servo_angle(is_real=True, is_radian=False)` |
| TCP XYZ / RPY | 工具中心点的位置 X、Y、Z（毫米）和姿态 roll、pitch、yaw（度） | `get_position(is_radian=False)` |

## enable 和 disable · 七轴使能与失能

**这两条命令会直接操作实机，无需加 `--execute`。** 先确认机械臂静止、负载有可靠支撑、工作范围内无人、急停可用，且没有其他程序或 Studio 页面同时控制机械臂。请勿用手推拉关节来验证抱闸。

| 操作 | Pixi 命令 | 已进入 Pixi 环境时的 Python 命令 | 本项目要求的反馈 |
| --- | --- | --- | --- |
| 使能 | `pixi run enable` | `python -m arm_control enable` | 七轴电机位全 1，抱闸位全 1 |
| 失能 | `pixi run disable` | `python -m arm_control disable` | 七轴电机位全 0，抱闸位全 0 |

两条命令分别调用 `arm.enable()` 和 `arm.disable()`，通过 [motion_enable(enable=...)](./robot.py#L183) 操作全部七轴。它们不会单独操作抱闸、清错、切换模式、调用 `ready()` 或发送运动指令。失能不能代替急停或断电。

程序只在实机处于位置模式 0、状态为 2、4 或 5、队列为空且无错误或警告时允许切换。写入前还会复查关节是否静止。若七轴电机已处于目标状态，则跳过写入，此时可能听不到新的抱闸动作。

程序分别核对[官方 SDK 上报的电机和抱闸位](https://github.com/xArm-Developer/xArm-Python-SDK/blob/v1.18.21/xarm/wrapper/xarm_api.py#L502-L527)，忽略第八个保留位。若 3 秒内未确认全部七轴的两组反馈，程序会报告最后读数，不自动重发。请用 `pixi run status` 复查并核实现场，反馈位本身不能证明机械抱闸能承载当前负载。

## ready · 切换到就绪

**就绪后控制器可以接收运动指令。** 操作前确认工作范围内无人、工具和线缆有余量、实体急停可用，且没有其他程序或 Studio 页面同时控制机械臂。

`pixi run ready` 先执行 [require_idle()](./robot.py#L66)，检查实机处于位置模式 0、队列为空、没有错误或警告、七轴已使能且抱闸已释放。

- **状态 4（停止）** 下先排查停止原因。若刚刚主动失能后重新使能，电机位和抱闸位都为 1 仍可能是状态 4。确认安全后再主动执行 `ready`。
- **状态 4 或 5** 下程序复查静止条件，调用一次 [set_state(0)](./robot.py#L245)，再等待控制器反馈状态 2。这里的 0 是发送的请求值，2 是成功后的反馈值。
- **状态 2** 下直接显示当前状态，不重复写入。
- **其他状态** 下拒绝操作。程序不会自动清错、使能电机、切换模式或恢复暂停。

## identify-load · 末端负载辨识

| 命令 | 操作 |
| --- | --- |
| `pixi run identify-load --name jodell_gripper` | 离线查看要求和记录文件路径，不连接控制盒，不创建记录 |
| `pixi run identify-load --name jodell_gripper --execute` | **实机自动运动**，打印进度、质量和重心，成功后追加本地记录 |

`--name` 指定本次辨识的负载，省略时归入 `unassigned`。实机执行前先打开记录文件，若无法打开则不连接机械臂。JODELL 夹爪每次成功的结果会[追加保存](./__main__.py#L128)到 `arm_control/payloads/jodell_gripper/history.jsonl`。程序不会自动修改 [profile.json](../../payloads/jodell_gripper/profile.json)。其他装配组合请另取名称，详见[负载记录说明](../../payloads/README.md)。

根据[官方 TCP 设置说明](https://docs.ufactory.cc/zhHans/user_manual/ufactoryStudio/7.settings.html)，辨识要求水平安装。现场确认底座水平正装、工具和工件可靠固定、线缆有余量、工作范围无人且无障碍物、急停可用，停止其他控制端的操作。辨识轨迹由控制器决定，程序不会先回 HOME。

1. [执行入口](./__main__.py#L124)调用 `arm.identify_load(execute=True)`。要求固件至少为 1.8.0、位置模式 0、状态 2、七轴使能且松闸、静止、空队列、无错误或警告。程序核对重力方向配置为 `[0, 0, -1]`，无法从配置确认实际安装方向。
2. [调用位置](./robot.py#L451)使用[官方电流法接口 iden_tcp_load()](https://github.com/xArm-Developer/xArm-Python-SDK/blob/v1.18.21/xarm/wrapper/xarm_api.py#L3613-L3625)。无需额外的六维力矩传感器。控制器上报进度时终端会显示进度值。在 Python 中可以用 `on_progress=print` 接收进度。
3. 调用成功后复查模式、状态及静止条件，返回 `(mass_kg, x_mm, y_mm, z_mm)`。[负载质量](https://docs.api.ufactory.cc/zhHans/private_modbus_tcp/p03-terms-and-definitions.html)包括工具和随工具运动的工件，重心 XYZ 以法兰中心的默认工具坐标系表示。程序不调用 `set_tcp_load()`、`save_conf()` 或 TCP 偏移标定接口。

SDK 辨识调用报错、超时或被键盘中断时，程序会尝试用 `set_state(4)` 请求停止，不自动重试。网络中断时请求可能无法送达。紧急时使用实体急停，切勿以终端退出或进度值来判断机械臂是否停止。

## freedrive · 零力拖动与手动灵敏度

启动前核对实际安装方向、工具的 TCP 负载和重心，确保重力补偿配置正确并做好支护。启动要求模式 0、状态 2、七轴已使能并松闸，机械臂静止且队列为空。请勿依靠断开连接退出。

| 操作 | 已进入 Pixi 环境时的 Python 命令 | Python 方法 |
| --- | --- | --- |
| 沿用当前手动灵敏度 | `python -m arm_control freedrive` | `arm.freedrive()` |
| 指定手动灵敏度 | `python -m arm_control freedrive --sensitivity 3` | `arm.freedrive(sensitivity=3)` |
| 静止后退出 | `python -m arm_control freedrive --off` | `arm.exit_freedrive()` |

1. `--sensitivity` 取整数 1 至 5，越大拖动越轻。仅在需要换档时调用 [set_teach_sensitivity()](./robot.py#L273) 并核对反馈。程序不改碰撞灵敏度，不永久保存当前档位。
2. [set_mode(2, detection_param=0)](./robot.py#L279) 保留手动模式运动异常检测。确认模式切换后请求就绪，等到模式 2、状态 2 且档位正确，再开始拖动。
3. 停止拖动并保持静止后执行 `pixi run freedrive --off`。程序调用 [set_mode(0)](./robot.py#L292) 并请求就绪，正常退出反馈为模式 0、状态 2。更换灵敏度时请先退出，再带新档位启动。

如果切换失败，保持支护并使用 `pixi run status` 查看实际模式和状态。切换过程中若出现新的停止信号，程序不会主动解除停止。

## home · 返回自定义关节位置

在 [home.toml](./home.toml) 中修改 `joints_deg` 来保存默认 HOME。按 J1 到 J7 填写七个绝对角度，单位为度。初始值为 `[0, 0, 0, 0, 0, 0, 0]`。程序不会读取或改写 Studio 的初始位置，也不会在配置出错时自动回零。

| 用途 | Pixi 命令 | Python 方法 |
| --- | --- | --- |
| 离线读取默认目标 | `pixi run home` | `ArmController.home_target()` |
| 离线预览临时目标，仅作参数示例 | `pixi run home --joints 0 -10 0 20 0 10 0` | `ArmController.home_target([0, -10, 0, 20, 0, 10, 0])` |
| 实机返回默认 HOME | `pixi run home --execute` | 已连接时调用 `arm.home(execute=True)` |

预览仅显示角度，不检查路径。`--joints` 仅对本次调用生效。执行临时目标时，保留完整的 `--joints` 参数并追加 `--execute`，Python 对应 `arm.home(joints_deg, execute=True)`。省略目标会重新读取配置文件。

**执行前确认从当前姿态到目标姿态的整个运动范围无人、工具和线缆不会碰到周围物体、急停可用。** [官方 SDK 的路径预检](https://github.com/xArm-Developer/xArm-Python-SDK/blob/v1.18.21/xarm/wrapper/xarm_api.py#L3938-L3947)涵盖自碰撞、关节和笛卡尔限位、超速，无法识别桌面、人员等外部障碍物。

1. [命令入口](./__main__.py#L134)先解析并显示七轴目标。加上 `--execute` 才连接控制盒。要求位置模式 0、状态 2、七轴已使能且松闸、静止、空队列、无错误或警告。程序不会自动使能、请求就绪或退出零力模式。
2. 若各轴误差均在 0.05° 以内，复查静止和角度后直接返回。否则检查关节限位，调用 [仅检查路径的 set_servo_angle()](./robot.py#L390)，预检通过并复查静止后才[下发绝对关节运动](./robot.py#L398)。请求速度 5°/秒，加速度 10°/秒²，等待超时 180 秒。
3. [到位检查](./robot.py#L407)要求再次就绪且每轴实测偏差均不超过 0.05°。成功后打印并返回七个实测角度，保持使能，不关机。运动调用超时、报错或被键盘中断时，程序尝试软件停止，不重发运动指令。网络中断时软件停止可能无法送达，紧急时使用实体急停。

## jog · 单关节相对点动

以下示例只预览 J7 负向转动 0.5° 后的目标角。若当前为 10°，终端会显示预计目标 9.5°。

```bash
pixi run jog --joint 7 --delta -0.5
```

- `--joint` 指定关节编号，范围为 1 到 7。
- `--delta` 指定相对当前角度的增量，单位为度。可正可负，不能为零，绝对值最多为 1°。
- **`--execute` 会请求实机运动。** 默认预览仅做角度计算，不检查关节限位或周围障碍。实际执行前需再次确认现场条件。

执行分支要求模式 0、状态 2，检查关节限位并复查静止条件，随后调用 [set_servo_angle()](./robot.py#L398)。请求速度为 1°/秒，加速度为 5°/秒²。完成后回读七轴角度，不自动回原位。

运动调用超时、报错或被键盘中断时，程序尝试用 `set_state(4)` 软件停止。网络中断时该请求可能无法送达。断开 SDK 连接也不会主动停止机械臂。现场操作注意事项见[本体控制说明](../../README.md)。
