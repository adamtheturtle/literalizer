"""TypeScript language specification."""

import dataclasses
import datetime as dt
import enum
import functools
import re
from collections.abc import Callable, Sequence
from functools import cached_property
from types import MappingProxyType
from typing import TYPE_CHECKING, ClassVar, assert_never, override

from beartype import beartype

from literalizer._formatters.collection_openers import (
    fixed_open,
)
from literalizer._formatters.format_dates import (
    format_date_iso,
    format_date_javascript,
    format_datetime_epoch,
    format_datetime_iso,
    format_datetime_javascript,
    format_time_iso,
)
from literalizer._formatters.format_entries import (
    assignment_formatter_from_declaration,
    dict_entry_with_separator,
    dict_entry_with_template,
    format_bytes_base64,
    format_bytes_hex,
    passthrough_sequence_entry,
    passthrough_set_entry,
    variable_declaration_formatter,
)
from literalizer._formatters.format_floats import (
    format_float_fixed,
    format_float_repr,
    format_float_scientific,
)
from literalizer._formatters.format_integers import (
    format_integer_binary,
    format_integer_hex,
    format_integer_octal,
    format_integer_underscore,
    make_overflow_fallback_formatter,
    raise_for_unrepresentable_int,
)
from literalizer._formatters.format_strings import (
    bidi_escape_replacements,
    escape_trailing_whitespace,
    make_backslash_string_formatter,
)
from literalizer._formatters.tuple_strategy import collect_tuple_list_ids
from literalizer._language import (
    NO_CALL_PARAMETER_LIMIT,
    NO_HETEROGENEOUS_BEHAVIOR,
    NON_KEBAB_REF_CASES,
    BareIntegerWidthStrategies,
    CallParameterShadowing,
    CallStubResult,
    CallStyle,
    CommentConfig,
    DateFormatConfig,
    DateFormatEnum,
    DatetimeFormatConfig,
    DatetimeFormatEnum,
    DeclarationStyleConfig,
    DictFormatConfig,
    FileWrapperContext,
    FloatSpecialsMixin,
    FormatValueMixin,
    HeterogeneousBehavior,
    IdentifierCase,
    JsonType,
    LanguageCls,
    ModifierCombination,
    NewVariableNameSyntax,
    ObjectCallStyle,
    OrderedMapFormatConfig,
    PositionalCallStyle,
    RenderedTupleLiteral,
    RoundTripCapability,
    SequenceFormatConfig,
    SetFormatConfig,
    StubReturn,
    TrailingCommaConfig,
    VariantMetadata,
    body_preamble_from_scalars,
    default_call_data_dependent_preamble,
    default_consumable_ref_value_inhibits_consuming_form,
    default_format_call_arg_ref_identifier,
    default_format_call_arg_ref_identifier_consumable,
    default_format_call_ref_identifier,
    default_format_call_statement,
    default_format_call_stub,
    default_format_call_target,
    default_format_call_variable_assignment,
    default_sequence_binding_declarations,
    default_type_hint_collection_preamble_lines,
    default_validate_call_arg,
    default_wrap_calls_with_declarations,
    identity_call_arg,
    new_constructor_target,
    no_call_binding_body_preamble,
    no_call_binding_file_pragmas,
    no_compute_call_slot_wrap_ids,
    no_compute_wrap_ids,
    no_data_preamble,
    no_empty_container_literal_overrides,
    no_format_integer_beyond_i64,
    no_format_integer_widened,
    no_leading_preamble,
    no_validate_spec_for_data,
    parenthesize_bare_object,
    prepend_body_preamble,
    requires_declared_binding,
)
from literalizer._types import OrderedMap, Scalar, Value

# An object literal reads a ``__proto__`` property key -- quoted or
# not -- as setting the prototype rather than defining an own
# property, so the entry is silently lost.  Only the computed form
# ``["__proto__"]`` defines a property (issue #4523).
_COMPUTED_PROPERTY_NAMES: frozenset[str] = frozenset({"__proto__"})


@beartype
def _format_computed_key(*, raw_key: str, formatted_key: str) -> str:
    """Use computed syntax for every source key."""
    del raw_key
    return f"[{formatted_key}]"


@beartype
@dataclasses.dataclass(frozen=True)
class _TypeScriptObjectDictFormatConfig(DictFormatConfig):
    """Object-literal config that classifies keys from source names."""

    is_object_literal: ClassVar[bool] = True

    @staticmethod
    @override
    def format_key(*, raw_key: str, formatted_key: str) -> str:
        """Use computed syntax where the source key requires it."""
        if raw_key in _COMPUTED_PROPERTY_NAMES:
            return f"[{formatted_key}]"
        return formatted_key


@beartype
@dataclasses.dataclass(frozen=True)
class _TypeScriptComputedDictFormatConfig(_TypeScriptObjectDictFormatConfig):
    """Object-literal config that computes every property name."""

    format_key = staticmethod(_format_computed_key)


@beartype
@dataclasses.dataclass(frozen=True)
class _TypeScriptObjectOrderedMapFormatConfig(OrderedMapFormatConfig):
    """Ordered-object config that classifies keys from source names."""

    is_object_literal: ClassVar[bool] = True

    @staticmethod
    @override
    def format_key(*, raw_key: str, formatted_key: str) -> str:
        """Use computed syntax where the source key requires it."""
        if raw_key in _COMPUTED_PROPERTY_NAMES:
            return f"[{formatted_key}]"
        return formatted_key


@dataclasses.dataclass(frozen=True)
class _TypeScriptComputedOrderedMapFormatConfig(
    _TypeScriptObjectOrderedMapFormatConfig
):
    """Ordered-object config that computes every property name."""

    format_key = staticmethod(_format_computed_key)


_TRAILING_LINE_WHITESPACE = re.compile(pattern=r"[ \t]+(?=\n)")

_BIDI_REPLACEMENTS = bidi_escape_replacements(template="\\u{:04X}")
_format_string_double_base = make_backslash_string_formatter(
    quote_char='"',
    extra_replacements=[
        ("\0", "\\x00"),
        *_BIDI_REPLACEMENTS.items(),
    ],
)
_format_string_single_base = make_backslash_string_formatter(
    quote_char="'",
    extra_replacements=[
        ("\0", "\\x00"),
        *_BIDI_REPLACEMENTS.items(),
    ],
)


