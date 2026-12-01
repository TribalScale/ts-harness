"""Read test runner output: which tests failed, which were flaky, which were slowest.

Best effort and stack-agnostic: each parser looks for the plain-text shape one runner prints by
default and returns nothing when it does not recognise the output. Identifiers are stable across
runs of the same suite (no line numbers, no worker or project prefixes), so a test that fails on
the base branch and in a ticket's run has the same identifier in both:

- Playwright (and playwright-bdd): ``<spec file> › <describe> › <title>`` from the numbered failure
  headers (``1) [chromium] › file:12:3 › Feature › Scenario``); the ``N flaky`` block lists tests
  that failed and then passed on Playwright's own retry; ``✓ ... (2.1s)`` lines give durations.
- Cucumber.js: ``<feature file> › <scenario>`` from ``1) Scenario: Name # features/x.feature:10``.
- behave: ``<feature file> › <scenario>`` from the ``Failing scenarios:`` block.
- Vitest: ``<file> › <suite> › <test>`` from ``FAIL  file > suite > test`` (a bare ``FAIL file`` is
  the file); ``✓ file (5 tests) 1234ms`` lines give per-file durations.
- Jest: ``<file> › <suite> › <test>`` from ``●`` headers after a ``FAIL file`` line;
  ``PASS file (5.1 s)`` gives per-file durations.
- pytest: ``<file>::<test>`` from ``FAILED``/``ERROR`` summary lines; ``--durations`` output gives
  durations.
"""

from __future__ import annotations

import re
from typing import Any

_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_SEP = " › "
MAX_TESTS = 50
EXCERPT_CHARS = 600

_PW_HEADER = re.compile(
    r"^\s*\d+\)\s+(?:\[[^\]]*\]\s+›\s+)?(?P<file>[^\s›]+?):\d+:\d+\s+›\s+(?P<title>.+?)\s*(?:[─━-]{3,}.*)?$",
    re.MULTILINE,
)
_PW_FLAKY_BLOCK = re.compile(r"^\s*\d+\s+flaky\s*$(?P<body>(?:\n\s+(?:\[[^\]]*\]\s+›\s+)?[^\n]+:\d+:\d+\s+›[^\n]*)+)", re.MULTILINE)
_PW_LISTED = re.compile(r"^\s+(?:\[[^\]]*\]\s+›\s+)?(?P<file>[^\s›]+?):\d+:\d+\s+›\s+(?P<title>.+?)\s*$", re.MULTILINE)
_PW_PASSED = re.compile(
    r"^\s*(?:✓|ok)\s+\d+\s+(?:\[[^\]]*\]\s+›\s+)?(?P<file>[^\s›]+?):\d+:\d+\s+›\s+(?P<title>.+?)\s+\((?P<num>[\d.]+)(?P<unit>ms|s|m)\)\s*$",
    re.MULTILINE,
)
_CUCUMBER = re.compile(r"^\s*\d+\)\s+Scenario(?: Outline)?:\s+(?P<title>.+?)\s+#\s+(?P<file>\S+?\.feature):\d+", re.MULTILINE)
_BEHAVE_BLOCK = re.compile(r"^Failing scenarios:\s*$(?P<body>(?:\n\s+\S+\.feature:\d+\s+.+)+)", re.MULTILINE)
_BEHAVE_LINE = re.compile(r"^\s+(?P<file>\S+?\.feature):\d+\s+(?P<title>.+?)\s*$", re.MULTILINE)
_VITEST_FAIL = re.compile(r"^\s*FAIL\s+(?:\|[^|]+\|\s+)?(?P<file>\S+?\.(?:test|spec)\.[cm]?[jt]sx?)(?:\s+>\s+(?P<names>.+?))?\s*(?:\[[^\]]*\])?\s*$", re.MULTILINE)
_VITEST_FILE_TIME = re.compile(
    r"^\s*(?:✓|❯|×)\s+(?:\|[^|]+\|\s+)?(?P<file>\S+?\.(?:test|spec)\.[cm]?[jt]sx?)\s+\(\d+\s+tests?[^)]*\)\s+(?P<num>[\d.]+)(?P<unit>ms|s)\s*$",
    re.MULTILINE,
)
_JEST_FILE = re.compile(r"^\s*(?P<state>FAIL|PASS)\s+(?P<file>\S+?\.(?:test|spec)\.[cm]?[jt]sx?)(?:\s+\((?P<num>[\d.]+)\s*(?P<unit>ms|s)\))?\s*$", re.MULTILINE)
_JEST_TEST = re.compile(r"^\s*●\s+(?P<names>.+?)\s*$", re.MULTILINE)
_PYTEST = re.compile(r"^(?:FAILED|ERROR)\s+(?P<id>\S+?\.py(?:::\S+)?)(?:\s+-\s+.*)?$", re.MULTILINE)
_PYTEST_DURATION = re.compile(r"^(?P<num>[\d.]+)s\s+(?:call|setup|teardown)\s+(?P<id>\S+\.py::\S+)\s*$", re.MULTILINE)


