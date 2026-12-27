"""action.yml: what its step prints for the pull request."""

import os
import pathlib
import subprocess
import sys

STEP = pathlib.Path(__file__).parent.parent / ".github/action/annotate.py"


def step(folder, bindings, args=""):
    env = {**os.environ, "HEADER": "x.h", "BINDINGS": bindings, "ARGS": args}
    r = subprocess.run([sys.executable, STEP], cwd=folder, env=env, capture_output=True, text=True)
    return r.returncode, r.stdout.splitlines()


def test_a_wrong_declaration_is_marked(tmp_path):
    (tmp_path / "x.h").write_text("#ifdef WITH\nint f(int a);\nint g(int a);\n#endif\n")
    (tmp_path / "my src").mkdir()
    (tmp_path / "my src/x.blood").write_text(
        "extern service L {\n    fn f(a: i64) -> i32\n    fn g(a: i32) -> i32\n    fn h()\n}\n"
    )
    code, lines = step(tmp_path, "'my src'", "-D WITH")
    assert code == 1
    assert lines[0] == "::error file=my src/x.blood,line=2::L.f: a: Blood has i64, C has int"
    assert lines[1].startswith("not checked: L.h (my src/x.blood:4): ")
    assert lines[2:] == ["1 correct, 1 incorrect, 1 unchecked"]


def test_an_error_is_shown(tmp_path):
    (tmp_path / "x.h").write_text("int f(int a);\n")
    code, lines = step(tmp_path, "nothing.blood")
    assert code == 2 and lines[0].startswith("::error::bindings not found. "), lines
