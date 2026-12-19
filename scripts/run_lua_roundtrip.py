"""Lua JSON round-trip check (issue #1867).

Literalize the shared ``roundtrip_input.json`` document to a Lua
``local my_data = ...`` assignment, wrap it in a tiny script that prints
``dkjson.encode(my_data)``, run it under ``lua``, and hand the emitted
JSON to :func:`roundtrip_common.verify`.

This lives here, driven by the ``Lua roundtrip`` step of the
``lint-fast`` job in ``.github/workflows/lint.yml``, because that job is
where the Lua toolchain is installed and the ``dkjson`` rock is
provisioned (``LUA_PATH``/``LUA_CPATH`` are exported there so
``require "dkjson"`` resolves).  It shares the same input and comparison
logic as the other per-language round-trip helpers.

Lua has no standard-library JSON serializer; ``dkjson`` is the pure-Lua
library option, preferred over hand-rolling one per the issue brief.

Three top-level keys are excluded from the comparison:

* ``biginteger`` — its 26-digit value overflows Lua's 64-bit integer so
  the literalized program parses the literal as a ``double`` (``1e+26``),
  same shape as the Go, TypeScript, Zig, Swift, Rust, D, and C++
  exclusions.
* ``float_large_exponent`` — this is a target-runtime serializer limit,
  not a literalizer formatter limit.  The literalizer emits a valid Lua
  numeric literal that the Lua interpreter parses to exactly
  ``1.7976931348623157e308``; round-tripping then fails when ``dkjson``
  re-encodes via ``tostring``, which uses Lua 5.4's ``%.14g`` default
  and rounds the value to ``1.7976931348623e+308``, losing trailing
  significant digits.  Picking a JSON encoder with higher precision
  (or formatting numbers via ``string.format`` with ``%.17g`` before
  encoding) is outside the literalizer's scope.
* ``empty_object`` — Lua represents both arrays and objects as bare
  tables and an empty ``{}`` is genuinely ambiguous, so the literalizer
  raises :class:`literalizer.exceptions.UnrepresentableEmptyDictError`
  on this language.  The field is trimmed from the input *before*
  literalization (same shape as the PHP and R exclusions).
"""

import json
import shutil
from pathlib import Path

import click

from literalizer import CollectionLayout, InputFormat, NewVariable, literalize
from literalizer.languages.lua import Lua
from scripts import roundtrip_common

_VAR_NAME = "my_data"
_LABEL = "Lua"
_EXCLUDED_KEYS = ("biginteger", "float_large_exponent", "empty_object")
_OPTION_PAIR_CONSUMER = Path(__file__).with_name(
    name="lua_option_pair_consumer.lua"
)


def _build_program(*, json_text: str) -> str:
    """Return a runnable Lua program literalized from *json_text*."""
    trimmed_json = roundtrip_common.trim_keys(
        json_text=json_text,
        excluded_keys=_EXCLUDED_KEYS,
    )
    result = roundtrip_common.literalize_new_variable(
        language=Lua(),
        json_text=trimmed_json,
        var_name=_VAR_NAME,
        pre_indent_level=0,
    )
    preamble = "\n".join((*result.preamble, *result.body_preamble))
    return (
        'local json = require "dkjson"\n'
        f"{preamble}\n"
        f"{result.code}\n"
        f"io.write(json.encode({_VAR_NAME}))\n"
    )


def _check_option_pairs(*, lua: str) -> None:
    """Cover each string, integer and layout pair in four programs."""
    source = json.dumps(
        obj={
            "text": "single ' and double \" quotes, backslash \\, café\n",
            "count": -42,
            "nested": [17, "leaf"],
        }
    )
    consumer = _OPTION_PAIR_CONSUMER.read_text(encoding="utf-8")
    for string_format, integer_format, layout in (
        (
            Lua.string_formats.DOUBLE,
            Lua.integer_formats.DECIMAL,
            CollectionLayout.COMPACT,
        ),
        (
            Lua.string_formats.DOUBLE,
            Lua.integer_formats.HEX,
            CollectionLayout.MULTILINE,
        ),
        (
            Lua.string_formats.SINGLE,
            Lua.integer_formats.DECIMAL,
            CollectionLayout.MULTILINE,
        ),
        (
            Lua.string_formats.SINGLE,
            Lua.integer_formats.HEX,
            CollectionLayout.COMPACT,
        ),
    ):
        result = literalize(
            source=source,
            input_format=InputFormat.JSON,
            language=Lua(
                string_format=string_format,
                integer_format=integer_format,
            ),
            variable_form=NewVariable(name=_VAR_NAME, modifiers=frozenset()),
            collection_layout=layout,
        )
        data_source = "\n".join(
            (
                *result.preamble,
                *result.body_preamble,
                result.code,
                f"return {_VAR_NAME}",
            )
        )
        roundtrip_common.execute(
            label=(
                f"{_LABEL} {string_format.name}/{integer_format.name}/"
                f"{layout.name}"
            ),
            source_filename="check.lua",
            program=consumer,
            steps=[
                roundtrip_common.Step(
                    args=[lua, "check.lua"],
                    failure_label="Lua option pair error",
                ),
            ],
            excluded_keys=(),
            expected_json=source,
            extra_files={"option_data.lua": data_source},
        )


@click.command()
def main() -> None:
    """Round-trip the shared document through the Lua backend."""
    json_text = roundtrip_common.input_for_capabilities(
        capabilities=Lua.variant_metadata.round_trip_capabilities,
    )
    program = _build_program(json_text=json_text)
    lua = shutil.which(cmd="lua")
    if lua is None or lua == "":
        lua = "lua"
    roundtrip_common.execute(
        label=_LABEL,
        source_filename="main.lua",
        program=program,
        steps=[
            roundtrip_common.Step(
                args=[lua, "main.lua"],
                failure_label="lua runtime error",
            ),
        ],
        excluded_keys=_EXCLUDED_KEYS,
        expected_json=json_text,
        extra_files=None,
    )
    _check_option_pairs(lua=lua)


if __name__ == "__main__":
    main()
