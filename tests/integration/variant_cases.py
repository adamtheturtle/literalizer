"""Build format-variant golden-file cases.

Each :class:`Variant` pairs a language class with a specific
non-default formatter spec; each :class:`VariantCase` pairs a variant
with one of the input case directories under ``tests/integration/cases``.

Axis builders in :mod:`variant_axes` expand language options. This module
pairs their variants with manifest inputs and builds contextual cases.
"""

import dataclasses
import functools
from pathlib import Path
from typing import Protocol, runtime_checkable
lazy import enum

from beartype import beartype

import literalizer

from .axis_builders import AxisError, sequence_format_override
from .case_discovery import cases_with_special_floats
from .case_manifests import (
    CaseManifest,
    CaseManifestError,
    ManifestVariant,
    VariantCapabilityName,
    load_case_manifests,
    variable_form_for_context,
)
from .custom_languages import variants_for_custom_language_axis
from .language_metadata import language_metadata
from .language_specs import (
    find_redefinition_styles,
    make_spec,
    sorted_languages,
)
from .manifest_values import ConsumerCall
from .scenario_participation import Requirement, scenario_exclusion
from .variant_axes import AXES
from .variant_axis_names import SPECIAL_VARIANT_AXES
from .variant_metadata_builders import build_modifier_variant_cases
from .variant_types import (
    Variant,
    VariantCase,
    compact_variant,
)
lazy from .golden_outcomes import Exclusion

__all__ = ("Variant",)

_CASES_DIR = Path(__file__).parent / "cases"

_SPECIAL_FLOAT_CAPABILITIES: frozenset[VariantCapabilityName] = frozenset(
    {"special_floats"},
)
"""The requirement carried by an input containing a non-finite float."""


@runtime_checkable
class HasJsonType(Protocol):
    """Structural type for languages whose spec exposes a ``json_type``
    value field, alongside the ``json_types`` enum that configures it.

    Languages without a JSON value-type representation omit the
    ``json_type`` constructor field entirely (their ``json_types`` enum
    is empty), so the ``isinstance`` check skips them without reflection.
    """

    json_type: enum.Enum | None
    json_types: type[enum.Enum]


@beartype
def build_json_type_variable_form_cases(
    *, case_dir_name: str
) -> list[VariantCase]:
    """Build JSON-type cases selected by redefinition capability.

    Redefinition-supporting declaration styles exercise a declaration and
    assignment together.  Languages without such a style instead exercise
    their existing-variable form once. A final modifier also exercises a
    local immutable JSON declaration without reassignment.
    """
    cases: list[VariantCase] = []
    for json_variant in variants_for_axis(axis_key="json_type"):
        spec = json_variant.spec
        if not isinstance(spec, HasJsonType):
            raise NotImplementedError
        for modifier in spec.modifiers:
            if modifier.name == "FINAL":
                name = f"{json_variant.name}_final"
                cases.append(
                    VariantCase(
                        consumer=None,
                        apply_fixture_module_name=True,
                        golden_name=name,
                        variant=dataclasses.replace(json_variant, name=name),
                        case_dir_name=case_dir_name,
                        variable_form=literalizer.NewVariable(
                            name="my_data",
                            modifiers=frozenset({modifier}),
                        ),
                        pre_indent_level=0,
                    )
                )
        redef_styles = find_redefinition_styles(spec=spec)
        if len(redef_styles) == 0:
            name = f"{json_variant.name}_existing"
            cases.append(
                VariantCase(
                    consumer=None,
                    apply_fixture_module_name=True,
                    golden_name=name,
                    variant=compact_variant(
                        name=name,
                        spec=spec,
                        lang_cls=json_variant.lang_cls,
                    ),
                    case_dir_name=case_dir_name,
                    pre_indent_level=0,
                    variable_form=literalizer.ExistingVariable(name="my_data"),
                )
            )
            continue
        for declaration_style in redef_styles:
            lang_cls = json_variant.lang_cls
            kwargs: dict[str, object] = {
                "language_version": spec.language_version,
                "json_type": spec.json_type,
                "declaration_style": declaration_style,
                # A declaration style that substitutes a sequence format
                # in, as Rust ``CONST`` does, needs the same
                # substitution here; no JSON-capable redefinition style
                # declares one today.
                **sequence_format_override(
                    metadata=language_metadata(
                        language_id=lang_cls.language_id
                    ),
                    default_spec=make_spec(lang_cls=lang_cls),
                    declaration_style=declaration_style,
                ),
            }
            # No current JSON-capable language has a sibling redefinition
            # style; that path activates from metadata when such a
            # language is added.
            name = f"{json_variant.name}_combined"
            variant = compact_variant(
                name=name,
                spec=make_spec(lang_cls=json_variant.lang_cls, **kwargs),
                lang_cls=json_variant.lang_cls,
            )
            cases.append(
                VariantCase(
                    consumer=None,
                    apply_fixture_module_name=True,
                    golden_name=name,
                    variant=variant,
                    case_dir_name=case_dir_name,
                    variable_form=literalizer.BothVariableForms(
                        name="my_data",
                        modifiers=frozenset(),
                    ),
                    pre_indent_level=0,
                )
            )
    return cases


