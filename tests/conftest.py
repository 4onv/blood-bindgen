"""`--fail-on-skip`, so that the CI does not pass because something that it should have is missing."""

import pytest

# What the CI on Linux cannot run.
EXPECTED = {
    "SDL3/SDL.h is not installed",  # Ubuntu 24.04 has no package of it
    "C++ does not apply the pragma to an earlier declaration as C does",
    "uses x86 intrinsics",
    "Blood adds no flags on this processor",
}


def pytest_addoption(parser):
    parser.addoption("--fail-on-skip", action="store_true", help="fail if a test that the CI can run is skipped")


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item, call):
    report = yield
    skip = call.excinfo.value if call.excinfo else None
    if item.config.getoption("--fail-on-skip") and isinstance(skip, pytest.skip.Exception) and skip.msg not in EXPECTED:
        report.outcome, report.longrepr = "failed", f"skipped: {skip.msg}"
    return report
