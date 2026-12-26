"""Where the system keeps its headers."""

import pathlib
import platform
import sys

from blood_bindgen import target

if sys.platform == "darwin":
    INCLUDE = [target.output("xcrun", "--show-sdk-path") + "/usr/include"]
    BREW = pathlib.Path("/opt/homebrew")
    if BREW.is_dir():
        INCLUDE.append(f"{BREW}/include")
else:
    INCLUDE = ["/usr/include", f"/usr/include/{platform.machine()}-linux-gnu"]


def find(header: str) -> pathlib.Path | None:
    return next((p for p in (pathlib.Path(d, header) for d in INCLUDE) if p.is_file()), None)


def native(blood: str) -> str:
    """The examples and the README are written for x86-64, where `char` is signed."""
    if sys.platform == "linux" and platform.machine() == "aarch64":
        return blood.replace("Ptr<i8>", "Ptr<u8>")
    return blood


def homebrew(manifest: pathlib.Path, header: pathlib.Path):
    """Blood does not search Homebrew for libraries."""
    if str(header).startswith("/opt/homebrew"):
        manifest.write_text(manifest.read_text().replace("libs: [", 'ld_flags: ["-L/opt/homebrew/lib"], libs: ['))