@beartype
def build_multiline_string_context_cases(
    *,
    combined_case_dir_name: str,
    combined_suffix: str,
    combined_variable_form: literalizer.VariableForm,
    pre_indent_case_dir_name: str,
    pre_indent_level: int,
) -> list[VariantCase]:
    """Build assignment and nonzero-indentation multiline contexts.

    The ordinary multiline axis already renders every input with a
    :class:`~literalizer.NewVariable`.  Add a combined declaration and
    assignment for each language whose declaration metadata says that
    redefinition is supported.  Languages with class-field modifier
    combinations also exercise the public ``pre_indent_level`` path in the
    same valid class-scope context used by the dedicated pre-indent suite.
    """
    cases: list[VariantCase] = []
    for base_variant in variants_for_axis(axis_key="multiline_string"):
        spec = base_variant.spec
        redefinition_styles = find_redefinition_styles(spec=spec)
        if len(redefinition_styles) > 0:
            if spec.declaration_style in redefinition_styles:
                declaration_style = spec.declaration_style
            else:
                declaration_style = redefinition_styles[0]
            name = f"{base_variant.name}{combined_suffix}"
            cases.append(
                VariantCase(
                    consumer=None,
                    apply_fixture_module_name=True,
                    golden_name=name,
                    variant=dataclasses.replace(
                        base_variant,
                        name=name,
                        spec=make_spec(
                            lang_cls=base_variant.lang_cls,
                            language_version=spec.language_version,
                            string_format=spec.string_format,
                            declaration_style=declaration_style,
                        ),
                    ),
                    case_dir_name=combined_case_dir_name,
                    variable_form=combined_variable_form,
                    pre_indent_level=0,
                )
            )

        for combination in base_variant.lang_cls.modifier_combinations:
            name = (
                f"{base_variant.name}_pre_indent_{pre_indent_level}_"
                f"{combination.name}"
            )
            cases.append(
                VariantCase(
                    consumer=None,
                    apply_fixture_module_name=True,
                    golden_name=name,
                    variant=dataclasses.replace(base_variant, name=name),
                    case_dir_name=pre_indent_case_dir_name,
                    variable_form=literalizer.NewVariable(
                        name="my_data",
                        modifiers=combination.modifiers,
                    ),
                    pre_indent_level=pre_indent_level,
                )
            )
    return cases


@functools.cache
@beartype
def variants_for_axis(*, axis_key: str) -> list[Variant]:
    """Resolve the same axis for literal, call and reference cases."""
    build = AXES.get(axis_key)
    if build is not None:
        return list(build())
    custom = variants_for_custom_language_axis(axis_key=axis_key)
    if len(custom) > 0:
        return custom
    msg = f"no expansion registered for variant axis {axis_key!r}"
    raise AxisError(msg)


