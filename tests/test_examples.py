"""Builds every program in examples/ against its library and runs it."""

import functools
import http.server
import pathlib
import shlex
import shutil
import subprocess
import threading

import pytest
from system import find, homebrew, native
from test_cli import cli, needs_blood

EXAMPLES = pathlib.Path(__file__).parent.parent / "examples"
# header under /usr/include that must be installed -> what the program prints
EXPECTED = {
    "curl": ("curl/curl.h", "hello from the server\n"),
    "libuv": ("uv.h", "the timer fired 3 times\n"),
    "sqlite": ("sqlite3.h", "Rayuela, 1963\nPedro Páramo, 1955\n3 rows, 24 bytes of titles\n"),
    "zlib": ("zlib.h", "18890 -> 4495 -> 18890 bytes\nbad input: -3\n"),
}


@pytest.fixture
def url(tmp_path):
    (tmp_path / "hello.txt").write_text("hello from the server\n")
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=tmp_path)
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        yield f"http://127.0.0.1:{server.server_port}/hello.txt"
        server.shutdown()


@needs_blood
@pytest.mark.parametrize("name", [p.name for p in sorted(EXAMPLES.iterdir())])
def test_example(name, url, tmp_path):
    header, expected = EXPECTED[name]
    if not find(header):
        pytest.skip(f"{header} is not installed")
    shutil.copytree(EXAMPLES / name, tmp_path / "app")
    program = tmp_path / "app/main.blood"
    program.write_text(native(program.read_text()))
    (tmp_path / "workspace.blood").write_text(f'Workspace {{ members: ["app", "{name}"] }}\n')
    # The command is the one in the comment at the top of the program.
    command = (EXAMPLES / name / "main.blood").read_text().split("`blood-bindgen ")[1].split("`")[0]
    command = command.replace("/usr/include/", str(find(header))[: -len(header)])
    brew = ["-I", "/opt/homebrew/include"] if str(find(header)).startswith("/opt/homebrew") else []
    code, out, _ = cli(*shlex.split(command), *brew, cwd=tmp_path)
    assert code == 0, out
    homebrew(tmp_path / name / "package.blood", find(header))
    args = ["--", url] if name == "curl" else []
    r = subprocess.run(
        ["blood", "run", "app.main", "--db", tmp_path / ".store", *args], cwd=tmp_path, capture_output=True, text=True
    )
    assert (r.returncode, r.stdout) == (0, expected), r.stdout + r.stderr
