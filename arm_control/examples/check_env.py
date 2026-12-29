"""查看本体控制环境，不创建机械臂连接。"""

import platform
from importlib.metadata import version

from xarm.wrapper import XArmAPI

import arm_control

if __name__ == "__main__":
    print(f"Python {platform.python_version()}")
    print(f"arm-control {version('arm-control')} ({arm_control.__file__})")
    print(f"xarm-python-sdk {version('xarm-python-sdk')} ({XArmAPI.__name__})")