@beartype
def case_for_manifest_variant(
    *,
    manifest: CaseManifest,
    manifest_variant: ManifestVariant,
    variant: Variant,
) -> VariantCase:
    """Combine typed language expansion with case-local render context."""
    context = manifest_variant.context
    base_consumers = (
        manifest.base_context.consumer_templates
        if manifest_variant.use_base_consumer_templates
        else {}
    )
    variable_names = language_metadata(
        language_id=variant.lang_cls.language_id
    ).variants.declaration_style_variable_names
    substitutions = context.resolved_record_null_substitutions()
    consumer_source = manifest_variant.consumer_calls.get(variant.lang_cls)
    variant = dataclasses.replace(
        variant,
        collection_layout=(
            variant.collection_layout
            if context.collection_layout is None
            else literalizer.CollectionLayout(value=context.collection_layout)
        ),
        record_null_substitutions=(
            variant.record_null_substitutions
            if substitutions is None
            else substitutions
        ),
        initialize_variable=manifest_variant.initialize_variable,
        wrap_in_file=manifest_variant.wrap_in_file,
        extra_preamble=(
            variant.extra_preamble
            if manifest_variant.include_extra_preamble
            else ()
        ),
    )
    return VariantCase(
        apply_fixture_module_name=manifest_variant.apply_fixture_module_name,
        golden_name=f"{variant.name}{manifest_variant.suffix}",
        variant=variant,
        case_dir_name=manifest.case_dir.name,
        variable_form=variable_form_for_context(
            context=context.model_copy(
                update={
                    "variable_name": variable_names.get(
                        variant.spec.declaration_style.name,
                        context.variable_name,
                    )
                }
            )
        ),
        pre_indent_level=context.pre_indent_level,
        consumer=(
            ConsumerCall(source_path=manifest.case_dir / consumer_source)
            if consumer_source is not None
            else manifest_variant.consumer_templates.get(
                variant.lang_cls,
                context.consumer_templates.get(
                    variant.lang_cls, base_consumers.get(variant.lang_cls)
                ),
            )
        ),
    )


def one_special_input(
    *, entries: list[tuple[str, ManifestVariant]], axis: str
) -> tuple[str, ManifestVariant]:
    """Return the sole manifest entry registered for a special axis."""
    matches = [entry for entry in entries if entry[1].axis == axis]
    if len(matches) != 1:
        msg = f"variant axis {axis!r} requires exactly one manifest input"
        raise CaseManifestError(msg)
    return matches[0]


def variant_exclusion(
    *,
    case: VariantCase,
    capabilities: frozenset[VariantCapabilityName],
) -> Exclusion | None:
    """Check requirements after applying the variant's render context."""
    return scenario_exclusion(
        case_id=f"{case.case_dir_name}/{case.golden_name}",
        spec=case.variant.spec,
        requirements=(
            (Requirement.COLLECTION_COMMENTS,)
            if "collection_comments" in capabilities
            else ()
        ),
        fixture_reason=None,
    )


def _backend_supports_variant(
    *,
    lang_cls: literalizer.LanguageCls,
    capabilities: frozenset[VariantCapabilityName],
) -> bool:
    """Narrow the candidate backends by static capabilities."""
    return (
        "empty_sibling_sequence_type_hints" not in capabilities
        or lang_cls.supports_empty_sibling_sequence_type_hints
    ) and (
        "special_floats" not in capabilities
        or lang_cls.supports_special_floats
    )


@beartype
def required_capabilities(
    *,
    case_dir_name: str,
    manifest_variant: ManifestVariant,
    special_float_cases: frozenset[str],
) -> frozenset[VariantCapabilityName]:
    """Return the capabilities one manifest variant entry needs.

    A case declares what its input requires, bar special floats, which
    are read out of the input itself so the requirement cannot go stale
    as the fixture changes.
    """
    declared = frozenset(manifest_variant.requires)
    if case_dir_name in special_float_cases:
        return declared | _SPECIAL_FLOAT_CAPABILITIES
    return declared


@beartype
def validate_unique_variant_targets(*, cases: list[VariantCase]) -> None:
    """Fail when two inventory entries resolve to one golden path."""
    targets: dict[tuple[str, str, str, object], VariantCase] = {}
    for case in cases:
        target = (
            case.case_dir_name,
            case.golden_name,
            case.variant.spec.extension,
            case.variant.spec.language_version,
        )
        previous = targets.get(target)
        if previous is not None:
            msg = (
                "duplicate golden target from manifest inventory: "
                f"{case.case_dir_name}/{case.golden_name}"
                f"@{case.variant.spec.language_version.name}"
                f".{case.variant.spec.extension}"
            )
            raise CaseManifestError(msg)
        targets[target] = case


