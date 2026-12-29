# xArm7 调试工程

从 `xARM7/` 根目录运行 Pixi。自研模块共用一份 `pixi.toml`、`pixi.lock` 和 `.pixi/` 环境，由根目录的 Git 仓库统一管理。

## 初次安装和离线验证

以下命令不连接机械臂。

```bash
pixi install --locked
pixi run check
pixi run test
```

开发时可用 `pixi shell`，或在 VS Code 中选用 `.pixi/envs/default/bin/python`。当前锁定 Linux x86-64、Python 3.11.18 和官方 `xarm-python-sdk` 1.18.21。Pixi 运行任务时会清空继承的 `PYTHONPATH`，避免混入系统 ROS 的 Python 3.10 包。

## 实机调试

先运行只读查询。默认控制盒 IP 为 `192.168.1.208`，也可以用 `--ip` 指定地址。

```bash
pixi run status
```

### 从电机使能到运动就绪

**先确认七轴电机已使能、抱闸已释放，再看控制器是否 READY。** 电机反馈反映驱动器状态，`state=2` 才表示控制器在当前模式下就绪。仅凭抱闸声音无法判断 READY。

操作前确认机械臂静止、负载有可靠支撑、工作范围内没有其他人员、实体急停可用，且没有其他程序或 Studio 页面同时控制。以下步骤按反馈选择，避免整段连续执行。

| 步骤 | 命令 | 如何判断 |
| --- | --- | --- |
| 1. 查询 | `pixi run status` | 检查模式、状态、七轴电机和抱闸反馈。开始调试前要求位置模式 0、队列为空、无错误和警告。 |
| 2. 使能 | `pixi run enable` | 静止且确认可以使能时执行。七轴电机位全 1 表示已使能，抱闸位全 1 表示已释放。已满足时跳过。 |
| 3. 请求就绪 | `pixi run ready` | 状态 4（停止）时需先确认停止原因已消除。状态 4 或 5 下，程序复查静止条件后发送一次 `set_state(0)`，等待状态 2（READY）。已是状态 2 时跳过。 |
| 4. 复查 | `pixi run status` | 确认模式 0、状态 2，再选择位置控制或零力拖动。 |

**使能后看到 `xArm is not ready to move` 怎么办？** 主动失能后重新使能，可能出现七轴电机位和抱闸位都为 1，控制器仍为状态 4。这表示电机已经使能，控制器仍处于停止状态。确认停止原因已消除、现场安全后，直接执行 `pixi run ready`，无需重复使能。停止原因不明、存在故障或急停未解除时不要请求就绪。程序不会自动清错、恢复暂停或重复下发就绪请求。

操作结束如需失能，先退出零力模式，确认机械臂静止、负载有支撑，再执行 `pixi run disable` 并核对两组反馈均为 0。失能不能代替急停。

### 末端负载辨识

用关节电流估算末端工具及所携工件的总质量（kg）和重心 XYZ（mm）。命令将每次成功的结果按负载名称保存在 [arm_control/payloads/](arm_control/payloads/README.md)，不写入控制器负载，不做四点 TCP 偏移标定。

以 [JODELL 夹爪](arm_control/payloads/jodell_gripper/profile.json) 为例，先离线查看记录路径和操作要求。以下命令不连接控制盒。

```bash
pixi run identify-load --name jodell_gripper
```

