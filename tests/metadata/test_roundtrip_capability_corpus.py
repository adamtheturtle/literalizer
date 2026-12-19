"""Audit required per-language round-trip capability declarations."""

from pydantic import BaseModel, TypeAdapter

from literalizer import RoundTripCapability
from literalizer.languages import all_languages
from tests.toml_cases import load_toml_cases


class _RoundTripCases(BaseModel, extra="forbid", frozen=True):
    """The complete declarative round-trip capability audit."""

    audited_languages: dict[str, frozenset[RoundTripCapability]]


_CASES = TypeAdapter(type=_RoundTripCases).validate_python(
    load_toml_cases(name="roundtrip_capabilities")
)


def test_audited_languages_declare_their_supported_groups() -> None:
    """Each audited backend declares exactly its TOML-recorded groups."""
    for language_cls in all_languages():
        name = language_cls.__name__
        expected = _CASES.audited_languages.get(name, frozenset())
        declared = language_cls.variant_metadata.round_trip_capabilities
        assert declared == expected, name
