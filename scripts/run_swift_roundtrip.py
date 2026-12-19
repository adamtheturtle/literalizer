"""Swift JSON round-trip check (issue #1867).

Literalize the shared ``roundtrip_input.json`` document to a Swift
``let myData: Any = ...`` declaration, wrap it in a tiny ``main`` that
serializes ``myData`` back to JSON via ``JSONSerialization`` from
``Foundation`` and writes the bytes to stdout, run it with ``swift``,
and hand the emitted JSON to :func:`roundtrip_common.verify`.

This lives here, driven by a step of the ``lint-swift`` job in
``.github/workflows/lint.yml``, because that job is where the Swift
toolchain is installed.  It shares the same input and comparison logic
as the other per-language round-trip helpers.

The shared input's ``biginteger`` field is excluded from the comparison:
its 26-digit value overflows ``Int64`` (the widest signed integer the
Swift backend's literal output supports), so the program would not
compile if the field were kept.  Same shape as the Go, TypeScript and
Zig exclusions.
"""

import shutil
from pathlib import Path

import click

from literalizer.languages.swift import Swift
from scripts import roundtrip_common
lazy from literalizer import Language

_VAR_NAME = "myData"
_LABEL = "Swift"
_EXCLUDED_KEYS = ("biginteger",)


def _build_program(*, json_text: str, language: Language) -> str:
    """Return a runnable Swift program literalized from *json_text*."""
    trimmed_json = roundtrip_common.trim_keys(
        json_text=json_text,
        excluded_keys=_EXCLUDED_KEYS,
    )
    result = roundtrip_common.literalize_new_variable(
        language=language,
        json_text=trimmed_json,
        var_name=_VAR_NAME,
        pre_indent_level=1,
    )
    preamble = "\n".join((*result.preamble, *result.body_preamble))
    return (
        "import Foundation\n"
        f"{preamble}\n"
        f"{result.code}\n"
        "    let data = try JSONSerialization.data(\n"
        f"        withJSONObject: {_VAR_NAME},\n"
        "        options: [],\n"
        "    )\n"
        "    FileHandle.standardOutput.write(data)\n"
    )


def _check_array_inference(*, swift: str) -> None:
    """Round-trip both policies and assert exact nested array types."""
    case_dir = (
        Path(__file__).resolve().parent.parent
        / "tests/integration/cases/singleton_array_inference_policy"
    )
    json_text = (case_dir / "input.json").read_text(encoding="utf-8")
    checks = "\n".join(
        f'precondition(type(of: {_VAR_NAME}["{key}"]!) == '
        f"{'[' * depth}{leaf_type}{']' * depth}.self)"
        for key, depth, leaf_type in (
            ("below", 8, "Int"),
            ("boundary", 9, "Int"),
            ("multiple", 17, "Int"),
            ("text", 9, "String"),
            ("boolean", 9, "Bool"),
            ("float", 9, "Double"),
        )
    )
    for policy in Swift.array_inference_policies:
        program = _build_program(
            json_text=json_text,
            language=Swift(array_inference_policy=policy),
        )
        roundtrip_common.execute(
            label=f"Swift array inference {policy.name}",
            source_filename="main.swift",
            program=program + checks + "\n",
            steps=[
                roundtrip_common.Step(
                    args=[
                        swift,
                        "-swift-version",
                        "5",
                        "-warnings-as-errors",
                        "main.swift",
                    ],
                    failure_label="swift array inference run error",
                ),
            ],
            excluded_keys=(),
            expected_json=json_text,
            extra_files=None,
        )


@click.command()
def main() -> None:
    """Round-trip the shared document through the Swift backend."""
    json_text = roundtrip_common.input_for_capabilities(
        capabilities=Swift.variant_metadata.round_trip_capabilities,
    )
    program = _build_program(json_text=json_text, language=Swift())
    swift = shutil.which(cmd="swift")
    if swift is None or swift == "":
        swift = "swift"
    roundtrip_common.execute(
        label=_LABEL,
        source_filename="main.swift",
        program=program,
        steps=[
            roundtrip_common.Step(
                args=[
                    swift,
                    "-swift-version",
                    "5",
                    "-warnings-as-errors",
                    "main.swift",
                ],
                failure_label="swift run error",
            ),
        ],
        excluded_keys=_EXCLUDED_KEYS,
        expected_json=json_text,
        extra_files=None,
    )

    _check_array_inference(swift=swift)


if __name__ == "__main__":
    main()