def clean(output: str) -> str:
    return _ANSI.sub("", output or "")


def _title(text: str) -> str:
    """``a > b`` and ``a › b`` read the same; trailing timings and retry markers dropped."""
    text = re.sub(r"\s+\((?:retry #\d+|[\d.]+(?:ms|s|m))\)\s*$", "", text.strip())
    parts = [part.strip() for part in re.split(r"\s+[›>]\s+", text) if part.strip()]
    return _SEP.join(parts)


def _ident(file: str, title: str = "") -> str:
    file = file.strip().removeprefix("./")
    title = _title(title)
    return f"{file}{_SEP}{title}" if title else file


def _add(found: list[str], ident: str) -> None:
    if ident and ident not in found and len(found) < MAX_TESTS:
        found.append(ident)


def failed_tests(output: str) -> list[str]:
    """Identifiers of the tests the output reports failing (empty: none recognised)."""
    text = clean(output)
    found: list[str] = []
    flaky = set(flaky_tests(text))
    for match in _PW_HEADER.finditer(text):
        ident = _ident(match.group("file"), match.group("title"))
        if ident not in flaky:
            _add(found, ident)
    for match in _CUCUMBER.finditer(text):
        _add(found, _ident(match.group("file"), match.group("title")))
    for block in _BEHAVE_BLOCK.finditer(text):
        for match in _BEHAVE_LINE.finditer(block.group("body")):
            _add(found, _ident(match.group("file"), match.group("title")))
    jest_file = ""
    jest_seen = False
    for line in text.splitlines():
        file_match = _JEST_FILE.match(line)
        if file_match:
            jest_file = file_match.group("file") if file_match.group("state") == "FAIL" else ""
            continue
        test_match = _JEST_TEST.match(line)
        if test_match and jest_file and "Test suite failed to run" not in line:
            jest_seen = True
            _add(found, _ident(jest_file, test_match.group("names")))
    for match in _VITEST_FAIL.finditer(text):
        names = match.group("names") or ""
        ident = _ident(match.group("file"), names)
        if not names and (jest_seen or any(item.startswith(ident + _SEP) for item in found)):
            continue  # the file header of tests already listed
        _add(found, ident)
    for match in _PYTEST.finditer(text):
        _add(found, match.group("id").removeprefix("./"))
    return found


def flaky_tests(output: str) -> list[str]:
    """Tests the runner itself reported flaky (failed, then passed on its own retry): Playwright."""
    found: list[str] = []
    for block in _PW_FLAKY_BLOCK.finditer(clean(output)):
        for match in _PW_LISTED.finditer(block.group("body")):
            _add(found, _ident(match.group("file"), match.group("title")))
    return found


def _seconds(num: str, unit: str) -> float:
    value = float(num)
    return value / 1000 if unit == "ms" else value * 60 if unit == "m" else value


def slowest(output: str, limit: int = 10) -> list[dict[str, Any]]:
    """The slowest tests (or test files, when the runner only times files), slowest first."""
    text = clean(output)
    times: dict[str, float] = {}

    def put(ident: str, seconds: float) -> None:
        if ident and seconds > times.get(ident, -1):
            times[ident] = seconds

    for match in _PW_PASSED.finditer(text):
        put(_ident(match.group("file"), match.group("title")), _seconds(match.group("num"), match.group("unit")))
    for match in _VITEST_FILE_TIME.finditer(text):
        put(_ident(match.group("file")), _seconds(match.group("num"), match.group("unit")))
    for match in _JEST_FILE.finditer(text):
        if match.group("num"):
            put(_ident(match.group("file")), _seconds(match.group("num"), match.group("unit")))
    for match in _PYTEST_DURATION.finditer(text):
        put(match.group("id"), float(match.group("num")))
    ranked = sorted(times.items(), key=lambda item: -item[1])[:limit]
    return [{"test": ident, "seconds": round(seconds, 2)} for ident, seconds in ranked]


def excerpt(output: str, ident: str, limit: int = EXCERPT_CHARS) -> str:
    """The output around the first mention of the test (its title, else its file)."""
    text = clean(output)
    file, _, title = ident.partition(_SEP)
    needles = [title.split(_SEP)[-1]] if title else []
    needles += [file.split("::")[-1], file]
    for needle in needles:
        if not needle:
            continue
        at = text.find(needle)
        if at >= 0:
            start = text.rfind("\n", 0, at) + 1
            return text[start:start + limit].strip()
    return text[-limit:].strip()


def test_file(ident: str) -> str:
    """The file part of an identifier."""
    return ident.split(_SEP, 1)[0].split("::", 1)[0]


def summarize(output: str) -> dict[str, Any]:
    """``failed_tests``, ``flaky_tests`` and ``slowest`` for a check record (empty keys left out)."""
    out: dict[str, Any] = {}
    failed = failed_tests(output)
    if failed:
        out["failed_tests"] = failed
    flaky = flaky_tests(output)
    if flaky:
        out["flaky_tests"] = flaky
    slow = slowest(output)
    if slow:
        out["slowest"] = slow
    return out
