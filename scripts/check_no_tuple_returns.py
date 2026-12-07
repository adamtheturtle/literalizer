"""Check for tuple returns beyond the existing source baseline."""

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path
from subprocess import run
from typing import TypedDict

from pydantic import TypeAdapter


class _Diagnostic(TypedDict):
    """Fields used from a no-tuple-returns JSON diagnostic."""

    path: str
    line: int
    column: int
    code: str
    message: str


def _fingerprint(diagnostic: _Diagnostic, lines: list[str]) -> str:
    """Identify a finding by its source text rather than its line
    number.
    """
    anchor = lines[diagnostic["line"] - 1].strip()
    return f"{diagnostic['code']} {diagnostic['message']} | {anchor}"


def main() -> int:
    """Check all production files and report findings beyond the
    baseline.
    """
    result = run(
        args=[
            sys.executable,
            "-m",
            "no_tuple_returns",
            "--output-format",
            "json",
            "src/literalizer",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode not in {0, 1}:
        _ = sys.stderr.write(result.stderr)
        return result.returncode

    diagnostics = TypeAdapter[list[_Diagnostic]](
        type=list[_Diagnostic],
    ).validate_json(result.stdout, strict=True)
    baseline = TypeAdapter[dict[str, list[str]]](
        type=dict[str, list[str]],
    ).validate_json(
        Path(__file__)
        .with_name(name="no_tuple_returns_baseline.json")
        .read_text(encoding="utf-8"),
        strict=True,
    )
    allowances = {
        source: Counter(findings) for source, findings in baseline.items()
    }
    sources: dict[str, list[str]] = {}
    failed = False
    for diagnostic in diagnostics:
        source = diagnostic["path"]
        if source not in sources:
            sources[source] = (
                Path(source).read_text(encoding="utf-8").splitlines()
            )
        fingerprint = _fingerprint(
            diagnostic=diagnostic, lines=sources[source]
        )
        remaining = allowances.get(source)
        if remaining is not None and remaining[fingerprint] > 0:
            remaining[fingerprint] -= 1
            continue
        failed = True
        _ = sys.stdout.write(
            f"{source}:{diagnostic['line']}:{diagnostic['column']}: "
            f"{diagnostic['code']} {diagnostic['message']}\n"
        )
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
