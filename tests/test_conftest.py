import pathlib
import subprocess
import sys

import pytest


@pytest.mark.parametrize("option, code", [("--fail-on-skip", 1), ("-q", 0)])
def test_fail_on_skip(option, code, tmp_path):
    """Whatever skips it: a condition, the test itself or a list of cases that is empty."""
    (tmp_path / "conftest.py").write_text(pathlib.Path(__file__).with_name("conftest.py").read_text())
    (tmp_path / "test_x.py").write_text(
        "import pytest\n"
        "@pytest.mark.skipif(True, reason='x.h is not installed')\ndef test_condition(): pass\n"
        "def test_itself(): pytest.skip('no x')\n"
        "@pytest.mark.parametrize('case', [])\ndef test_no_cases(case): pass\n"
        "def test_expected(): pytest.skip('uses x86 intrinsics')\n"
    )
    command = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", option, "test_x.py"]
    r = subprocess.run(command, cwd=tmp_path, capture_output=True, text=True)
    assert r.returncode == code, r.stdout
    assert ("1 failed, 1 skipped, 2 errors" if code else "4 skipped") in r.stdout, r.stdout
