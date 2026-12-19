"""Crystal JSON round-trip check (issue #1867).

Literalize the shared ``roundtrip_input.json`` document to a Crystal
``my_data = JSON.parse(%(...))`` assignment via
``Crystal(json_type=JSON_ANY)``, append a ``print my_data.to_json``
statement, compile and run the resulting program with ``crystal run``,
and hand the emitted JSON to :func:`roundtrip_common.verify`.

This lives here, driven by a step of the ``lint-crystal`` job in
``.github/workflows/lint.yml``, because that job is where the Crystal
toolchain is already installed.  It shares the same input and
comparison logic as the other per-language round-trip helpers.

The shared input's ``biginteger`` field is excluded from the
comparison: its 26-digit value overflows the ``Int64`` integer node
that Crystal's ``JSON.parse`` exposes, same shape as the Go,
TypeScript, Zig, Swift, Rust, D and C++ exclusions.  The
``string_escapes`` field is excluded because the
``Crystal(json_type=JSON_ANY)`` backend rejects literal backslashes and
double quotes inside string values: they would be reinterpreted by the
``%(...)`` percent literal before the JSON parser sees them.
"""

import shutil

import click

from literalizer.languages.crystal import Crystal
from scripts import roundtrip_common

_VAR_NAME = "my_data"
_LABEL = "Crystal"
_EXCLUDED_KEYS = ("biginteger", "string_escapes")


def _build_program(*, json_text: str) -> str:
    """Return a runnable Crystal program literalized from *json_text*."""
    trimmed_json = roundtrip_common.trim_keys(
        json_text=json_text,
        excluded_keys=_EXCLUDED_KEYS,
    )
    result = roundtrip_common.literalize_new_variable(
        language=Crystal(
            json_type=Crystal.json_types.JSON_ANY,
        ),
        json_text=trimmed_json,
        var_name=_VAR_NAME,
        pre_indent_level=0,
    )
    preamble = "\n".join((*result.preamble, *result.body_preamble))
    return (
        f"{preamble}\n{result.code}\n"
        f'negative_zero = {_VAR_NAME}["negative_zero"].as_f\n'
        'raise "negative_zero lost its sign" unless negative_zero == 0.0 && \
'
        "  (1.0 / negative_zero) == -Float64::INFINITY\n"
        f"print {_VAR_NAME}.to_json\n"
    )


@click.command()
def main() -> None:
    """Round-trip the shared document through the Crystal backend."""
    json_text = roundtrip_common.input_for_capabilities(
        capabilities=Crystal.variant_metadata.round_trip_capabilities,
    )
    program = _build_program(json_text=json_text)
    crystal = shutil.which(cmd="crystal")
    if crystal is None or crystal == "":
        crystal = "crystal"
    roundtrip_common.execute(
        label=_LABEL,
        source_filename="main.cr",
        program=program,
        steps=[
            roundtrip_common.Step(
                args=[crystal, "run", "--error-on-warnings", "main.cr"],
                failure_label="crystal run error",
            ),
        ],
        excluded_keys=_EXCLUDED_KEYS,
        expected_json=json_text,
        extra_files=None,
    )


if __name__ == "__main__":
    main()
