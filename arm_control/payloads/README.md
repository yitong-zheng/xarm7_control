# 末端负载记录

每种装配组合使用一个目录。当前的 [JODELL 夹爪](jodell_gripper/profile.json) 使用 `jodell_gripper`。如果换了夹指、转接板，或夹持工件一起辨识，请另取名称，例如 `jodell_gripper_with_part`，以免混用不同负载的数据。

从工程根目录离线查看本次记录路径。

```bash
pixi run identify-load --name jodell_gripper
```

预览不创建文件，也不记住名称。执行时请保留同一个 `--name`，并遵循[实机辨识步骤](../../README.md#末端负载辨识)。程序将名称转为小写并用下划线连接单词，`"JODELL gripper"` 和 `jodell_gripper` 对应同一目录。省略名称时使用 `unassigned`。

## 每次辨识的原始记录

实机执行前会创建所需目录并打开 `history.jsonl`。只有辨识成功且复查通过后才会追加一行 JSON。文件保留原始数值，在本机保存，Git 忽略该文件。

| 字段 | 含义 |
| --- | --- |
| `recorded_at` | 写入记录的本地时间，带时区 |
| `payload_id` | 负载目录名 |
| `robot`、`firmware`、`method` | 机械臂型号、控制器固件版本、SDK 辨识方法 |
| `mass_kg` | 辨识得到的总质量，单位 kg |
| `center_mm`、`frame` | 重心按 X、Y、Z 排列，单位 mm，`flange` 表示法兰坐标系 |

查看最近一次记录可在工程根目录运行 `tail -n 1 arm_control/payloads/jodell_gripper/history.jsonl`。若终端提示保存失败，请先核对文件末行和终端输出，避免为补记数据重复启动机械臂。

## 确认后的参数

每个目录可另放一份 `profile.json`，随工程纳入 Git。新负载可参考 [JODELL 的档案](jodell_gripper/profile.json)，将 `id` 设为对应目录名。未确认的字段保持 `null`，避免把未知质量当成零负载。

核实工具型号和实测结果后，将选定记录中的 `mass_kg` 和 `center_mm` 填入档案，并把该行 `recorded_at` 填到 `source_recorded_at` 便于追溯。辨识命令不会覆盖档案或把参数写入控制器。
