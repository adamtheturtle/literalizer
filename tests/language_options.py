"""The formatter options a language-selecting test may name.

Both the golden suite's variant axes and the error suite's rejection
manifests select languages and build specs by naming an option -- a
constructor parameter whose values are enum members -- rather than
importing the language class and spelling the member itself.  The
registry below is the one place a name becomes an accessor, so an
unknown option fails when the registry loads rather than when a case
runs.

Every option reads the value the constructor took, not the derived
formatter the language built from it: a JSON value type overrides
``format_bytes``, and Haskell, OCaml and SML build a closure from their
date and datetime members rather than returning the member, so a
derived accessor never compares equal to the default.
"""

import dataclasses
import enum
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from beartype import beartype

import literalizer
from tests.integration.language_metadata import language_metadata

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping


@runtime_checkable
class _HasArrayInferencePolicy(Protocol):
    """A spec exposing a configurable array-inference policy."""

    array_inference_policy: enum.Enum
    array_inference_policies: type[enum.Enum]


@runtime_checkable
class _HasListRenderingPolicy(Protocol):
    """A spec exposing a configurable list-rendering policy."""

    list_rendering_policy: enum.Enum
    list_rendering_policies: type[enum.Enum]


@runtime_checkable
class _HasBoolFormat(Protocol):
    """A spec exposing a configurable boolean literal spelling."""

    bool_format: enum.Enum


@runtime_checkable
class _HasEmptyDictKey(Protocol):
    """A spec exposing a configurable empty-dict key policy."""

    empty_dict_key: enum.Enum
    empty_dict_keys: type[enum.Enum]


@runtime_checkable
class _HasAnnotationEvaluation(Protocol):
    """A spec exposing configurable annotation evaluation."""

    annotation_evaluation: enum.Enum
    annotation_evaluations: type[enum.Enum]


@runtime_checkable
class _HasUnionFormat(Protocol):
    """A spec exposing configurable union annotation syntax."""

    union_format: enum.Enum
    union_formats: type[enum.Enum]


@runtime_checkable
class HasJsonType(Protocol):
    """A spec exposing a JSON value-type representation.

    Languages without one omit the ``json_type`` constructor field
    entirely, so a ``spec_field_present`` gate selects the languages
    this reads from.
    """

    json_type: enum.Enum | None


@runtime_checkable
class _HasJsonRendering(Protocol):
    """A spec exposing a rendering choice for its JSON value type.

    Only languages whose JSON library has both a structural literal
    form and a parser expose the ``json_rendering`` constructor field,
    so a ``spec_field_present`` gate selects the languages this reads
    from.
    """

    json_rendering: enum.Enum | None
    json_renderings: type[enum.Enum]


@runtime_checkable
class _HasRecordMapValueTyping(Protocol):
    """A spec exposing a widened record-map value-type choice.

    Only languages whose ``RECORD`` strategy spells that map's value
    type explicitly expose the ``record_map_value_typing`` constructor
    field, so a ``spec_field_present`` gate selects the languages this
    reads from.
    """

    record_map_value_typing: enum.Enum
    record_map_value_typings: type[enum.Enum]


@runtime_checkable
class _HasBytesFormat(Protocol):
    """A spec exposing the configured bytes format."""

    bytes_format: enum.Enum


@beartype
def _array_inference_policy(spec: literalizer.Language, /) -> object:
    """Return the configured array-inference policy."""
    if not isinstance(spec, _HasArrayInferencePolicy):
        raise NotImplementedError
    return spec.array_inference_policy


@beartype
def _array_inference_policies(
    spec: literalizer.Language, /
) -> type[enum.Enum]:
    """Return the array-inference policies a language offers."""
    if not isinstance(spec, _HasArrayInferencePolicy):
        raise NotImplementedError
    return spec.array_inference_policies


@beartype
def _list_rendering_policy(spec: literalizer.Language, /) -> object:
    """Return the configured list-rendering policy."""
    if not isinstance(spec, _HasListRenderingPolicy):
        raise NotImplementedError
    return spec.list_rendering_policy


