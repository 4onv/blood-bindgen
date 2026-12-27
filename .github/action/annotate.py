"""The step of action.yml: runs `blood-bindgen check`, and marks each wrong declaration in the pull request."""

import json
import os
import shlex
import subprocess
import sys


def escape(text: str) -> str:
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def annotation(level: str, entry: dict, text: str) -> str:
    # In a property, `:` and `,` have a meaning too.
    file = escape(os.path.relpath(entry["file"])).replace(":", "%3A").replace(",", "%2C")
    return f"::{level} file={file},line={entry['line']}::{escape(text)}"


def name(entry: dict) -> str:
    return entry.get("function") or entry.get("struct") or entry["constant"]


def main():
    bindings, options = (shlex.split(os.environ[name]) for name in ("BINDINGS", "ARGS"))
    command = [sys.executable, "-m", "blood_bindgen", "check", os.environ["HEADER"], *bindings, *options]
    r = subprocess.run(command, stdout=subprocess.PIPE, text=True)
    out = json.loads(r.stdout)
    if "error" in out:
        print(f"::error::{escape('. '.join([out['error'], *out['details'], out['fix']]))}")
        sys.exit(r.returncode)
    for entry in out["incorrect"]:
        print(annotation("error", entry, f"{name(entry)}: {'; '.join(entry['differences'])}"))
    for entry in out["unchecked"]:
        print(f"not checked: {name(entry)} ({entry['file']}:{entry['line']}): {entry['why']}")
    print(", ".join(f"{len(out[k])} {k}" for k in ("correct", "incorrect", "unchecked")))
    sys.exit(r.returncode)


main()
