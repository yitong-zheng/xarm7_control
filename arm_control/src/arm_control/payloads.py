"""按末端负载归档本地辨识记录，独立于控制器设置和人工确认的参数。"""

import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import TextIO

PAYLOADS_DIR = Path(__file__).resolve().parents[2] / "payloads"


def history_path(name: str) -> Path:
    """以目录名区分负载。预览只解析路径，不创建文件。"""
    key = "_".join(name.lower().split())
    if not re.fullmatch(r"[\w-]{1,64}", key) or not key[0].isalnum():
        raise ValueError(
            "负载名应以字母或数字开头，仅使用字母、数字、下划线和短横线，最多 64 个字符"
        )
    path = PAYLOADS_DIR / key / "history.jsonl"
    if path.parent.is_symlink() or path.is_symlink():
        raise ValueError(f"负载记录目录和文件不能是符号链接，收到 {path}")
    return path


def append_measurement(
    history: TextIO,
    load: tuple[float, float, float, float],
    firmware: tuple[int, ...],
) -> None:
    """仅追加已通过辨识和静止检查的原始数值，保留 SDK 精度。"""
    mass, x, y, z = load
    record = {
        "recorded_at": datetime.now().astimezone().isoformat(timespec="microseconds"),
        "payload_id": Path(history.name).parent.name,
        "robot": "xArm7",
        "firmware": ".".join(map(str, firmware)),
        "method": "iden_tcp_load",
        "mass_kg": mass,
        "center_mm": [x, y, z],
        "frame": "flange",
    }
    line = json.dumps(record, ensure_ascii=False, allow_nan=False)
    try:
        history.write(line + "\n")
        history.flush()
        os.fsync(history.fileno())
    except OSError as exc:
        raise OSError(
            f"辨识已完成，但无法确认记录已保存，{exc}。请核对 {history.name}，"
            f"无需重新运动。原始记录为\n{line}"
        ) from exc