@beartype
def _list_rendering_policies(spec: literalizer.Language, /) -> type[enum.Enum]:
    """Return the list-rendering policies a language offers."""
    if not isinstance(spec, _HasListRenderingPolicy):
        raise NotImplementedError
    return spec.list_rendering_policies


@beartype
def _bool_format(spec: literalizer.Language, /) -> object:
    """Return the configured boolean literal spelling."""
    if not isinstance(spec, _HasBoolFormat):
        raise NotImplementedError
    return spec.bool_format


@beartype
def _empty_dict_key(spec: literalizer.Language, /) -> object:
    """Return the configured empty-dict key policy."""
    if not isinstance(spec, _HasEmptyDictKey):
        raise NotImplementedError
    return spec.empty_dict_key


@beartype
def _empty_dict_keys(spec: literalizer.Language, /) -> type[enum.Enum]:
    """Return the empty-dict key policies a language offers."""
    if not isinstance(spec, _HasEmptyDictKey):
        raise NotImplementedError
    return spec.empty_dict_keys


@beartype
def _annotation_evaluation(spec: literalizer.Language, /) -> object:
    """Return the configured annotation-evaluation mode."""
    if not isinstance(spec, _HasAnnotationEvaluation):
        raise NotImplementedError
    return spec.annotation_evaluation


@beartype
def _annotation_evaluations(spec: literalizer.Language, /) -> type[enum.Enum]:
    """Return the annotation-evaluation modes a language offers."""
    if not isinstance(spec, _HasAnnotationEvaluation):
        raise NotImplementedError
    return spec.annotation_evaluations


@beartype
def _union_format(spec: literalizer.Language, /) -> object:
    """Return the configured union annotation syntax."""
    if not isinstance(spec, _HasUnionFormat):
        raise NotImplementedError
    return spec.union_format


@beartype
def _union_formats(spec: literalizer.Language, /) -> type[enum.Enum]:
    """Return the union annotation forms a language offers."""
    if not isinstance(spec, _HasUnionFormat):
        raise NotImplementedError
    return spec.union_formats


@beartype
def _json_type(spec: literalizer.Language, /) -> object:
    """Return the configured JSON value type, if any."""
    if not isinstance(spec, HasJsonType):
        raise NotImplementedError
    return spec.json_type


@beartype
def _json_rendering(spec: literalizer.Language, /) -> object:
    """Return the configured JSON rendering, if any."""
    if not isinstance(spec, _HasJsonRendering):
        raise NotImplementedError
    return spec.json_rendering


@beartype
def _json_renderings(spec: literalizer.Language, /) -> type[enum.Enum]:
    """Return the JSON renderings a language offers."""
    if not isinstance(spec, _HasJsonRendering):
        raise NotImplementedError
    return spec.json_renderings


@beartype
def _record_map_value_typing(spec: literalizer.Language, /) -> object:
    """Return the configured widened record-map value typing."""
    if not isinstance(spec, _HasRecordMapValueTyping):
        raise NotImplementedError
    return spec.record_map_value_typing


@beartype
def _record_map_value_typings(
    spec: literalizer.Language, /
) -> type[enum.Enum]:
    """Return the widened record-map value types a language offers."""
    if not isinstance(spec, _HasRecordMapValueTyping):
        raise NotImplementedError
    return spec.record_map_value_typings


@beartype
def _bytes_format(spec: literalizer.Language, /) -> object:
    """Return the configured bytes format, despite JSON overrides."""
    if not isinstance(spec, _HasBytesFormat):
        raise NotImplementedError
    return spec.bytes_format


_LINE_SEPARATOR = "\u2028"
_PARAGRAPH_SEPARATOR = "\u2029"


@beartype
def _escapes_unicode_line_separators(
    lang_cls: literalizer.LanguageCls, /
) -> bool:
    """Return whether string literals escape U+2028 and U+2029.

    A language that emits either separator raw renders the bytes the
    input held, so a case covering the escape has nothing to observe
    there.  The answer comes from the default string formatter rather
    than a declared flag, so a language that gains or loses the escape
    joins or leaves that case on its own.
    """
    formatted = lang_cls().format_string(
        f"a{_LINE_SEPARATOR}b{_PARAGRAPH_SEPARATOR}c"
    )
    return (
        _LINE_SEPARATOR not in formatted
        and _PARAGRAPH_SEPARATOR not in formatted
    )