@beartype
def _escape_es2015_string_line_separators(*, value: str) -> str:
    """Escape line terminators forbidden in ES2015 string literals."""
    return value.replace("\u2028", r"\u2028").replace("\u2029", r"\u2029")


@beartype
def _format_string_double(value: str, /) -> str:
    """Format an ES2015-compatible double-quoted string."""
    return _escape_es2015_string_line_separators(
        value=_format_string_double_base(value)
    )


@beartype
def _format_string_single(value: str, /) -> str:
    """Format an ES2015-compatible single-quoted string."""
    return _escape_es2015_string_line_separators(
        value=_format_string_single_base(value)
    )


@beartype
def _format_string_multiline(value: str, /) -> str:
    r"""Format *value* as a non-interpolating template literal."""
    if "\r" in value:
        return _format_string_double(value)
    escaped = (
        value.replace("\\", "\\\\")
        .replace("\0", "\\x00")
        .replace("\t", "\\t")
        .replace("`", "\\`")
        .replace("${", r"\${")
    )
    for character, escape in _BIDI_REPLACEMENTS.items():
        escaped = escaped.replace(character, escape)
    escaped = _TRAILING_LINE_WHITESPACE.sub(
        repl=escape_trailing_whitespace,
        string=escaped,
    )
    return f"`{escaped}`"


@beartype
def _ts_call_stub(
    parts: Sequence[str],
    _params: Sequence[str],
    _stub_return: StubReturn,
    _args: Sequence[Value],
    /,
) -> tuple[str, ...]:
    """Return TypeScript stub declarations for a call name.

    Mirrors :func:`_js_call_stub`: dotted roots become a ``Proxy`` that
    returns a callable ``Proxy`` for any attribute access, so nested
    member calls succeed; bare roots become a no-op function. The ``:
    any`` annotation keeps the stub accepted by the type checker
    regardless of how the fixture uses it.
    """
    root = parts[0]
    if root.startswith("new "):
        name = root.removeprefix("new ")
        return (f"class {name} {{ constructor(..._args: any[]) {{}} }}",)
    if len(parts) > 1:
        proxy = "new Proxy(function(){}, {get: g})"
        handler = f"get: function g() {{ return {proxy}; }}"
        return (f"const {root}: any = new Proxy({{}}, {{{handler}}});",)
    return (f"const {root}: any = () => {{}};",)


@beartype
def _ts_element_union(*, types: list[str]) -> str:
    """Remove duplicate types and join into a TypeScript union."""
    unique: list[str] = list(dict.fromkeys(types))
    match unique:
        case [only]:
            return only
        case _:
            return " | ".join(unique)


@beartype
def _ts_scalar_hint(
    *,
    data: Scalar,
    date_hint: str,
    datetime_hint: str,
) -> str:
    """Derive a TypeScript annotation for a scalar value."""
    match data:
        case bool():
            hint = "boolean"
        case int() | float():
            hint = "number"
        case str() | bytes():
            hint = "string"
        case dt.datetime():
            hint = datetime_hint
        case dt.date():
            hint = date_hint
        case dt.time():
            hint = "string"
        case None:
            hint = "null"
        case _ as unreachable:
            assert_never(unreachable)
    return hint


@beartype
def _ts_dict_hint(
    *,
    is_ordered: bool,
    is_empty: bool,
    val_types: list[str],
    dict_hint_template: str,
) -> str:
    """Derive a TypeScript type annotation for a dict value."""
    template = dict_hint_template
    if is_ordered:
        template = "Record<string, {val}>"
    # The MAP opener always uses ``unknown`` as the value type, so
    # the annotation must match.
    if is_empty or "Map<" in template:
        return template.format(val="unknown")
    return template.format(val=_ts_element_union(types=val_types))


@beartype
def _ts_set_hint(
    *,
    data: set[Scalar],
    recurse: Callable[..., str],
) -> str:
    """Derive a TypeScript type annotation for a set value."""
    if len(data) == 0:
        return "Set<unknown>"
    elem_types = sorted(recurse(data=e) for e in data)
    return f"Set<{_ts_element_union(types=elem_types)}>"


@beartype
def _ts_list_hint(
    *,
    data: list[Value],
    recurse: Callable[..., str],
    sequence_is_tuple: bool,
) -> str:
    """Derive a TypeScript type annotation for a list value."""
    if len(data) == 0:
        if sequence_is_tuple:
            return "readonly []"
        return "unknown[]"
    elem_types = [recurse(data=e) for e in data]
    if sequence_is_tuple:
        return f"readonly [{', '.join(elem_types)}]"
    elem_union = _ts_element_union(types=elem_types)
    if " | " in elem_union:
        return f"({elem_union})[]"
    return f"{elem_union}[]"


@beartype
def _ts_type_hint(
    *,
    data: Value,
    date_hint: str,
    datetime_hint: str,
    dict_hint_template: str,
    sequence_is_tuple: bool,
) -> str:
    """Derive a TypeScript type annotation from *data*."""
    recurse = functools.partial(
        _ts_type_hint,
        date_hint=date_hint,
        datetime_hint=datetime_hint,
        dict_hint_template=dict_hint_template,
        sequence_is_tuple=sequence_is_tuple,
    )
    match data:
        case dict():
            hint = _ts_dict_hint(
                is_ordered=isinstance(data, OrderedMap),
                is_empty=len(data) == 0,
                val_types=[recurse(data=v) for v in data.values()],
                dict_hint_template=dict_hint_template,
            )
        case set():
            hint = _ts_set_hint(data=data, recurse=recurse)
        case list():
            hint = _ts_list_hint(
                data=data,
                recurse=recurse,
                sequence_is_tuple=sequence_is_tuple,
            )
        case _:
            hint = _ts_scalar_hint(
                data=data,
                date_hint=date_hint,
                datetime_hint=datetime_hint,
            )
    return hint


