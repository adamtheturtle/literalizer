"""Manifest-owned consumers of genuine native invocation syntax."""

import dataclasses
lazy import enum
lazy from pathlib import Path

from literalizer.languages import all_languages
lazy import literalizer

from .case_manifests import (
    CaseManifest,
    load_case_manifests,
)
from .language_specs import make_golden_artifact
lazy from .golden_artifacts import GoldenArtifact


@dataclasses.dataclass(frozen=True, kw_only=True)
class NativeInvocationCase:
    """A manifest and language version with its native consumer
    fixture.
    """

    manifest: CaseManifest
    lang_cls: literalizer.LanguageCls
    version: enum.Enum

    @property
    def spec(self) -> literalizer.Language:
        """Use the declared language version with constructor defaults."""
        return self.lang_cls(language_version=self.version)

    @property
    def artifact(self) -> GoldenArtifact:
        """Locate this case's fixture from its manifest and target version."""
        return make_golden_artifact(
            parent=self.manifest.case_dir,
            name=f"{self.lang_cls.__name__}_native_invocations",
            lang_cls=self.lang_cls,
            version=self.spec.language_version,
        )

    @property
    def test_id(self) -> str:
        """Identify the input, language, and version in pytest output."""
        return (
            f"{self.manifest.case_dir.name}/"
            f"{self.lang_cls.__name__}/{self.version.name}"
        )


def native_invocation_cases(*, cases_dir: Path) -> list[NativeInvocationCase]:
    """Discover every manifest/version that declares native support."""
    return [
        NativeInvocationCase(
            manifest=manifest,
            lang_cls=language,
            version=version,
        )
        for manifest in load_case_manifests(cases_dir=cases_dir)
        if manifest.native_invocation is not None
        for language in all_languages()
        if language.supports_native_invocations
        and manifest.selection.admits_language(lang_cls=language)
        for version in language.VersionFormats
    ]