@functools.cache
@beartype
def build_variant_cases(
    *,
    cases_dir: Path = _CASES_DIR,  # noqa: NOD001 - ordinary corpus
) -> list[VariantCase]:
    """Collect all format-variant golden-file test cases.

    The full set is the cross product of typed language variants with the
    case-local manifest entries, plus the manifest-selected contextual
    expansions for variable forms, modifiers, and pre-indent coverage.
    """
    special_float_cases = cases_with_special_floats(cases_dir=cases_dir)
    manifests = load_case_manifests(cases_dir=cases_dir)
    manifest_by_case = {
        manifest.case_dir.name: manifest for manifest in manifests
    }
    entries = [
        (manifest.case_dir.name, manifest_variant)
        for manifest in manifests
        for manifest_variant in manifest.variants
    ]
    cases: list[VariantCase] = []
    for case_dir_name, manifest_variant in entries:
        manifest = manifest_by_case[case_dir_name]
        if manifest_variant.axis in SPECIAL_VARIANT_AXES:
            continue
        variants = variants_for_axis(axis_key=manifest_variant.axis)
        required = required_capabilities(
            case_dir_name=case_dir_name,
            manifest_variant=manifest_variant,
            special_float_cases=special_float_cases,
        )
        for variant in variants:
            if not manifest.selection.admits_language(
                lang_cls=variant.lang_cls
            ) or not _backend_supports_variant(
                lang_cls=variant.lang_cls, capabilities=required
            ):
                continue
            case = case_for_manifest_variant(
                manifest=manifest,
                manifest_variant=manifest_variant,
                variant=variant,
            )
            if variant_exclusion(case=case, capabilities=required) is None:
                cases.append(case)

    for case_dir_name, entry in entries:
        cases.extend(
            case_for_manifest_variant(
                manifest=manifest_by_case[case_dir_name],
                manifest_variant=entry,
                variant=variant,
            )
            for variant in variants_for_custom_language_axis(
                axis_key=entry.axis,
            )
        )

    modifier_axes: tuple[
        tuple[str, tuple[Variant, ...], dict[str, str]], ...
    ] = (
        (
            "modifiers",
            tuple(
                compact_variant(
                    name=lang_cls.__name__,
                    spec=make_spec(
                        lang_cls=lang_cls,
                        language_version=version,
                    ),
                    lang_cls=lang_cls,
                )
                for lang_cls in sorted_languages()
                for version in lang_cls.VersionFormats
            ),
            {
                entry.suffix.removeprefix("_"): case_dir_name
                for case_dir_name, entry in entries
                if entry.axis == "modifier_sequence_format"
            },
        ),
        (
            "record_modifiers",
            tuple(variants_for_axis(axis_key="heterogeneous_strategy_record")),
            {},
        ),
        (
            "json_type_modifiers",
            tuple(variants_for_axis(axis_key="json_type")),
            {},
        ),
    )
    for axis, base_variants, sequence_case_dirs in modifier_axes:
        cases.extend(
            case
            for case in build_modifier_variant_cases(
                base_variants=base_variants,
                case_contexts={
                    case_dir_name: entry.context
                    for case_dir_name, entry in entries
                    if entry.axis == axis
                },
                sequence_case_dirs=sequence_case_dirs,
            )
            if manifest_by_case[case.case_dir_name].selection.admits_language(
                lang_cls=case.variant.lang_cls,
            )
        )

    json_case_dir_name, _ = one_special_input(
        entries=entries,
        axis="json_type_variable_form",
    )
    cases.extend(
        build_json_type_variable_form_cases(case_dir_name=json_case_dir_name)
    )

    combined_case_dir_name, combined_entry = one_special_input(
        entries=entries,
        axis="multiline_string_combined",
    )
    pre_indent_case_dir_name, pre_indent_entry = one_special_input(
        entries=entries,
        axis="multiline_string_pre_indent",
    )
    cases.extend(
        build_multiline_string_context_cases(
            combined_case_dir_name=combined_case_dir_name,
            combined_suffix=combined_entry.suffix,
            combined_variable_form=variable_form_for_context(
                context=combined_entry.context
            ),
            pre_indent_case_dir_name=pre_indent_case_dir_name,
            pre_indent_level=pre_indent_entry.context.pre_indent_level,
        )
    )

    validate_unique_variant_targets(cases=cases)
    return cases


@functools.cache
@beartype
def group_variant_cases_by_language(
    *,
    cases_dir: Path = _CASES_DIR,  # noqa: NOD001 - ordinary corpus
) -> dict[
    literalizer.LanguageCls,
    list[VariantCase],
]:
    """Return variant cases grouped by language class.

    The test takes the language as its only pytest axis and iterates
    that language's cases inside the test body with ``subtests``.
    Folding ~2000 cases into ~30 cuts collection and per-test overhead
    on slower workflow runners (notably Windows).
    """
    groups: dict[literalizer.LanguageCls, list[VariantCase]] = {}
    for case in build_variant_cases(cases_dir=cases_dir):
        groups.setdefault(case.variant.lang_cls, []).append(case)
    return groups
