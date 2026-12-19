"""Benchmarks for :func:`literalize` covering the main hot paths.

Each case exercises a distinct code path so regressions localize cleanly:

* ``test_yaml_fast_path`` — comment-free YAML parsed by the C-backed
  ``typ='safe', pure=False`` loader and formatted without the
  round-trip comment resolver.
* ``test_yaml_with_comments`` — YAML containing line comments, forcing
  the slower round-trip loader and the comment-resolution phase.
* ``test_json_nested`` — large nested JSON document, exercising the
  formatter recursion and language-spec dispatch without the YAML
  machinery.
* ``test_json_large_flat_records`` — large flat JSON record array,
  exercising repeated dict/list/scalar rendering and large output
  generation.
* ``test_heterogeneous_widening`` — sibling dicts and lists with
  diverging inferred types, exercising the sequence/dict opener
  widening logic.
* ``test_json_large_flat_records_json_native`` — the same flat record
  array rendered by every language that opts into the shared
  JSON-native whole-document fast path, one benchmark per language.
* ``test_preamble_computation`` — preamble computation alone over a
  large document, isolating the document walks that every language
  pays regardless of the rendering strategy.  Preamble computation has
  no public entry point, so this one benchmarks the internal callable
  directly.
"""

import json
from typing import TYPE_CHECKING

import pytest
lazy from pytest_codspeed import BenchmarkFixture

from literalizer import InputFormat, Language, literalize, literalize_call
from literalizer._preamble import compute_preamble
from literalizer.languages.c import C
from literalizer.languages.cpp import Cpp
from literalizer.languages.crystal import Crystal
from literalizer.languages.elm import Elm
from literalizer.languages.erlang import Erlang
from literalizer.languages.gleam import Gleam
from literalizer.languages.haskell import Haskell
from literalizer.languages.kotlin import Kotlin
from literalizer.languages.ocaml import OCaml
from literalizer.languages.odin import Odin
from literalizer.languages.purescript import PureScript
from literalizer.languages.python import Python
from literalizer.languages.rust import Rust
from literalizer.languages.scala import Scala
from literalizer.languages.zig import Zig

if TYPE_CHECKING:
    from tests.integration.parsed_values import ParsedValue, Scalar

PYTHON: Language = Python(
    date_format=Python.date_formats.PYTHON,
    datetime_format=Python.datetime_formats.PYTHON,
    bytes_format=Python.bytes_formats.HEX,
    sequence_format=Python.sequence_formats.TUPLE,
    set_format=Python.set_formats.SET,
    variable_type_hints=Python.variable_type_hints_formats.NEVER,
)
RUST_JSON_VALUE: Language = Rust(json_type=Rust.json_types.SERDE_JSON_VALUE)


def _build_yaml_source(*, n_records: int, with_comments: bool) -> str:
    """Return a YAML document with *n_records* user entries."""
    lines: list[str] = []
    if with_comments:
        lines.append("# generated fixture")
    lines.append("users:")
    for i in range(n_records):
        lines.append(f"  - id: {i}")
        lines.append(f"    name: user_{i}")
        lines.append(f"    score: {i * 1.5}")
        effective_value = "false"
        if i % 2 == 0:
            effective_value = "true"
        lines.append(f"    active: {effective_value}")
        if with_comments:
            lines.append(f"    # record {i}")
    return "\n".join(lines) + "\n"


def _build_json_source(*, depth: int, fanout: int) -> str:
    """Return a JSON document nested to *depth* with ``fanout`` children
    per level.
    """

    def build(*, level: int) -> object:
        """Recursively construct a dict of the requested depth."""
        if level == 0:
            return {"id": level, "name": f"leaf_{level}", "value": 1.25}
        return {f"child_{i}": build(level=level - 1) for i in range(fanout)}

    return json.dumps(obj=build(level=depth))


def _build_json_flat_records(*, n_records: int) -> list[ParsedValue]:
    """Return repeated record-shaped mappings for a large JSON array."""
    records: list[ParsedValue] = []
    for i in range(n_records):
        tags: list[ParsedValue] = [f"tag_{i % 10}", f"group_{i % 25}"]
        metrics: dict[Scalar, ParsedValue] = {
            "views": i * 3,
            "clicks": i % 17,
            "ratio": (i % 100) / 100,
        }
        record: dict[Scalar, ParsedValue] = {
            "id": i,
            "name": f"user_{i}",
            "active": i % 2 == 0,
            "score": i * 1.25,
            "tags": tags,
            "metrics": metrics,
        }
        records.append(record)
    return records


_YAML_FAST = _build_yaml_source(n_records=100, with_comments=False)
_YAML_WITH_COMMENTS = _build_yaml_source(n_records=100, with_comments=True)
_YAML_WIDE_MAPPING_WITH_COMMENTS = (
    "# generated fixture\n"
    + "\n".join(
        f"key_{index}: {index} # value {index}" for index in range(1_000)
    )
    + "\n"
)
_JSON_NESTED = _build_json_source(depth=4, fanout=4)
_PREAMBLE_DATA = _build_json_flat_records(n_records=1_000)
_JSON_LARGE_FLAT_RECORDS = json.dumps(obj=_PREAMBLE_DATA)
_JSON_HETEROGENEOUS = json.dumps(
    obj={
        "rows": [
            {"x": 1, "y": "a", "tags": [1, 2, 3]},
            {"x": 2.5, "y": "b", "tags": ["a", "b"]},
            {"x": True, "y": "c", "tags": []},
        ]
        * 20,
    },
)


