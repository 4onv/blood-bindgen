# Roadmap

Focused on making `blood-bindgen check` and `generate` reliable enough for Blood projects to run in CI.

## v0.5.0

Released in `main` (pending final `macos` / `latest-blood` run and tag):
- Expanded `check` coverage: C-like `@repr(<int>)` enums, shift/`as`-cast/bitwise/octal/multiplicative constant expressions, C++/Objective-C constants and enumerators, stricter unchecked diagnostics.
- Expanded Doxygen translation and deprecation markers across structs, fields, enumerators, and constants.
- `--exclude GLOB` for `generate`, `--dry-run`, `--std`, and parallel verification probes.
- GitHub Action reporting: `GITHUB_STEP_SUMMARY` Markdown table (#95) and `warn-on-unchecked` input (#112).

## v0.6.0

- Remaining `check` constant evaluation improvements (#134 unary `+` floats, #135 boolean-to-int casts) and human-readable `--format text` output (#100).
- Broader `check` accuracy on real-world Blood shims (fewer false `unchecked` entries across C/C++/Obj-C headers).
- Clearer action diagnostics so teams can adopt `blood-bindgen` incrementally (fail on `incorrect`, warn on `unchecked`).
- Additional real-world library tests and `examples/` covering callback-heavy C libraries.

## Ecosystem adoption

- Ready-to-run CI workflow using `DiegoCraft26/blood-bindgen` in active Blood projects that already benefited from `check` bug fixes (`sudu`, `blood-metal`, `ichor`, `sherpa-onnx-blood`).
- Keep `blood-bindgen` aligned with new Blood compiler releases (`0.0.25+`).

## How we work

1. **One scoped issue per change.** Check open issues labeled `good first issue` or `help wanted`. Comment on the issue to claim it before opening a PR so two people do not duplicate work.
2. **One change per PR.** Keep diffs small and include a test that fails without the fix.
3. **CI is the gate.** Linux runs automatically on PRs; `ruff check . && ruff format --check .` must pass. If you cannot run Blood tests locally, open the PR anyway and say so.
4. **Fast reviews.** Clean PRs with green CI are squash-merged quickly and credited in `CHANGELOG.md`. Duplicate PRs close in favor of the earliest complete submission with passing tests.