@dataclasses.dataclass(frozen=True, kw_only=True)
class Option:
    """One configurable formatter option a plan can select values from.

    ``kwarg`` is the language-class constructor parameter name; each
    accessor reads the configured value or the member enum from a built
    spec.
    """

    kwarg: str
    get_default: Callable[[literalizer.Language], object]
    get_members: Callable[[literalizer.Language], type[enum.Enum]]


OPTIONS: Mapping[str, Option] = {
    "list_rendering_policy": Option(
        kwarg="list_rendering_policy",
        get_default=_list_rendering_policy,
        get_members=_list_rendering_policies,
    ),
    "annotation_evaluation": Option(
        kwarg="annotation_evaluation",
        get_default=_annotation_evaluation,
        get_members=_annotation_evaluations,
    ),
    "array_inference_policy": Option(
        kwarg="array_inference_policy",
        get_default=_array_inference_policy,
        get_members=_array_inference_policies,
    ),
    "bool_format": Option(
        kwarg="bool_format",
        get_default=_bool_format,
        get_members=lambda spec, /: spec.bool_formats,
    ),
    # Each option reads the value the constructor took, not the derived
    # formatter the language built from it: a JSON value type overrides
    # ``format_bytes``, and Haskell, OCaml and SML build a closure from
    # their date and datetime members rather than returning the member,
    # so a derived accessor never compares equal to the default and
    # expands the language default under a non-default name.
    "bytes_format": Option(
        kwarg="bytes_format",
        get_default=_bytes_format,
        get_members=lambda spec, /: spec.bytes_formats,
    ),
    "comment_format": Option(
        kwarg="comment_format",
        get_default=lambda spec, /: spec.comment_format,
        get_members=lambda spec, /: spec.comment_formats,
    ),
    "date_format": Option(
        kwarg="date_format",
        get_default=lambda spec, /: spec.date_format,
        get_members=lambda spec, /: spec.date_formats,
    ),
    "datetime_format": Option(
        kwarg="datetime_format",
        get_default=lambda spec, /: spec.datetime_format,
        get_members=lambda spec, /: spec.datetime_formats,
    ),
    "declaration_style": Option(
        kwarg="declaration_style",
        get_default=lambda spec, /: spec.declaration_style,
        get_members=lambda spec, /: spec.declaration_styles,
    ),
    "dict_entry_style": Option(
        kwarg="dict_entry_style",
        get_default=lambda spec, /: spec.dict_entry_style,
        get_members=lambda spec, /: spec.dict_entry_styles,
    ),
    "dict_format": Option(
        kwarg="dict_format",
        get_default=lambda spec, /: spec.dict_format,
        get_members=lambda spec, /: spec.dict_formats,
    ),
    "empty_dict_key": Option(
        kwarg="empty_dict_key",
        get_default=_empty_dict_key,
        get_members=_empty_dict_keys,
    ),
    "float_format": Option(
        kwarg="float_format",
        get_default=lambda spec, /: spec.float_format,
        get_members=lambda spec, /: spec.float_formats,
    ),
    "heterogeneous_strategy": Option(
        kwarg="heterogeneous_strategy",
        get_default=lambda spec, /: spec.heterogeneous_strategy,
        get_members=lambda spec, /: spec.heterogeneous_strategies,
    ),
    "integer_format": Option(
        kwarg="integer_format",
        get_default=lambda spec, /: spec.integer_format,
        get_members=lambda spec, /: spec.integer_formats,
    ),
    "integer_width_strategy": Option(
        kwarg="integer_width_strategy",
        get_default=lambda spec, /: spec.integer_width_strategy,
        get_members=lambda spec, /: spec.integer_width_strategies,
    ),
    "json_rendering": Option(
        kwarg="json_rendering",
        get_default=_json_rendering,
        get_members=_json_renderings,
    ),
    "json_type": Option(
        kwarg="json_type",
        get_default=_json_type,
        get_members=lambda spec, /: spec.json_types,
    ),
    "language_version": Option(
        kwarg="language_version",
        get_default=lambda spec, /: spec.language_version,
        get_members=lambda spec, /: spec.version_formats,
    ),
    "numeric_literal_suffix": Option(
        kwarg="numeric_literal_suffix",
        get_default=lambda spec, /: spec.numeric_literal_suffix,
        get_members=lambda spec, /: spec.numeric_literal_suffixes,
    ),
    "numeric_separator": Option(
        kwarg="numeric_separator",
        get_default=lambda spec, /: spec.numeric_separator,
        get_members=lambda spec, /: spec.numeric_separators,
    ),
    "numeric_style": Option(
        kwarg="numeric_style",
        get_default=lambda spec, /: spec.numeric_style,
        get_members=lambda spec, /: spec.numeric_styles,
    ),
    "record_map_value_typing": Option(
        kwarg="record_map_value_typing",
        get_default=_record_map_value_typing,
        get_members=_record_map_value_typings,
    ),
    "sequence_format": Option(
        kwarg="sequence_format",
        get_default=lambda spec, /: spec.sequence_format,
        get_members=lambda spec, /: spec.sequence_formats,
    ),
    "set_format": Option(
        kwarg="set_format",
        get_default=lambda spec, /: spec.set_format,
        get_members=lambda spec, /: spec.set_formats,
    ),
    "statement_terminator_style": Option(
        kwarg="statement_terminator_style",
        get_default=lambda spec, /: spec.statement_terminator_style,
        get_members=lambda spec, /: spec.statement_terminator_styles,
    ),
    "string_format": Option(
        kwarg="string_format",
        get_default=lambda spec, /: spec.string_format,
        get_members=lambda spec, /: spec.string_formats,
    ),
    "trailing_comma": Option(
        kwarg="trailing_comma",
        get_default=lambda spec, /: spec.trailing_comma,
        get_members=lambda spec, /: spec.trailing_commas,
    ),
    "union_format": Option(
        kwarg="union_format",
        get_default=_union_format,
        get_members=_union_formats,
    ),
    "variable_type_hints": Option(
        kwarg="variable_type_hints",
        get_default=lambda spec, /: spec.variable_type_hints,
        get_members=lambda spec, /: spec.variable_type_hints_formats,
    ),
}


