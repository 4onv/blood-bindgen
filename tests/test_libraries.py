"""Generates and verifies every library in libraries.txt whose header is installed."""

import pathlib
import platform
import shlex

import pytest
from system import find
from test_cli import cli, needs_blood

LINES = [
    line
    for line in pathlib.Path(__file__).with_name("libraries.txt").read_text().splitlines()
    if not line.startswith("#")
]


@needs_blood
@pytest.mark.parametrize("line", LINES, ids=lambda line: line.split()[0])
def test_library(line, tmp_path):
    name, header, *options = shlex.split(line)
    path = find(header)
    if not path:
        pytest.skip(f"{header} is not installed")
    # A folder in libraries.txt is written as on x86-64 Linux: it may be elsewhere here.
    root = str(path)[: -len(header) - 1]
    options = [o.replace("x86_64", platform.machine()).replace("/usr/include", root) for o in options]
    if root.startswith("/opt/homebrew"):
        options = [o.replace("/usr/lib/glib-2.0", "/opt/homebrew/lib/glib-2.0") for o in options] + ["-I", root]
    code, out, _ = cli("generate", path, "--name", f"lib_{name}", *options, "-o", tmp_path)
    assert code == 0, out
    code, out, _ = cli("verify", tmp_path)
    assert code == 0, out