@beartype
def _ts_inference_widens_unsafely(
    *,
    data: Value,
    dict_is_object_literal: bool,
    value_hint: Callable[[Value], str],
) -> bool:
    """Return True if TypeScript inference for *data* would settle on a
    type that downstream consumption cannot rely on.

    Empty collection literals widen: the inferred element type cannot
    be pinned down (``unknown[]`` for ``[]``), so :func:`_ts_type_hint`
    falls back to ``unknown``.

    A non-empty homogeneous map rendered as an object literal narrows
    the other way: ``tsc`` infers a closed object type with one property
    per key and no index signature, so indexing it with a ``string``
    variable is a ``TS7053`` error under ``--strict``.  Annotating it
    ``Record<string, V>`` restores the map contract every other typed
    language writes into the literal.  Record-shaped dicts (values of
    differing types) stay inferred, since a closed type is what property
    access wants there, and so does a one-entry dict: it is as likely a
    record wrapper (``{"cases": [...]}``) as a map, and the closed type
    serves property access while the annotation would drag in the long
    union hint of whatever it wraps.  Only object literals qualify: the
    ``MAP`` dict format already infers ``Map<string, unknown>`` from its
    opener.  Ordered maps always render as object literals regardless
    of the dict format, so they qualify unconditionally.
    """
    match data:
        case dict() if len(data) == 0:
            return True
        case dict() if dict_is_object_literal or isinstance(data, OrderedMap):
            return (
                len(data) > 1
                and len({value_hint(value) for value in data.values()}) == 1
            )
        case list() | set():
            return len(data) == 0
        case _:
            return False


@beartype
def _format_ts_typed_declaration(
    *,
    name: str,
    value: str,
    data: Value,
    _modifiers: frozenset[enum.Enum],
    keyword: str,
    date_hint: str,
    datetime_hint: str,
    dict_hint_template: str,
    sequence_is_tuple: bool,
) -> str:
    """Format a TypeScript variable declaration with an explicit type."""
    hint = _ts_type_hint(
        data=data,
        date_hint=date_hint,
        datetime_hint=datetime_hint,
        dict_hint_template=dict_hint_template,
        sequence_is_tuple=sequence_is_tuple,
    )
    return f"{keyword} {name}: {hint} = {value};"


@beartype
def _render_ts_tuple(
    value: list[Value], elements: Sequence[str], /
) -> RenderedTupleLiteral:
    """Render a heterogeneous scalar array as an ``as const`` tuple.

    ``collect_tuple_list_ids`` only marks arrays spanning at least two
    scalar buckets, so the literal always has at least two elements;
    *value* is unused because every element arrives already formatted.
    The ``[`` opener and ``] as const`` closer are the same array
    literal / ``as const`` syntax the whole-program ``SequenceFormats``
    ``ARRAY`` opener and ``TUPLE`` closer use (kept in sync with
    :class:`TypeScript.SequenceFormats`); ``as const`` makes TypeScript
    infer the per-element ``readonly [T0, T1, ...]`` tuple type instead
    of a widened ``(T0 | T1)[]`` array type.
    """
    del value
    return RenderedTupleLiteral(
        head="[",
        entries=tuple(elements),
        closer="] as const",
        compact_pad="",
        # ``[\n  a,\n  b,\n] as const`` is valid TypeScript, so keep the
        # language-wide trailing-comma policy for the multiline form.
        multiline_trailing_comma=True,
    )


@beartype
def _ts_tuple_list_ids(data: Value, /) -> frozenset[int]:
    """Adapt :func:`collect_tuple_list_ids` to the positional
    ``compute_tuple_list_ids`` hook signature.
    """
    return collect_tuple_list_ids(data=data)


_TS_TUPLE_BEHAVIOR = HeterogeneousBehavior(
    skip_scalar_checks=False,
    compute_wrap_ids=no_compute_wrap_ids,
    wrap_scalar=None,
    wrap_non_scalar=None,
    wrap_empty_container=None,
    empty_container_literal_overrides=no_empty_container_literal_overrides,
    compute_call_slot_wrap_ids=no_compute_call_slot_wrap_ids,
    dict_open_for_wrap_ids=None,
    widens_nested_maps_by_wrapping_scalars=False,
    widens_unrecordizable_nested_sibling_maps=False,
    render_record_literal=None,
    compute_record_shapes=None,
    render_tuple_literal=_render_ts_tuple,
    compute_tuple_list_ids=_ts_tuple_list_ids,
    alias_record_ids=None,
)
"""``TUPLE`` strategy behavior: render a fixed-length heterogeneous
scalar array (a dict value or the document root, all elements scalar,
spanning at least two scalar buckets) as an ``[e0, e1, ...] as const``
tuple literal.

TypeScript already represents the carved-out scalar checks via union
array / value types (``skip_scalar_checks`` is irrelevant -- the
sequence/dict formats report ``supports_heterogeneity``), so this only
adds the tuple render hook and the list-id collector; there is no
``RECORD`` behavior to compose (TypeScript has none) and no
data-dependent preamble (``as const`` needs no imports).
"""


# Work around https://github.com/astral-sh/ty/issues/4573.
if TYPE_CHECKING:
    _BytesEnumMember = enum.member[Callable[[bytes], str]]
    _StringEnumMember = enum.member[Callable[[str], str]]
else:
    _BytesEnumMember = enum.member
    _StringEnumMember = enum.member