def _run(*, source: str, input_format: InputFormat) -> str:
    """Literalize *source* to Python and return the rendered code."""
    return literalize(
        source=source,
        input_format=input_format,
        language=PYTHON,
    ).code


def _run_json_native(*, source: str, language: Language) -> str:
    """Literalize JSON to *language*'s dynamic JSON node type."""
    return literalize(
        source=source,
        input_format=InputFormat.JSON,
        language=language,
    ).code


def test_yaml_fast_path(*, benchmark: BenchmarkFixture) -> None:
    """Comment-free YAML through the C-backed safe loader."""
    _ = benchmark(_run, source=_YAML_FAST, input_format=InputFormat.YAML)


def test_yaml_with_comments(*, benchmark: BenchmarkFixture) -> None:
    """YAML with comments, forcing the round-trip loader and resolver."""
    _ = benchmark(
        _run,
        source=_YAML_WITH_COMMENTS,
        input_format=InputFormat.YAML,
    )


def test_yaml_wide_mapping_comments(*, benchmark: BenchmarkFixture) -> None:
    """A wide mapping guards linear comment-node lookup."""
    _ = benchmark(
        _run,
        source=_YAML_WIDE_MAPPING_WITH_COMMENTS,
        input_format=InputFormat.YAML,
    )


def test_json_nested(*, benchmark: BenchmarkFixture) -> None:
    """Deeply nested JSON exercising formatter recursion."""
    _ = benchmark(_run, source=_JSON_NESTED, input_format=InputFormat.JSON)


def test_json_large_flat_records(*, benchmark: BenchmarkFixture) -> None:
    """Flat JSON record array exercising high-volume rendering."""
    _ = benchmark(
        _run,
        source=_JSON_LARGE_FLAT_RECORDS,
        input_format=InputFormat.JSON,
    )


def test_scala_scalar_arguments(*, benchmark: BenchmarkFixture) -> None:
    """Measure a call that needs no collection shape inference."""
    _ = benchmark(
        literalize_call,
        source="[[2, 200]]",
        input_format=InputFormat.JSON,
        language=Scala(),
        target_function="update_score",
        parameter_names=["player_id", "score"],
    )


def _run_small_cpp_call() -> str:
    """Render the small calls repeated throughout generated guides."""
    return literalize_call(
        source="[[2, 200]]",
        input_format=InputFormat.JSON,
        language=Cpp(),
        target_function="update_score",
        parameter_names=["player_id", "score"],
    ).code


def test_cpp_small_call(*, benchmark: BenchmarkFixture) -> None:
    """Include checked resolver construction in the per-render cost."""
    _ = benchmark(_run_small_cpp_call)


def _run_small_cpp14_call() -> str:
    """Render a small call with the C++14 carrier traversal enabled."""
    return literalize_call(
        source="[[2, 200]]",
        input_format=InputFormat.JSON,
        language=Cpp(language_version=Cpp.VersionFormats["CPP14"]),
        target_function="update_score",
        parameter_names=["player_id", "score"],
    ).code


def test_cpp14_small_call(*, benchmark: BenchmarkFixture) -> None:
    """Include checked C++14 visitor construction in the per-render
    cost.
    """
    _ = benchmark(_run_small_cpp14_call)


# Every language registered on the shared JSON-native fast path, each
# with the ``json_type`` mode that qualifies for it.  Keep in sync with
# the ``register_json_native_document_fast`` calls in
# :mod:`literalizer.languages`.
@pytest.mark.parametrize(
    argnames="language",
    argvalues=[
        C(json_type=C.json_types.CJSON),
        Cpp(json_type=Cpp.json_types.NLOHMANN_JSON),
        Crystal(json_type=Crystal.json_types.JSON_ANY),
        Elm(json_type=Elm.json_types.JSON_ENCODE_VALUE),
        Erlang(json_type=Erlang.json_types.OTP_JSON),
        Gleam(json_type=Gleam.json_types.GLEAM_JSON_JSON),
        Haskell(json_type=Haskell.json_types.AESON_VALUE),
        Kotlin(json_type=Kotlin.json_types.KOTLINX_JSON_ELEMENT),
        OCaml(json_type=OCaml.json_types.YOJSON_SAFE_T),
        Odin(json_type=Odin.json_types.JSON_VALUE),
        PureScript(json_type=PureScript.json_types.ARGONAUT_JSON),
        RUST_JSON_VALUE,
        Scala(json_type=Scala.json_types.CIRCE),
        Zig(json_type=Zig.json_types.STD_JSON_VALUE),
    ],
    ids=lambda language, /: type(language).__name__,
)
def test_json_large_flat_records_json_native(
    *,
    benchmark: BenchmarkFixture,
    language: Language,
) -> None:
    """Large JSON record array through the JSON-native fast path."""
    _ = benchmark(
        _run_json_native,
        source=_JSON_LARGE_FLAT_RECORDS,
        language=language,
    )


def test_heterogeneous_widening(*, benchmark: BenchmarkFixture) -> None:
    """Sibling collections with diverging inferred types."""
    _ = benchmark(
        _run,
        source=_JSON_HETEROGENEOUS,
        input_format=InputFormat.JSON,
    )


def test_preamble_computation(*, benchmark: BenchmarkFixture) -> None:
    """Preamble computation over a large document, without rendering."""
    _ = benchmark(
        compute_preamble,
        data=_PREAMBLE_DATA,
        language=PYTHON,
        has_variable_declaration=True,
    )