**实际辨识时，控制器会让机械臂自动执行一系列动作。** [官方手册的 TCP 设置](https://docs.ufactory.cc/zhHans/user_manual/ufactoryStudio/7.settings.html)要求机械臂水平安装。请现场确认底座水平正装、工具固定可靠、线缆留有余量、运动范围无人员和障碍物、实体急停可用，且没有其他程序或 Studio 同时控制。若正在零力拖动，先静止并退出拖动。用 `pixi run status` 确认位置模式 0、状态 2、七轴使能且松闸后，才执行下方命令。

```bash
pixi run identify-load --name jodell_gripper --execute
```

每次成功会向 `arm_control/payloads/jodell_gripper/history.jsonl` 追加一条记录。换负载时更改 `--name`，程序会自动建立新目录。省略名称时记录到 `unassigned/`。**程序不会自动覆盖确认后的参数或应用辨识结果。** 拖动前请在 Studio 核对当前生效的质量及重心。详见[辨识流程与代码](arm_control/src/arm_control/README.md#identify-load--末端负载辨识)。

### 零力拖动与手动灵敏度

零力拖动使用 xArm 的关节示教模式。**模式 2 是零力拖动，状态 2 是 READY**，两者可以同时出现。

**启动前请在 Studio 核实安装方向、当前工具的 TCP 负载和重心。** 设置有误时重力补偿可能不准确，机械臂可能自行移动或下坠。确认工具和线缆有余量，做好支护，保持急停可用。启动命令会直接切换实机模式。

在模式 0、状态 2 下，以下命令以手动灵敏度 3 档启动。看到反馈为模式 2、状态 2，并确认档位后再开始拖动。

```bash
pixi run freedrive --sensitivity 3
```

手动灵敏度可选 **1 至 5 的整数**，档位越高，拖动所需的力越小。执行 `pixi run freedrive` 可沿用当前档位。退出时保留本次档位，程序不修改碰撞灵敏度，也不调用 `save_conf()` 将设置永久保存。需要换档时先退出，再带新档位启动。

停止拖动并保持机械臂静止后，显式退出零力模式，确认反馈回到模式 0、状态 2。关闭终端或断开 SDK 连接不能代替退出命令。

```bash
pixi run freedrive --off
```

若切换失败或反馈超时，继续支护机械臂，用 `pixi run status` 核对实际模式、状态和档位。命令入口和 Python 方法见[本体控制命令速查](arm_control/src/arm_control/README.md)。厂商说明见 [UFACTORY 机械臂状态与模式](https://docs.ufactory.cc/zhHans/user_manual/ufactoryStudio/10.motion_mode_and_state.html)和[手动模式灵敏度设置](https://docs.supportarticle.ufactory.cc/zhHans/support_articles/software/python-and-c%2B%2B-methods-corresponding-to-ufactory-studio-settings.html)。

### 返回自定义 HOME

HOME 是本工程定义的七个绝对关节角，默认 **J1 到 J7 全为 0°**。修改 [home.toml](arm_control/src/arm_control/home.toml) 的 `joints_deg` 即可更换默认姿态，不影响 Studio 的初始位置。回位后保持使能，不关机。

先离线预览，以下命令只显示目标角度，不连接控制盒。

```bash
pixi run home
```

**实际执行会让机械臂运动。** 如果正在零力拖动，先静止并执行 `pixi run freedrive --off`。用 `pixi run status` 确认位置模式 0、状态 2、七轴已使能且松闸。确认机械臂和工具沿途不会碰到桌面、夹具或线缆，工作范围内无人且急停可用，再执行下方命令。控制器预检无法识别这些外部障碍。

```bash
pixi run home --execute
```

临时指定姿态可用 `pixi run home --joints 0 -10 0 20 0 10 0` 离线预览。这只是参数示例，不会保存。要执行临时姿态，请在**同一条带七个角度的命令**后追加 `--execute`。省略 `--joints` 时会重新读取配置文件。详见[回位流程和反馈](arm_control/src/arm_control/README.md#home--返回自定义关节位置)。

## 模块与依赖

- [arm_control/](arm_control/) 包含本体控制代码。Pixi 按可编辑模式安装，修改源码后可直接运行。
- 以后接入感知时，在同级 `perception/` 中声明它自己的 Python 包和依赖，再将其作为本地可编辑依赖加入根目录 `pixi.toml`。手眼标定脚本就能在同一进程内导入两个模块。
- 本地 `xArm-Python-SDK/` 是独立的[官方源码仓库](https://github.com/xArm-Developer/xArm-Python-SDK)。运行时使用锁文件指定的 PyPI 发布包，无需克隆这份源码。

各模块的 `pyproject.toml` 声明包自身的依赖，根目录 `pixi.toml` 管理 Python、环境和任务。修改依赖后，在根目录运行 `pixi install` 和 `pixi run test`，将配置变更与 `pixi.lock` 一起提交。