@beartype
def _default_allows_empty_dict_keys(
    lang_cls: literalizer.LanguageCls, /
) -> bool:
    """Read the declared default policy for empty string mapping keys."""
    syntax = lang_cls().dict_format_config.key_syntax
    if syntax is not None and not syntax.accepts(name=""):
        return False
    if lang_cls.supports_empty_dict_key:
        member = OPTIONS["empty_dict_key"].get_default(lang_cls())
        if not isinstance(member, enum.Enum):
            raise NotImplementedError
        return member.name == "ALLOW"
    return "ALLOW" in lang_cls.EmptyDictKey.__members__


@beartype
def _default_allows_empty_ordered_map_keys(
    lang_cls: literalizer.LanguageCls, /
) -> bool:
    """Read the default ordered-map key grammar and empty-key policy."""
    syntax = lang_cls().ordered_map_format_config.key_syntax
    return (syntax is None or syntax.accepts(name="")) and (
        _default_allows_empty_dict_keys(lang_cls)
    )


CAPABILITY_FLAGS: Mapping[str, Callable[[literalizer.LanguageCls], bool]] = {
    "supports_local_binding_documents": lambda cls, /: (
        cls.supports_local_binding_documents
    ),
    "supports_stateful_free_call_consumers": lambda cls, /: (
        cls.supports_stateful_free_call_consumers
    ),
    "supports_stateful_receiver_result_checks": lambda cls, /: (
        cls.supports_stateful_receiver_result_checks
    ),
    "supports_variadic_calls": lambda cls, /: cls.supports_variadic_calls,
    "supports_native_invocations": lambda cls, /: (
        cls.supports_native_invocations
    ),
    "supports_default_ordered_map_value_type": lambda cls, /: (
        cls.supports_default_ordered_map_value_type
    ),
    "supports_default_sequence_element_type": lambda lang_cls, /: (
        lang_cls.supports_default_sequence_element_type
    ),
    "supports_special_floats": lambda lang_cls, /: (
        lang_cls.supports_special_floats
    ),
    "supports_json_object_documents": lambda cls, /: (
        cls.supports_json_object_documents
    ),
    "supports_bare_mapping_documents": lambda cls, /: (
        cls.supports_bare_mapping_documents
    ),
    "default_allows_empty_dict_keys": _default_allows_empty_dict_keys,
    "supports_key_value_assignment_documents": lambda cls, /: (
        cls.supports_key_value_assignment_documents
    ),
    "default_allows_empty_ordered_map_keys": (
        _default_allows_empty_ordered_map_keys
    ),
    "default_rejects_empty_dict_keys": (
        lambda lang_cls, /: not _default_allows_empty_dict_keys(lang_cls)
    ),
    "supports_typed_dict_open": (
        lambda lang_cls, /: lang_cls.supports_typed_dict_open
    ),
    "supports_nullable_object_fallbacks": lambda cls, /: (
        cls.supports_nullable_object_fallbacks
    ),
    "declares_call_styles": lambda lang_cls, /: len(lang_cls.CallStyles) > 0,
    "supports_json_call_result_binding": (
        lambda lang_cls, /: lang_cls.supports_json_call_result_binding
    ),
    "declares_type_name_call_target": (
        lambda lang_cls, /: lang_cls.declares_type_name_call_target
    ),
    "rejects_heterogeneous_dict_values": (
        lambda lang_cls, /: not lang_cls.dict_supports_heterogeneous_values
    ),
    "rejects_non_string_dict_keys": (
        lambda lang_cls, /: not lang_cls.supports_non_string_dict_keys
    ),
    "supports_special_float_dict_keys": (
        lambda lang_cls, /: (
            lang_cls.supports_non_string_dict_keys
            and lang_cls.supports_special_floats
            and language_metadata(
                language_id=lang_cls.language_id
            ).variants.supports_special_float_dict_keys
        )
    ),
    "supports_module_name": lambda lang_cls, /: lang_cls.supports_module_name,
    "wrap_in_file_tolerates_pre_indent": (
        lambda lang_cls, /: lang_cls.wrap_in_file_tolerates_pre_indent
    ),
    "supports_zero_parameter_calls": lambda cls, /: (
        cls.supports_zero_parameter_calls
    ),
    "supports_variable_names": (
        lambda lang_cls, /: lang_cls.supports_variable_names
    ),
    "supports_widened_integer_formatter": (
        lambda lang_cls, /: lang_cls().format_integer_widened is not None
    ),
    "supports_multiline_string_literals": (
        lambda lang_cls, /: lang_cls.supports_multiline_string_literals
    ),
    "uses_data_keyword_for_algebraic_constructors": lambda cls, /: (
        cls.uses_data_keyword_for_algebraic_constructors
    ),
    "supports_record_shape_names": (
        lambda lang_cls, /: lang_cls.supports_record_shape_names
    ),
    "supports_record_struct_name_prefix": (
        lambda lang_cls, /: lang_cls.supports_record_struct_name_prefix
    ),
    "supports_ref_elements_in_tuple_strategy": (
        lambda lang_cls, /: (
            lang_cls.variant_metadata.supports_ref_elements_in_tuple_strategy
        )
    ),
    "supports_standalone_comments_in_wrapped_calls": (
        lambda lang_cls, /: (
            lang_cls.supports_standalone_comments_in_wrapped_calls
        )
    ),
    "string_literals_escape_null_byte": (
        lambda lang_cls, /: (
            lang_cls.variant_metadata.string_literals_escape_null_byte
        )
    ),
    "string_literals_escape_unicode_line_separators": (
        _escapes_unicode_line_separators
    ),
    # Only the languages that name dotted-call helpers after path
    # segments declare this flag, and the production check reads it
    # through a protocol that tolerates its absence, so a missing
    # value means False here too.
    "dotted_call_stub_requires_unique_parts": (
        lambda lang_cls, /: (
            vars(lang_cls).get("dotted_call_stub_requires_unique_parts")
            is True
        )
    ),
    "dotted_call_stub_indexes_colliding_helpers": lambda cls, /: (
        cls.dotted_call_stub_indexes_colliding_helpers
    ),
    "supports_dotted_calls": lambda lang_cls, /: (
        lang_cls.supports_dotted_calls
    ),
}
