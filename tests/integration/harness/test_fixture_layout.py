"""Check that nested golden paths preserve native fixture behavior."""

lazy from pathlib import Path

from literalizer.languages.go import Go
from scripts.fixture_staging import stage_fixture_modules
from scripts.run_dart_fixtures import dart_fixture_bindings
from tests.integration.fixture_names import fixture_module_name
from tests.integration.language_specs import make_golden_path
from tests.integration.list_fixtures import CASES_DIR, fixture_paths


def test_nested_fixture_module_names(*, tmp_path: Path) -> None:
    """Stage a unique module and a public default from nested paths."""
    ordinary = CASES_DIR / "binary/goldens/haskell/ghc2021/base.hs"
    default = (
        CASES_DIR
        / "default_module_name/goldens/haskell/ghc2021/default_module_name.hs"
    )
    assert stage_fixture_modules(
        fixtures=(ordinary, default),
        workspace=tmp_path,
        default_module_name="Check",
    ) == ["Fixture_binary_Haskell", "Check"]
    assert (tmp_path / "Fixture_binary_Haskell.hs").read_bytes() == (
        ordinary.read_bytes()
    )
    assert (tmp_path / "Check.hs").read_bytes() == default.read_bytes()
    assert (
        fixture_module_name(
            golden_path=CASES_DIR / "binary/goldens/gleam/v1/combined.gleam"
        )
        == "Fixture_binary_gleam_combined"
    )


def test_nested_default_fixture_selection() -> None:
    """Include default-module fixtures only when requested."""
    ordinary = fixture_paths(extension=".java", version="jdk_16")
    complete = fixture_paths(
        extension=".java", version="jdk_16", include_default_module_names=True
    )
    assert set(complete) - set(ordinary) == {
        CASES_DIR
        / "default_module_name/goldens/java/jdk_16/default_module_name.java"
    }


def test_nested_version_and_variant_fixture_selection() -> None:
    """Select a pinned version and a variant-only case for native runs."""
    pinned = CASES_DIR / "empty_list/goldens/cpp/cpp14/version_cpp14.cpp"
    assert pinned in fixture_paths(extension=".cpp", version="cpp14")
    assert pinned not in fixture_paths(extension=".cpp", version="cpp17")

    multiline = (
        CASES_DIR
        / "multiline_string/goldens/haskell/ghc2021"
        / "string_format_double.hs"
    )
    assert multiline in fixture_paths(
        extension=".hs", version="ghc2021", language="Haskell"
    )
    assert (
        fixture_module_name(golden_path=multiline)
        == "Fixture_multiline_string_Haskell_string_format_double"
    )


def test_nested_reference_fixture_selection() -> None:
    """Select a fixture owned by the reference runner for native runs."""
    reference = (
        CASES_DIR / "literalize_ref_both_forms/goldens/gleam/v1/ref.gleam"
    )
    assert reference in fixture_paths(extension=".gleam", version="v1")
    assert (
        fixture_module_name(golden_path=reference)
        == "Fixture_literalize_ref_both_forms_gleam_ref"
    )


def test_nested_call_variant_fixture_selection() -> None:
    """Keep variant call fixtures visible with their original module names."""
    fixture = (
        CASES_DIR
        / "call_json_nested_ref_array/goldens/gleam/v1"
        / "json_type_gleam_json_json_call.gleam"
    )
    assert fixture in fixture_paths(extension=".gleam", version="v1")
    prefix = "Fixture_call_json_nested_ref_array"
    expected = f"{prefix}_gleam_json_type_gleam_json_json_call"
    assert fixture_module_name(golden_path=fixture) == expected


def test_new_case_has_a_path_before_generation(*, tmp_path: Path) -> None:
    """Resolve the golden path before creating its case directory."""
    case_dir = tmp_path / "new_case"
    assert (
        make_golden_path(
            parent=case_dir,
            name="Go",
            lang_cls=Go,
            version=Go.VersionFormats.V1_18,
        )
        == case_dir / "goldens/go/v1_18/base.go"
    )


def test_dart_binding_metadata_matches_native_selection() -> None:
    """Every selected Dart golden has an executable binding
    description.
    """
    assert dart_fixture_bindings().keys() == {
        path.resolve() for path in fixture_paths(extension=".dart")
    }
