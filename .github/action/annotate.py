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
    return entry.get("function") or entry.get("struct") or entry.get("enum") or entry["constant"]


def fail(text: str, code: int = 2):
    print(f"::error::{escape(text)}")
    sys.exit(code)


def md_cell(text: str) -> str:
    return text.replace("\r\n", " ").replace("\r", " ").replace("\n", " ").replace("|", "\\|")


def write_output(out: dict):
    path = os.environ.get("GITHUB_OUTPUT")
    if not path:
        return
    lines = [f"ok={'true' if out.get('ok') else 'false'}"]
    lines += [f"{k}={len(out[k])}" for k in ("correct", "incorrect", "unchecked")]
    with open(path, "a", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def write_summary(out: dict):
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    lines = [
        "### blood-bindgen check",
        "",
        "| Status | Count |",
        "| --- | ---: |",
        *(f"| {k} | {len(out[k])} |" for k in ("correct", "incorrect", "unchecked")),
    ]
    if out["incorrect"]:
        lines += [
            "",
            "| Declaration | Location | Differences |",
            "| --- | --- | --- |",
            *(
                f"| `{md_cell(name(entry))}` | `{md_cell(os.path.relpath(entry['file']))}:{entry['line']}` "
                f"| {md_cell('; '.join(entry['differences']))} |"
                for entry in out["incorrect"]
            ),
        ]
    if out["unchecked"]:
        lines += [
            "",
            "| Declaration | Location | Reason |",
            "| --- | --- | --- |",
            *(
                f"| `{md_cell(name(entry))}` | `{md_cell(os.path.relpath(entry['file']))}:{entry['line']}` "
                f"| {md_cell(entry['why'])}{' (allowed)' if entry.get('allowed') else ''} |"
                for entry in out["unchecked"]
            ),
        ]
    with open(path, "a", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def main():
    try:
        bindings, options = (shlex.split(os.environ[name]) for name in ("BINDINGS", "ARGS"))
        allow_unchecked = shlex.split(os.environ.get("ALLOW_UNCHECKED", ""))
        only = shlex.split(os.environ.get("ONLY", ""))
        exclude = shlex.split(os.environ.get("EXCLUDE", ""))
        struct = shlex.split(os.environ.get("STRUCT", ""))
        std = os.environ.get("STD", "").strip()
    except ValueError as e:
        fail(
            f"usage error. {e} in `bindings`, `args`, `allow-unchecked`, `only`, `exclude`, `struct`, or `std`. "
            "Quote a name with a quote or backslash"
        )
    # argparse treats everything after the separator as a binding path.
    end = options.index("--") if "--" in options else len(options)
    flags = options[:end]
    for pattern in allow_unchecked:
        flags.extend(["--allow-unchecked", pattern])
    for pattern in only:
        flags.extend(["--only", pattern])
    for pattern in exclude:
        flags.extend(["--exclude", pattern])
    for pair in struct:
        flags.extend(["--struct", pair])
    if std:
        flags.extend(["--std", std])
    fail_on_unchecked = (
        os.environ.get("FAIL_ON_UNCHECKED", "").strip().lower() == "true" or "--fail-on-unchecked" in flags
    )
    if fail_on_unchecked and "--fail-on-unchecked" not in flags:
        flags.append("--fail-on-unchecked")
    command = [
        sys.executable,
        "-P",
        "-m",
        "blood_bindgen",
        "check",
        *flags,
        "--format",
        "json",
        os.environ["HEADER"],
        *bindings,
        *options[end:],
    ]
    r = subprocess.run(command, stdout=subprocess.PIPE, text=True)
    if not r.stdout.startswith("{"):  # `--help`, or libclang crashed
        fail(f"blood-bindgen check gave no result (exit code {r.returncode})")
    out = json.loads(r.stdout)
    if "error" in out:
        fail(". ".join([out["error"], *out["details"], out["fix"]]), r.returncode)
    warn_on_unchecked = os.environ.get("WARN_ON_UNCHECKED", "").strip().lower() == "true"
    for entry in out["incorrect"]:
        print(annotation("error", entry, f"{name(entry)}: {'; '.join(entry['differences'])}"))
    for entry in out["unchecked"]:
        if not entry.get("allowed") and fail_on_unchecked:
            print(annotation("error", entry, f"{name(entry)}: {entry['why']}"))
        elif not entry.get("allowed") and warn_on_unchecked:
            print(annotation("warning", entry, f"{name(entry)}: {entry['why']}"))
        else:
            label = "not checked (allowed)" if entry.get("allowed") else "not checked"
            print(f"{label}: {name(entry)} ({entry['file']}:{entry['line']}): {entry['why']}")
    write_output(out)
    if os.environ.get("SUMMARY", "true").strip().lower() != "false":
        write_summary(out)
    print(", ".join(f"{len(out[k])} {k}" for k in ("correct", "incorrect", "unchecked")))
    sys.exit(r.returncode)


main()