@beartype
@dataclasses.dataclass(frozen=True, kw_only=True)
class TypeScript(metaclass=LanguageCls):
    """TypeScript language specification.

    Args:
        date_format: How to format :class:`datetime.date` values.

            * ``date_formats.JS`` — local-midnight ``new Date(...)`` call,
              e.g. ``new Date(2024, 0, 15)``.
            * ``date_formats.ISO`` — ISO 8601 quoted string,
              e.g. ``"2024-01-15"``.

        datetime_format: How to format :class:`datetime.datetime` values.

            * ``datetime_formats.JS`` — ``new Date(...)`` call,
              e.g. ``new Date("2024-01-15T12:30:00")``.
            * ``datetime_formats.ISO`` — ISO 8601 quoted string,
              e.g. ``"2024-01-15T12:30:00"``.

        sequence_format: Which TypeScript sequence type to use.

            * ``sequence_formats.ARRAY`` — array literal,
              e.g. ``[1, 2, 3]``.
            * ``sequence_formats.TUPLE`` — ``as const`` tuple literal,
              e.g. ``[1, 2, 3] as const``.  TypeScript infers
              per-element types instead of a union array type.
    """

    format_call_class_scope_stub = default_format_call_stub

    reserved_module_identifiers: ClassVar[frozenset[str]] = frozenset()
    immutable_variable_modifiers: ClassVar[frozenset[enum.Enum]] = frozenset()
    wrap_in_file_tolerates_pre_indent = True
    uses_resolved_ref_declaration_data = True
    module_name_shares_variable_scope = False
    reserved_variable_identifier_pattern: ClassVar[re.Pattern[str] | None] = (
        None
    )
    reserved_call_parameter_identifiers: ClassVar[frozenset[str]] = frozenset()
    reserved_call_parameter_identifier_pattern: ClassVar[
        re.Pattern[str] | None
    ] = None
    uses_data_keyword_for_algebraic_constructors = False
    accepts_type_name_call_target = True
    declares_type_name_call_target = True
    dotted_call_root_shares_entrypoint_namespace = True
    reserved_bare_call_target_identifiers: ClassVar[frozenset[str]] = (
        frozenset()
    )
    reserved_call_target_head_identifiers: ClassVar[frozenset[str]] = (
        frozenset()
    )
    contextual_call_target_identifiers: ClassVar[frozenset[str]] = frozenset()
    call_parameter_shadowing = CallParameterShadowing.ALLOWED
    reserved_call_target_keywords_case_sensitive = True
    module_name_must_start_uppercase = False
    new_variable_name_syntax = NewVariableNameSyntax.ASCII
    max_variable_identifier_length: ClassVar[int | None] = None
    call_stub_result: ClassVar[CallStubResult | None] = None
    call_literal_syntax: ClassVar[None] = None
    call_target_name_syntax: ClassVar[NewVariableNameSyntax | None] = None
    supports_multiline_dict_layout = True
    pools_map_integer_width = True

    format_integer_widened = no_format_integer_widened
    format_integer_beyond_i64 = no_format_integer_beyond_i64
    format_call_variable_assignment = default_format_call_variable_assignment
    format_constructor_target: ClassVar["staticmethod[[str], str]"] = (
        staticmethod(new_constructor_target)
    )
    sequence_binding_declarations = default_sequence_binding_declarations
    format_call_binding_body_preamble = no_call_binding_body_preamble
    format_call_binding_file_pragmas = no_call_binding_file_pragmas

    leading_preamble = no_leading_preamble
    extension = ".ts"
    pygments_name = "typescript"
    stringifies_nested_collections = False
    supports_special_floats = True
    supports_variable_names = True
    supports_no_variable_wrap_in_file = True
    wraps_data_dependent_preamble_in_body = False
    dict_supports_heterogeneous_values = True
    supports_local_binding_documents = False
    supports_stateful_free_call_consumers = True
    supports_stateful_receiver_result_checks = True
    supports_native_invocations = False
    supports_dotted_calls = True
    has_free_function_calls = True
    reserved_identifiers: ClassVar[frozenset[str]] = frozenset()
    declares_call_parameter_names = True
    reserved_variable_identifiers_case_sensitive: bool = True
    reserved_variable_identifiers: frozenset[str] = frozenset(
        {
            "abstract",
            "any",
            "as",
            "asserts",
            "await",
            "bigint",
            "boolean",
            "break",
            "case",
            "catch",
            "class",
            "const",
            "constructor",
            "continue",
            "debugger",
            "declare",
            "default",
            "delete",
            "do",
            "else",
            "enum",
            "export",
            "extends",
            "false",
            "finally",
            "for",
            "from",
            "function",
            "get",
            "if",
            "implements",
            "import",
            "in",
            "infer",
            "instanceof",
            "interface",
            "intrinsic",
            "is",
            "keyof",
            "let",
            "module",
            "namespace",
            "never",
            "new",
            "null",
            "number",
            "object",
            "of",
            "package",
            "private",
            "protected",
            "public",
            "readonly",
            "require",
            "return",
            "satisfies",
            "set",
            "static",
            "string",
            "super",
            "switch",
            "symbol",
            "this",
            "throw",
            "true",
            "try",
            "type",
            "typeof",
            "undefined",
            "unique",
            "unknown",
            "var",
            "void",
            "while",
            "with",
            "yield",
        }
    )
    allows_empty_call_parens = True
    supports_dotted_call_stub = True
    dotted_call_stub_indexes_colliding_helpers = False
    call_returns_expression = True
    supports_json_call_result_binding = False
    supports_zero_parameter_calls = True
    max_call_parameters = NO_CALL_PARAMETER_LIMIT
    supports_inline_multiline_dict_args = True
    supports_standalone_comments_in_wrapped_calls = True
    supports_multi_param_call_wrapper_stub = True
    supports_variadic_calls = False
    supports_dict_literal_as_free_expression = True
    supports_module_name = False
    supports_empty_dict_key = False
    supports_call_style = True
    supports_bare_mapping_documents = False
    supports_json_object_documents = False
    supports_default_dict_key_type = False
    supports_default_dict_value_type = False
    supports_nullable_object_fallbacks = False
    supports_default_sequence_element_type = False
    supports_key_value_assignment_documents = False
    supports_default_set_element_type = False
    supports_default_ordered_map_value_type = False
    json_type_variant_name_suffix: ClassVar[str | None] = None
    supports_non_ascii_string_literals = True
    supports_multiline_string_literals = True
    supports_empty_sibling_sequence_type_hints = True
    supports_typed_dict_open = False
    language_id: ClassVar[str] = "typescript"
    variant_metadata: ClassVar[VariantMetadata] = VariantMetadata(
        round_trip_capabilities=frozenset(
            {
                RoundTripCapability.INTERPOLATION_STRINGS,
                RoundTripCapability.EMBEDDED_NUL,
            }
        ),
        modifier_sequence_format_overrides={},
        string_literals_escape_null_byte=True,
        supports_ref_elements_in_tuple_strategy=False,
    )
    supports_record_struct_name_prefix = False
    supports_record_shape_names = False
    record_shape_names_emit_declarations = False
    supports_non_string_dict_keys = False
    checks_raw_control_dict_keys_separately = False

    format_call_arg: ClassVar["staticmethod[[Value, str], str]"] = (
        staticmethod(
            identity_call_arg,
        )
    )
    """Callable that rewrites a formatted direct call argument."""

    class DateFormats(DateFormatEnum):
        """Date formatting options for TypeScript."""

        JS = DateFormatConfig(
            formatter=format_date_javascript,
            preamble_lines=(),
            type_produced=dt.date,
        )
        ISO = DateFormatConfig(
            formatter=format_date_iso, type_produced=str, preamble_lines=()
        )

    class DatetimeFormats(DatetimeFormatEnum):
        """Datetime formatting options for TypeScript."""

        JS = DatetimeFormatConfig(
            formatter=format_datetime_javascript,
            preamble_lines=(),
            type_produced=dt.datetime,
        )
        ISO = DatetimeFormatConfig(
            formatter=format_datetime_iso,
            type_produced=str,
            preamble_lines=(),
        )

        EPOCH = DatetimeFormatConfig(
            formatter=format_datetime_epoch,
            type_produced=int,
            preamble_lines=(),
        )

    class BytesFormats(FormatValueMixin[Callable[[bytes], str]], enum.Enum):
        """Bytes formatting options."""

        HEX = _BytesEnumMember(value=format_bytes_hex)
        BASE64 = _BytesEnumMember(value=format_bytes_base64)

        def __call__(self, data: bytes, /) -> str:
            """Format bytes."""
            return self.value(data)

    class SequenceFormats(enum.Enum):
        """Sequence type options for TypeScript."""

        ARRAY = SequenceFormatConfig(
            length_is_part_of_type=False,
            sequence_open=fixed_open(open_str="["),
            close="]",
            supports_heterogeneity=True,
            single_element_trailing_comma=False,
            single_element_template=None,
            supports_trailing_comma=True,
            empty_sequence=None,
            preamble_lines=(),
            format_entry=passthrough_sequence_entry,
            typed_opener_fallback=None,
            uses_typed_literal_for_scalars=False,
            requires_uniform_record_shapes=False,
            declared_type=None,
            narrowed_empty_form=None,
        )
        TUPLE = SequenceFormatConfig(
            length_is_part_of_type=True,
            sequence_open=fixed_open(open_str="["),
            close="] as const",
            supports_heterogeneity=True,
            single_element_trailing_comma=False,
            single_element_template=None,
            supports_trailing_comma=True,
            empty_sequence="[] as const",
            preamble_lines=(),
            format_entry=passthrough_sequence_entry,
            typed_opener_fallback=None,
            uses_typed_literal_for_scalars=False,
            requires_uniform_record_shapes=False,
            declared_type=None,
            narrowed_empty_form=None,
        )

    class SetFormats(enum.Enum):
        """Set type options for TypeScript."""

        SET = SetFormatConfig(
            set_open=fixed_open(open_str="new Set(["),
            close="])",
            empty_set="new Set()",
            preamble_lines=(),
            set_opener_template="",
            supports_heterogeneity=True,
            supports_trailing_comma=True,
        )

    class CommentFormats(enum.Enum):
        """Comment style options."""

        DOUBLE_SLASH = CommentConfig(
            prefix="//",
            suffix="",
        )
        BLOCK = CommentConfig(
            prefix="/*",
            suffix=" */",
        )

    class StatementTerminatorStyles(enum.Enum):
        """Statement terminator options."""

        SEMICOLON = enum.auto()
        NONE = "none"

        def wrap_formatter(
            self,
            *,
            formatter: Callable[[str, str, Value, frozenset[enum.Enum]], str],
        ) -> Callable[[str, str, Value, frozenset[enum.Enum]], str]:
            """Wrap a formatter to match this statement terminator
            style.
            """
            if self.value != "none":
                return formatter

            @beartype
            def without_semicolon(
                name: str,
                value: str,
                data: Value,
                _modifiers: frozenset[enum.Enum],
                /,
            ) -> str:
                """Format without a trailing semicolon."""
                return formatter(name, value, data, _modifiers).removesuffix(
                    ";"
                )

            return without_semicolon

    class DeclarationStyles(enum.Enum):
        """Declaration style options."""

        CONST = DeclarationStyleConfig(
            formatter=variable_declaration_formatter(
                template="const {name} = {value};"
            ),
            supports_redefinition=False,
        )
        LET = DeclarationStyleConfig(
            formatter=variable_declaration_formatter(
                template="let {name} = {value};"
            ),
            supports_redefinition=True,
        )
        VAR = DeclarationStyleConfig(
            formatter=variable_declaration_formatter(
                template="var {name} = {value};"
            ),
            supports_redefinition=True,
        )

    class DictEntryStyles(enum.Enum):
        """Dict entry style options."""

        DEFAULT = enum.auto()

    class DictFormats(enum.Enum):
        """Dict/map format options."""

        OBJECT = _TypeScriptObjectDictFormatConfig(
            dict_open=fixed_open(open_str="{"),
            close="}",
            format_entry=dict_entry_with_separator(
                separator=": ",
                format_value=passthrough_sequence_entry,
            ),
            empty_dict=None,
            preamble_lines=(),
            narrowed_open=None,
            supports_trailing_comma=True,
            narrowed_empty_form=None,
        )
        MAP = DictFormatConfig(
            dict_open=fixed_open(open_str="new Map<string, unknown>(["),
            close="])",
            format_entry=dict_entry_with_template(
                template="[{key}, {value}]",
                format_value=passthrough_sequence_entry,
            ),
            empty_dict="new Map()",
            preamble_lines=(),
            narrowed_open=None,
            supports_trailing_comma=True,
            narrowed_empty_form=None,
        )

    class EmptyDictKey(enum.Enum):
        """Empty dict key options."""

        ALLOW = enum.auto()

    class FloatFormats(
        FloatSpecialsMixin,
        enum.Enum,
        positive_infinity="Infinity",
        negative_infinity="-Infinity",
        nan="NaN",
    ):
        """Float format options."""

        REPR = enum.member(value=format_float_repr)
        SCIENTIFIC = enum.member(value=format_float_scientific)
        FIXED = enum.member(value=format_float_fixed)

    class IntegerFormats(enum.Enum):
        """Integer format options."""

        DECIMAL = MappingProxyType(
            mapping={
                "NONE": str,
                "UNDERSCORE": format_integer_underscore,
            }
        )
        HEX = MappingProxyType(
            mapping={
                "NONE": format_integer_hex,
                "UNDERSCORE": format_integer_hex,
            }
        )
        OCTAL = MappingProxyType(
            mapping={
                "NONE": format_integer_octal,
                "UNDERSCORE": format_integer_octal,
            }
        )
        BINARY = MappingProxyType(
            mapping={
                "NONE": format_integer_binary,
                "UNDERSCORE": format_integer_binary,
            }
        )

        def get_formatter(
            self,
            *,
            numeric_separator: enum.Enum,
        ) -> Callable[[int], str]:
            """Return the integer formatter for the given separator."""
            formatter: Callable[[int], str] = self.value[
                numeric_separator.name
            ]
            return formatter

    class NumericLiteralSuffixes(enum.Enum):
        """Numeric literal suffix options."""

        NONE = enum.auto()

    class NumericSeparators(enum.Enum):
        """Numeric separator options."""

        NONE = enum.auto()
        UNDERSCORE = enum.auto()

    class NumericStyles(enum.Enum):
        """Numeric literal style options."""

        OVERLOADED = enum.auto()

    class StringFormats(FormatValueMixin[Callable[[str], str]], enum.Enum):
        """String format options."""

        DOUBLE = _StringEnumMember(value=_format_string_double)
        SINGLE = _StringEnumMember(value=_format_string_single)
        MULTILINE = _StringEnumMember(value=_format_string_multiline)

        def __call__(self, value: str, /) -> str:
            """Format a string."""
            return self.value(value)

    class TrailingCommas(enum.Enum):
        """Trailing comma options."""

        YES = TrailingCommaConfig(multiline_trailing_comma=True)
        NO = TrailingCommaConfig(multiline_trailing_comma=False)

    date_formats = DateFormats
    datetime_formats = DatetimeFormats
    bytes_formats = BytesFormats
    sequence_formats = SequenceFormats
    set_formats = SetFormats
    comment_formats = CommentFormats

    class VariableTypeHints(enum.Enum):
        """Variable type hint options."""

        NEVER = enum.auto()
        ALWAYS = enum.auto()
        SAFE = enum.auto()

        def formatter(
            self,
            *,
            auto_formatter: Callable[
                [str, str, Value, frozenset[enum.Enum]], str
            ],
            keyword: str,
            date_hint: str,
            datetime_hint: str,
            dict_hint_template: str,
            dict_is_object_literal: bool,
            sequence_is_tuple: bool,
        ) -> Callable[[str, str, Value, frozenset[enum.Enum]], str]:
            """Return the variable declaration formatter."""

            @beartype
            def _typed_formatter(
                name: str,
                value: str,
                data: Value,
                modifiers: frozenset[enum.Enum],
                /,
            ) -> str:
                """Adapt :func:`_format_ts_typed_declaration` to the
                positional formatter interface.
                """
                return _format_ts_typed_declaration(
                    name=name,
                    value=value,
                    data=data,
                    _modifiers=modifiers,
                    keyword=keyword,
                    date_hint=date_hint,
                    datetime_hint=datetime_hint,
                    dict_hint_template=dict_hint_template,
                    sequence_is_tuple=sequence_is_tuple,
                )

            if self is type(self).ALWAYS:
                return _typed_formatter

            @beartype
            def _safe_formatter(
                name: str,
                value: str,
                data: Value,
                modifiers: frozenset[enum.Enum],
                /,
            ) -> str:
                """Annotate only when inference would go wrong.

                Applies to both NEVER and SAFE: empty collection
                literals are inferred as evolving ``any[]`` / ``{}`` /
                ``Set<unknown>`` and break under ``--noImplicitAny``
                once the variable is consumed elsewhere, and a
                homogeneous object-literal map is inferred as a closed
                type that ``--strict`` refuses to index with a
                ``string`` key, so the annotation is unavoidable even
                when callers asked to suppress hints.
                """

                @beartype
                def _value_hint(value: Value, /) -> str:
                    """Type hint for one map value, for the
                    homogeneity check.
                    """
                    return _ts_type_hint(
                        data=value,
                        date_hint=date_hint,
                        datetime_hint=datetime_hint,
                        dict_hint_template=dict_hint_template,
                        sequence_is_tuple=sequence_is_tuple,
                    )

                if _ts_inference_widens_unsafely(
                    data=data,
                    dict_is_object_literal=dict_is_object_literal,
                    value_hint=_value_hint,
                ):
                    return _typed_formatter(
                        name,
                        value,
                        data,
                        modifiers,
                    )
                return auto_formatter(name, value, data, modifiers)

            return _safe_formatter

    variable_type_hints_formats = VariableTypeHints
    declaration_styles = DeclarationStyles
    dict_entry_styles = DictEntryStyles
    dict_formats = DictFormats
    empty_dict_keys = EmptyDictKey
    float_formats = FloatFormats
    integer_formats = IntegerFormats
    integer_width_strategies = BareIntegerWidthStrategies
    numeric_literal_suffixes = NumericLiteralSuffixes
    numeric_separators = NumericSeparators
    numeric_styles = NumericStyles
    string_formats = StringFormats
    trailing_commas = TrailingCommas
    statement_terminator_styles = StatementTerminatorStyles

    class CallStyles(enum.Enum):
        """TypeScript call style options."""

        OBJECT = ObjectCallStyle(
            separator=": ", computed_names=frozenset({"__proto__"})
        )
        POSITIONAL = PositionalCallStyle(
            arg_separator=", ", parenthesize_each_arg=False
        )

    call_styles = CallStyles

    class Modifiers(enum.Enum):
        """C++/Java/C#-style declaration modifiers: this language has none."""

    modifiers = Modifiers

    class HeterogeneousStrategies(enum.Enum):
        """Heterogeneous-scalar strategy options.

        TypeScript represents heterogeneous scalar collections with
        union element / value types by default (``ERROR``); ``TUPLE``
        additionally renders a fixed-length heterogeneous scalar array
        (a dict value or the document root, all elements scalar,
        spanning at least two scalar buckets) as an
        ``[e0, e1, ...] as const`` tuple literal, which TypeScript
        infers as a ``readonly [T0, T1, ...]`` tuple type.
        """

        ERROR = NO_HETEROGENEOUS_BEHAVIOR
        TUPLE = _TS_TUPLE_BEHAVIOR

    heterogeneous_strategies = HeterogeneousStrategies

    class JsonTypes(JsonType):
        """Empty: this language has no JSON value-type variants."""

    json_types = JsonTypes

    class BoolFormats(enum.Enum):
        """Empty: this language has no alternative boolean formats."""

    bool_formats = BoolFormats

    class VersionFormats(enum.Enum):
        """Version options for TypeScript."""

        V5 = enum.auto()

    version_formats = VersionFormats

    modifier_combinations: ClassVar[tuple[ModifierCombination, ...]] = ()
    identifier_cases: ClassVar[tuple[IdentifierCase, ...]] = (
        IdentifierCase.CAMEL,
        IdentifierCase.PASCAL,
        IdentifierCase.UPPER_SNAKE,
    )
    supported_ref_cases: ClassVar[frozenset[IdentifierCase]] = (
        NON_KEBAB_REF_CASES
    )

    validate_spec_for_data = no_validate_spec_for_data

    validate_call_arg = default_validate_call_arg

    format_call_statement = default_format_call_statement

    wrap_calls_with_declarations = default_wrap_calls_with_declarations

    @staticmethod
    def wrap_in_file(
        *,
        content: str,
        context: FileWrapperContext,
    ) -> str:
        """Wrap a TypeScript declaration as a module."""
        body_preamble = context.body_preamble
        content = prepend_body_preamble(
            content=parenthesize_bare_object(
                content=content,
                context=context,
            ),
            body_preamble=body_preamble,
        )
        return f"{content}\nexport {{}};"

    @staticmethod
    def wrap_combined_in_file(
        *,
        declaration: str,
        assignment: str,
        context: FileWrapperContext,
    ) -> str:
        """Wrap TypeScript declaration + assignment as a module."""
        return TypeScript.wrap_in_file(
            content=declaration + "\n" + assignment,
            context=context,
        )

    date_format: DateFormats = DateFormats.JS
    datetime_format: DatetimeFormats = DatetimeFormats.JS
    bytes_format: BytesFormats = BytesFormats.HEX
    sequence_format: SequenceFormats = SequenceFormats.ARRAY
    set_format: SetFormats = SetFormats.SET
    variable_type_hints: VariableTypeHints = VariableTypeHints.NEVER
    comment_format: CommentFormats = CommentFormats.DOUBLE_SLASH
    declaration_style: DeclarationStyles = DeclarationStyles.CONST
    dict_entry_style: DictEntryStyles = DictEntryStyles.DEFAULT
    dict_format: DictFormats = DictFormats.OBJECT
    float_format: FloatFormats = FloatFormats.REPR
    integer_format: IntegerFormats = IntegerFormats.DECIMAL
    integer_width_strategy: BareIntegerWidthStrategies = (
        BareIntegerWidthStrategies.BARE
    )
    numeric_literal_suffix: NumericLiteralSuffixes = (
        NumericLiteralSuffixes.NONE
    )
    numeric_separator: NumericSeparators = NumericSeparators.NONE
    numeric_style: NumericStyles = NumericStyles.OVERLOADED
    string_format: StringFormats = StringFormats.DOUBLE
    trailing_comma: TrailingCommas = TrailingCommas.YES
    statement_terminator_style: StatementTerminatorStyles = (
        StatementTerminatorStyles.SEMICOLON
    )
    call_style: CallStyles = CallStyles.OBJECT
    heterogeneous_strategy: HeterogeneousStrategies = (
        HeterogeneousStrategies.ERROR
    )
    # Keep in sync with the `tsc` syntax-check call in
    # `.github/workflows/lint.yml`, which parses `.ts` fixtures, and with
    # `JavaScript.language_version` in
    # `src/literalizer/languages/javascript.py` (the shared ECMAScript
    # target).
    language_version: VersionFormats = VersionFormats.V5
    indent: str = "  "

    null_literal: ClassVar[str] = "null"
    true_literal: ClassVar[str] = "true"
    false_literal: ClassVar[str] = "false"
    indent_closing_delimiter: ClassVar[bool] = False
    element_separator: ClassVar[str] = ", "
    skip_null_dict_values: ClassVar[bool] = False
    supports_collection_comments: ClassVar[bool] = True
    supports_scalar_before_comments: ClassVar[bool] = True
    supports_scalar_inline_comments: ClassVar[bool] = True
    statement_terminator: ClassVar[str] = ";"
    static_preamble: ClassVar[Sequence[str]] = ()
    static_body_preamble: ClassVar[Sequence[str]] = ()
    special_float_preamble: ClassVar[tuple[str, ...]] = ()

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_sequence_entry(self) -> Callable[[Value, str], str]:
        """Format a sequence entry."""
        return passthrough_sequence_entry

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_set_entry(self) -> Callable[[Value, str], str]:
        """Format a set entry."""
        return passthrough_set_entry

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def data_dependent_preamble(self) -> Callable[[Value], tuple[str, ...]]:
        """Return data-dependent preamble lines."""
        return no_data_preamble

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def heterogeneous_behavior(self) -> HeterogeneousBehavior:
        """Return the heterogeneous-behavior config."""
        return self.heterogeneous_strategy.value

    call_data_dependent_preamble = default_call_data_dependent_preamble

    type_hint_collection_preamble_lines = (
        default_type_hint_collection_preamble_lines
    )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_call_stub(
        self,
    ) -> Callable[
        [Sequence[str], Sequence[str], StubReturn, Sequence[Value]],
        tuple[str, ...],
    ]:
        """Return stub declarations for a call expression."""
        return _ts_call_stub

    format_call_preamble_stub = default_format_call_stub

    format_call_target = default_format_call_target

    format_call_ref_identifier = default_format_call_ref_identifier

    format_call_arg_ref_identifier = default_format_call_arg_ref_identifier

    format_call_arg_ref_identifier_consumable = (
        default_format_call_arg_ref_identifier_consumable
    )

    consumable_ref_value_inhibits_consuming_form = (
        default_consumable_ref_value_inhibits_consuming_form
    )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def sequence_format_config(self) -> SequenceFormatConfig:
        """Configuration for the chosen sequence format."""
        return self.sequence_format.value

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def set_format_config(self) -> SetFormatConfig:
        """Configuration for the chosen set format."""
        return self.set_format.value

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def sequence_open(self) -> Callable[[list[Value]], str]:
        """Callable that returns the opening delimiter for a sequence."""
        return self.sequence_format.value.sequence_open

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def dict_format_config(self) -> DictFormatConfig:
        """Configuration for dict formatting."""
        config: DictFormatConfig = self.dict_format.value
        if (
            self.string_format.name == "MULTILINE"
            and self.dict_format.name == "OBJECT"
        ):
            return _TypeScriptComputedDictFormatConfig(
                dict_open=config.dict_open,
                close=config.close,
                format_entry=dict_entry_with_separator(
                    separator=": ",
                    format_value=passthrough_sequence_entry,
                ),
                empty_dict=config.empty_dict,
                preamble_lines=config.preamble_lines,
                narrowed_open=config.narrowed_open,
                supports_trailing_comma=config.supports_trailing_comma,
                narrowed_empty_form=config.narrowed_empty_form,
            )
        return config

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def trailing_comma_config(self) -> TrailingCommaConfig:
        """Configuration for trailing-comma behavior."""
        return self.trailing_comma.value

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_bytes(self) -> Callable[[bytes], str]:
        """Callable that formats a bytes value as a string literal."""
        return self.bytes_format

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_date(self) -> Callable[[dt.date], str]:
        """Callable that formats a date as a string literal."""
        return self.date_format

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_datetime(self) -> Callable[[dt.datetime], str]:
        """Callable that formats a datetime as a string literal."""
        return self.datetime_format

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_time(self) -> Callable[[dt.time], str]:
        """Callable that formats a time as a string literal."""
        return format_time_iso

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_string(self) -> Callable[[str], str]:
        """Callable that formats a string value as a quoted literal."""
        return self.string_format

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_float(self) -> Callable[[float], str]:
        """Callable that formats a float value as a literal."""
        return self.float_format

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_integer(self) -> Callable[[int], str]:
        """Callable that formats an int value as a literal.

        JavaScript's ``number`` is an IEEE 754 double whose integer
        precision tops out at ``Number.MAX_SAFE_INTEGER`` (``2**53 -
        1``).  Above that, a bare numeric literal silently loses
        precision on parse, so reject the value at literalize time with
        :class:`UnrepresentableIntegerError` rather than emit a literal
        that no longer round-trips.  Wrapping such values in a
        ``BigInt`` literal (``99n``) is a separate strategy not yet
        offered for TypeScript.
        """
        return make_overflow_fallback_formatter(
            base=self.integer_format.get_formatter(
                numeric_separator=self.numeric_separator,
            ),
            min_value=-(2**53 - 1),
            max_value=2**53 - 1,
            fallback=raise_for_unrepresentable_int(
                language_name="TypeScript",
            ),
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def comment_config(self) -> CommentConfig:
        """Configuration for the language's comment syntax."""
        return self.comment_format.value

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def ordered_map_format_config(self) -> OrderedMapFormatConfig:
        """Configuration for ordered-map formatting."""
        config_cls: type[OrderedMapFormatConfig]
        config_cls = _TypeScriptObjectOrderedMapFormatConfig
        if self.string_format.name == "MULTILINE":
            config_cls = _TypeScriptComputedOrderedMapFormatConfig
        return config_cls(
            ordered_map_open=fixed_open(open_str="{"),
            close="}",
            preamble_lines=(),
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_ordered_map_entry(self) -> Callable[[str, Value, str], str]:
        """Callable that formats one ordered-map entry."""
        return dict_entry_with_separator(
            separator=": ",
            format_value=passthrough_sequence_entry,
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_variable_declaration(
        self,
    ) -> Callable[[str, str, Value, frozenset[enum.Enum]], str]:
        """Callable that formats a new variable declaration."""
        effective_date_hint = "Date"
        if self.date_format.value.type_produced is str:
            effective_date_hint = "string"
        if self.datetime_format.value.type_produced is int:
            effective_datetime_hint = "number"
        else:
            effective_datetime_hint = "Date"
            if self.datetime_format.value.type_produced is str:
                effective_datetime_hint = "string"
        effective_dict_hint_template = "Record<string, {val}>"
        if self.dict_format is type(self.dict_format).MAP:
            effective_dict_hint_template = "Map<string, {val}>"
        base_decl = self.variable_type_hints.formatter(
            auto_formatter=self.declaration_style.value.formatter,
            keyword=self.declaration_style.name.lower(),
            date_hint=(effective_date_hint),
            datetime_hint=(effective_datetime_hint),
            dict_hint_template=(effective_dict_hint_template),
            dict_is_object_literal=(
                self.dict_format is type(self.dict_format).OBJECT
            ),
            sequence_is_tuple=(
                self.sequence_format is type(self.sequence_format).TUPLE
            ),
        )
        return self.statement_terminator_style.wrap_formatter(
            formatter=base_decl
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_call_variable_declaration(
        self,
    ) -> Callable[[str, str, Value, frozenset[enum.Enum]], str]:
        """Callable that formats a declaration binding a call result.

        The input row describes call arguments, not the call's return
        type, so TypeScript call-result bindings intentionally rely on
        inference instead of reusing literal-derived annotations.
        """
        return self.statement_terminator_style.wrap_formatter(
            formatter=self.declaration_style.value.formatter
        )

    assignment_declares_binding = requires_declared_binding
    reference_assignment_declares_binding = assignment_declares_binding
    call_assignment_declares_binding = False

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_variable_assignment(
        self,
    ) -> Callable[[str, str, Value], str]:
        """Callable that formats an assignment to an existing variable."""
        return assignment_formatter_from_declaration(
            formatter=self.statement_terminator_style.wrap_formatter(
                formatter=variable_declaration_formatter(
                    template="{name} = {value};"
                ),
            ),
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def scalar_preamble(self) -> dict[type[object], tuple[str, ...]]:
        """Per-instance scalar preamble (TypeScript needs none)."""
        return {}

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def scalar_body_preamble(self) -> dict[type[object], tuple[str, ...]]:
        """Per-instance scalar body preamble (TypeScript needs none)."""
        return {}

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def compute_body_preamble(
        self,
    ) -> Callable[[frozenset[type[object]], Value], tuple[str, ...]]:
        """Compute body-preamble lines from the scalar map."""
        return body_preamble_from_scalars(
            scalar_body_preamble=self.scalar_body_preamble,
            format_lines=tuple,
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def call_style_config(self) -> CallStyle:
        """Configuration for the chosen call style."""
        config: CallStyle = self.call_style.value
        return config
