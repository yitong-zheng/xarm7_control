"""离线检查本地源码和官方 SDK 的导入路径。"""

import unittest
from importlib.metadata import distribution
from pathlib import Path

import xarm

import arm_control


class EnvironmentTest(unittest.TestCase):
    def test_editable_control_package(self):
        source = Path(__file__).resolve().parents[1] / "src/arm_control/__init__.py"
        self.assertTrue(Path(arm_control.__file__).samefile(source))

    def test_official_xarm_package(self):
        sdk = distribution("xarm-python-sdk")
        installed = sdk.locate_file("xarm/__init__.py")
        self.assertTrue(Path(xarm.__file__).samefile(installed))
        self.assertEqual(xarm.__version__, sdk.version)


if __name__ == "__main__":
    unittest.main(verbosity=2)
