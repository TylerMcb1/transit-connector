"""M0 smoke tests: the package imports and the interpreter is the expected build."""

import sys
import sysconfig

import transit


def test_package_imports() -> None:
    assert transit.__doc__


def test_python_is_315_gil_build() -> None:
    assert sys.version_info[:2] == (3, 15)
    assert not sysconfig.get_config_var("Py_GIL_DISABLED"), "use the regular GIL build, not 3.15t"
