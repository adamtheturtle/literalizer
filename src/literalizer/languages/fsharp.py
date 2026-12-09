"""F# language specification."""

import dataclasses
import datetime as dt
import enum
import re
import textwrap
from collections.abc import Callable, Mapping, Sequence
from functools import cached_property, partial
from typing import TYPE_CHECKING, ClassVar

from beartype import beartype

from literalizer._comments import NestingCommentSuffix
from literalizer._formatters.call_stubs import dotted_helper_type_names
from literalizer._formatters.collection_openers import (
    fixed_open,
)
from literalizer._formatters.format_dates import (
    date_ymd_formatter,
    datetime_ymdhms_formatter,
    format_date_iso,
    format_datetime_epoch,
    format_datetime_iso,
    format_time_fsharp,
    format_time_iso,
)
from literalizer._formatters.format_entries import (
    declaration_formatter_ignoring_modifiers,
    format_bytes_base64,
    format_bytes_hex,
    passthrough_sequence_entry,
    tuple_dict_entry,
    variable_declaration_formatter,
    variable_formatter,
)
from literalizer._formatters.format_floats import (
    format_float_fixed,
    format_float_repr,
    format_float_scientific,
)
from literalizer._formatters.format_integers import (
    I64_MAX,
    I64_MIN,
    U64_MAX,
    data_has_out_of_range_int,
    format_integer_binary,
    format_integer_hex,
    format_integer_octal,
)
from literalizer._formatters.format_strings import (
    format_string_backslash_nul_octal,
)
from literalizer._formatters.type_inference import (
    RecordShape,
    collect_record_shapes,
)
from literalizer._language import (
    NO_CALL_PARAMETER_LIMIT,
    NO_HETEROGENEOUS_BEHAVIOR,
    NON_KEBAB_REF_CASES,
    BareIntegerWidthStrategies,
    CallParameterShadowing,
    CallStubResult,
    CallStyle,
    CommandCallStyle,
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
    NullableObjectCallStubResult,
    OrderedMapFormatConfig,
    PositionalCallStyle,
    RenderedRecordLiteral,
    RoundTripCapability,
    SequenceFormatConfig,
    SetFormatConfig,
    StubReturn,
    TrailingCommaConfig,
    VariantMetadata,
    body_preamble_from_scalars,
    declares_binding,
    default_call_data_dependent_preamble,
    default_consumable_ref_value_inhibits_consuming_form,
    default_format_call_arg_ref_identifier,
    default_format_call_arg_ref_identifier_consumable,
    default_format_call_ref_identifier,
    default_format_call_stub,
    default_sequence_binding_declarations,
    default_type_hint_collection_preamble_lines,
    default_validate_call_arg,
    default_wrap_calls_with_declarations,
    freeze_scalar_preamble,
    identity_constructor_target,
    no_call_binding_body_preamble,
    no_call_binding_file_pragmas,
    no_data_preamble,
    no_format_integer_beyond_i64,
    no_format_integer_widened,
    no_leading_preamble,
    prepend_body_preamble,
)
from literalizer._types import OrderedMap, Scalar, Value
from literalizer.exceptions import (
    UnrepresentableInputError,
    UnrepresentableIntegerError,
)

_NULL_OBJECT_STUB = NullableObjectCallStubResult(
    type_name="obj",
    value="null",
    conditional_template=(
        "(\n{indent}if {call} <> {null} then\n"
        "{indent}{indent}{call}{inner_comment}\n"
        "{indent}else {null}\n){trailing_comment}"
    ),
    comment_prefix="//",
)

_FSHARP_RESERVED_IDENTIFIERS = frozenset(
    {
        "abstract",
        "and",
        "as",
        "assert",
        "atomic",
        "base",
        "begin",
        "class",
        "default",
        "delegate",
        "do",
        "done",
        "downcast",
        "downto",
        "elif",
        "else",
        "end",
        "exception",
        "extern",
        "false",
        "finally",
        "for",
        "fun",
        "function",
        "global",
        "if",
        "in",
        "inherit",
        "inline",
        "interface",
        "internal",
        "lazy",
        "let",
        "match",
        "member",
        "module",
        "mutable",
        "namespace",
        "new",
        "null",
        "of",
        "open",
        "or",
        "override",
        "private",
        "public",
        "rec",
        "return",
        "sig",
        "static",
        "struct",
        "then",
        "this",
        "throw",
        "to",
        "true",
        "try",
        "type",
        "upcast",
        "use",
        "val",
        "void",
        "when",
        "while",
        "with",
        "yield",
    }
)


@beartype
def _fsharp_discard_call(call: str, /) -> str:
    """Evaluate a call without leaving its result implicitly ignored."""
    return f"{call} |> ignore"


@beartype
def _fsharp_call_identifier(*, name: str) -> str:
    """Quote keywords in call targets and their generated stubs."""
    return (
        f"``{name}``"
        if name == "process" or name in _FSHARP_RESERVED_IDENTIFIERS
        else name
    )


@beartype
def _fsharp_call_target(parts: Sequence[str], /) -> str:
    """Preserve a call target while escaping future reserved words."""
    return ".".join(_fsharp_call_identifier(name=part) for part in parts)


@beartype
def _format_fsharp_temporal_entry(
    *,
    original: dt.date | dt.datetime | dt.time,
    formatted: str,
    prefix: str,
    date_type: type[object],
    datetime_type: type[object],
) -> str:
    """Wrap a temporal value from its configured output type."""
    if isinstance(original, dt.datetime):
        if datetime_type is int:
            return formatted
        if datetime_type is dt.datetime:
            return f"{prefix}Datetime ({formatted})"
        return f"{prefix}Str {formatted}"
    if isinstance(original, dt.time):
        return f"{prefix}Str (string ({formatted}))"
    if date_type is dt.date:
        return f"{prefix}Date ({formatted})"
    return f"{prefix}Str {formatted}"


@beartype
def _fsharp_integer_entry(
    *, original: int, formatted: str, prefix: str
) -> str:
    """Wrap a formatted integer in the FSharp value constructor."""
    negative = formatted.startswith("-")
    # ``format_integer`` already appends the ``I`` suffix for
    # values outside the signed 64-bit range; here we only add
    # the ``L`` suffix for in-range ``int64`` values.
    literal = formatted
    if I64_MIN <= original <= I64_MAX:
        literal = f"{formatted}L"
    variant = "Int" if I64_MIN <= original <= I64_MAX else "BigInt"
    if negative:
        return f"{prefix}{variant}({literal})"
    return f"{prefix}{variant} {literal}"


@beartype
def _fsharp_float_entry(*, formatted: str, prefix: str) -> str:
    """Wrap a formatted float in the FSharp value constructor."""
    negative = formatted.startswith("-")
    if negative:
        return f"{prefix}Float({formatted})"
    return f"{prefix}Float {formatted}"


@beartype
def _apply_fsharp_entry(
    *,
    original: Value,
    formatted: str,
    prefix: str,
    date_type: type[object],
    datetime_type: type[object],
) -> str:
    """Wrap a formatted entry in the appropriate F# ``Val``
    constructor.
    """
    match original:
        case bool():
            return formatted
        case int():
            return _fsharp_integer_entry(
                original=original, formatted=formatted, prefix=prefix
            )
        case float():
            return _fsharp_float_entry(formatted=formatted, prefix=prefix)
        case dt.date() | dt.time():
            return _format_fsharp_temporal_entry(
                original=original,
                formatted=formatted,
                prefix=prefix,
                date_type=date_type,
                datetime_type=datetime_type,
            )
        case str() | bytes():
            return f"{prefix}Str {formatted}"
        case _:
            return formatted


@beartype
def _build_fsharp_entry_formatter(
    *, prefix: str, date_type: type[object], datetime_type: type[object]
) -> Callable[[Value, str], str]:
    """Build an entry formatter that wraps values in F# constructors."""

    @beartype
    def _format(original: Value, formatted: str, /) -> str:
        """Delegate to module-level implementation."""
        return _apply_fsharp_entry(
            original=original,
            formatted=formatted,
            prefix=prefix,
            date_type=date_type,
            datetime_type=datetime_type,
        )

    return _format


_FSHARP_JSON_USING = "open System.Text.Json.Nodes"
_FSHARP_JSON_OBJECT_OPEN = "JsonObject(dict ["
_FSHARP_JSON_OBJECT_CLOSE = "])"
_FSHARP_JSON_ARRAY_OPEN = "JsonArray([|"
_FSHARP_JSON_ARRAY_CLOSE = "|])"
_FSHARP_JSON_EMPTY_OBJECT = "JsonObject()"
_FSHARP_JSON_EMPTY_ARRAY = "JsonArray()"


@beartype
def _fsharp_anonymous_record_literal(
    original: dict[Scalar, Value],
    formatted_fields: Mapping[str, str],
    /,
    *,
    empty_sequence_type: str,
) -> RenderedRecordLiteral:
    """Render a dictionary as a native anonymous record."""
    return RenderedRecordLiteral(
        head="{|",
        entries=tuple(
            (
                f"{key} = ({value} : obj {empty_sequence_type})"
                if original[key] == []
                else f"{key} = {value}"
            )
            for key, value in formatted_fields.items()
        ),
        closer="|}",
        compact_pad=" ",
    )


@beartype
def _fsharp_anonymous_record_shapes(
    data: Value, /
) -> Mapping[int, RecordShape]:
    """Collect dictionary shapes for native record rendering."""
    return collect_record_shapes(data=data)


@beartype
def _fsharp_native_shape(*, data: Value) -> str:
    """Describe the inferred type of a native F# record field."""
    if isinstance(data, dict):
        return repr(
            tuple(
                sorted(
                    (key, _fsharp_native_shape(data=value))
                    for key, value in data.items()
                )
            )
        )
    if isinstance(data, list):
        element_types = sorted(
            {_fsharp_native_shape(data=value) for value in data}
        )
        return f"list:{element_types!r}"
    if isinstance(data, int) and not isinstance(data, bool):
        return "bigint" if not I64_MIN <= data <= I64_MAX else "int64"
    return type(data).__name__


@beartype
def _validate_fsharp_anonymous_record(
    *, data: Value, reserved_fields: frozenset[str]
) -> None:
    """Reject values that cannot be represented as native records."""
    if isinstance(data, OrderedMap):
        msg = "F# anonymous record mode cannot represent ordered maps"
        raise UnrepresentableInputError(msg)
    if isinstance(data, dict):
        if len(data) == 0:
            msg = "F# anonymous record mode cannot represent empty records"
            raise UnrepresentableInputError(msg)
        for key, value in data.items():
            if (
                not isinstance(key, str)
                or re.fullmatch(pattern=r"[A-Za-z_][A-Za-z0-9_]*", string=key)
                is None
                or key in reserved_fields
            ):
                msg = (
                    f"F# anonymous record mode cannot represent field {key!r}"
                )
                raise UnrepresentableInputError(msg)
            _validate_fsharp_anonymous_record(
                data=value, reserved_fields=reserved_fields
            )
    elif isinstance(data, list):
        record_types = {
            _fsharp_native_shape(data=value)
            for value in data
            if isinstance(value, dict)
        }
        if len(record_types) > 1:
            msg = "F# anonymous record mode requires uniform record list types"
            raise UnrepresentableInputError(msg)
        for value in data:
            _validate_fsharp_anonymous_record(
                data=value, reserved_fields=reserved_fields
            )
    elif isinstance(data, (set, type(None))):
        msg = (
            f"F# anonymous record mode cannot represent {type(data).__name__}"
        )
        raise UnrepresentableInputError(msg)


@beartype
def _fsharp_json_wrap(*, original: Value, formatted: str) -> str:
    """Coerce an F# expression to the ``JsonNode`` base class.

    ``JsonObject`` / ``JsonArray`` literals and ``null`` are already
    valid ``JsonNode`` expressions; a scalar literal is wrapped in
    ``JsonValue.Create`` first so it becomes a ``JsonValue`` (a class
    that derives from ``JsonNode``) before the cast.  An explicit
    ``:> JsonNode`` cast is added in every case so heterogeneous
    collections type-infer as ``IDictionary<string, JsonNode>`` /
    ``JsonNode array``.
    """
    if isinstance(original, (dict, list, set)):
        return f"({formatted} :> JsonNode)"
    if original is None:
        return "(null :> JsonNode)"
    return f"(JsonValue.Create({formatted}) :> JsonNode)"


class _JsonNodeReference(str):
    """A nested reference already typed as a parent-independent
    JsonNode.
    """

    __slots__ = ()


@beartype
def _format_fsharp_json_entry(original: Value, formatted: str, /) -> str:
    """Wrap a sequence / set / dict entry for ``JsonArray`` /
    ``JsonObject``.
    """
    if isinstance(formatted, _JsonNodeReference):
        return formatted
    return _fsharp_json_wrap(original=original, formatted=formatted)


@beartype
def _format_fsharp_json_call_arg(original: Value, formatted: str, /) -> str:
    """Wrap a direct F# call argument as ``JsonNode``."""
    return _fsharp_json_wrap(original=original, formatted=formatted)


@beartype
def _fsharp_json_top_level(*, original: Value, formatted: str) -> str:
    """Render the top-level right-hand side of a ``JsonNode`` binding.

    Collection literals (``JsonObject(...)``, ``JsonArray(...)``) and
    ``null`` assign directly to a ``JsonNode``-annotated binding via
    subsumption; a scalar literal is wrapped in ``JsonValue.Create``
    so the binding holds a ``JsonValue`` (a class derived from
    ``JsonNode``) rather than a raw primitive that F# would refuse to
    widen.
    """
    if isinstance(original, (dict, list, set)):
        return formatted
    if original is None:
        return "null"
    return f"JsonValue.Create({formatted})"


@beartype
def _format_fsharp_json_assignment(
    name: str, value: str, data: Value, /
) -> str:
    """Assign a rendered literal to an F# ``JsonNode`` binding."""
    rhs = _fsharp_json_top_level(original=data, formatted=value)
    return f"let {name}: JsonNode = {rhs}"


@beartype
def _build_fsharp_json_declaration_inner(
    *,
    keyword: str,
) -> Callable[[str, str, Value], str]:
    """Build a new F# ``JsonNode`` declaration formatter."""

    @beartype
    def _format(name: str, value: str, data: Value, /) -> str:
        """Format a JSON-backed declaration."""
        rhs = _fsharp_json_top_level(original=data, formatted=value)
        return f"{keyword} {name}: JsonNode = {rhs}"

    return _format


@beartype
def _build_fsharp_datetime_epoch(
    *,
    prefix: str,
) -> Callable[[dt.datetime], str]:
    """Build a datetime formatter that produces ``{prefix}Int`` from
    Unix epoch seconds.
    """

    @beartype
    def _format(value: dt.datetime, /) -> str:
        """Format epoch seconds with the F# integer constructor."""
        formatted = format_datetime_epoch(value)
        return _apply_fsharp_entry(
            original=int(formatted),
            formatted=formatted,
            prefix=prefix,
            date_type=str,
            datetime_type=int,
        )

    return _format


_format_fsharp_datetime_epoch = _build_fsharp_datetime_epoch(prefix="F")


@beartype
def _apply_fsharp_declaration(
    *,
    name: str,
    value: str,
    data: Value,
    template: str,
    sequence_declared_type: str,
    scalar_declared_type: str,
    entry_formatter: Callable[[Value, str], str],
) -> str:
    """Format a variable declaration or assignment."""
    decl_type = scalar_declared_type
    if isinstance(data, list):
        decl_type = sequence_declared_type
    wrapped = entry_formatter(data, value)
    return template.format(
        name=name,
        declared_type=decl_type,
        wrapped=wrapped,
    )


@beartype
def _build_fsharp_declaration(
    *,
    template: str,
    sequence_declared_type: str,
    scalar_declared_type: str,
    entry_formatter: Callable[[Value, str], str],
) -> Callable[[str, str, Value], str]:
    """Build an F# variable declaration/assignment formatter."""

    @beartype
    def _format(name: str, value: str, data: Value, /) -> str:
        """Delegate to module-level implementation."""
        return _apply_fsharp_declaration(
            name=name,
            value=value,
            data=data,
            template=template,
            sequence_declared_type=sequence_declared_type,
            scalar_declared_type=scalar_declared_type,
            entry_formatter=entry_formatter,
        )

    return _format


@beartype
def _build_fsharp_call_stub_lines(
    *,
    parts: Sequence[str],
    params: Sequence[str],
    curried: bool,
) -> tuple[str, ...]:
    """Return F# stub declarations for a call name."""
    return_type = _NULL_OBJECT_STUB.type_name
    return_value = _NULL_OBJECT_STUB.value
    if curried:
        param_list = " " + " ".join(f"(_{p}: obj)" for p in params)
    else:
        param_list = "(" + ", ".join(f"_{p}: obj" for p in params) + ")"
    let_param_list = param_list
    if not curried:
        let_param_list = f" {param_list}"
    if len(parts) == 1:
        name = _fsharp_call_identifier(name=parts[0])
        return (
            f"let {name}{let_param_list} : {return_type} = {return_value}",
        )
    root = parts[0]
    method = _fsharp_call_identifier(name=parts[-1])
    fields = parts[1:-1]
    helper_types = dotted_helper_type_names(
        parts=parts[:-1],
        suffix="Type_",
        ignore_underscores=False,
        capitalize_parts=False,
    )
    if len(fields) == 0:
        cls = helper_types[0]
        return (
            f"type {cls}() =",
            (
                f"    member _.{method}{param_list}"
                f" : {return_type} = {return_value}"
            ),
            f"let {_fsharp_call_identifier(name=root)} = {cls}()",
        )
    lines: list[str] = []
    inner_cls = helper_types[-1]
    lines.append(f"type {inner_cls}() =")
    lines.append(
        f"    member _.{method}{param_list} : {return_type} = {return_value}"
    )
    prev_cls = inner_cls
    for i in range(len(fields) - 2, -1, -1):
        cls = helper_types[i + 1]
        lines.append(f"type {cls}() =")
        field = _fsharp_call_identifier(name=fields[i + 1])
        lines.append(f"    member _.{field} = {prev_cls}()")
        prev_cls = cls
    root_cls = helper_types[0]
    lines.append(f"type {root_cls}() =")
    field = _fsharp_call_identifier(name=fields[0])
    lines.append(f"    member _.{field} = {prev_cls}()")
    lines.append(f"let {_fsharp_call_identifier(name=root)} = {root_cls}()")
    return tuple(lines)


@beartype
def _fsharp_call_stub(
    parts: Sequence[str],
    params: Sequence[str],
    _stub_return: StubReturn,
    _args: Sequence[Value],
    /,
) -> tuple[str, ...]:
    """Return F# positional (tuple-form) stub declarations."""
    return _build_fsharp_call_stub_lines(
        parts=parts, params=params, curried=False
    )


@beartype
def _fsharp_curried_call_stub(
    parts: Sequence[str],
    params: Sequence[str],
    _stub_return: StubReturn,
    _args: Sequence[Value],
    /,
) -> tuple[str, ...]:
    """Return F# curried stub declarations."""
    return _build_fsharp_call_stub_lines(
        parts=parts, params=params, curried=True
    )


@beartype
def _fsharp_format_call_arg(_original: Value, formatted: str, /) -> str:
    """Wrap a formatted F# value in parentheses for curried
    application.
    """
    return f"({formatted})"


# Work around https://github.com/astral-sh/ty/issues/4573.
if TYPE_CHECKING:
    _BytesEnumMember = enum.member[Callable[[bytes], str]]
    _IntegerEnumMember = enum.member[Callable[[int], str]]
else:
    _BytesEnumMember = enum.member
    _IntegerEnumMember = enum.member


@beartype
@dataclasses.dataclass(frozen=True, kw_only=True)
class FSharp(metaclass=LanguageCls):
    """F# language specification.

    Args:
        date_format: How to format :class:`datetime.date` values.

            * ``date_formats.FSHARP`` — ``System.DateOnly(...)`` call,
              e.g. ``System.DateOnly(2024, 1, 15)``.

        datetime_format: How to format :class:`datetime.datetime` values.

            * ``datetime_formats.FSHARP`` — ``System.DateTime(...)`` call,
              e.g. ``System.DateTime(2024, 1, 15, 12, 30, 0)``.

        type_name: Name of the generated custom type.  Defaults to
            ``"Val"``.

        constructor_prefix: Prefix for generated constructor names.
            Defaults to ``"F"``, producing constructors like ``FNull``,
            ``FBool``, ``FInt``, etc.

        json_type: When set to
            ``json_types.SYSTEM_TEXT_JSON_NODE``, render values through
            ``System.Text.Json.Nodes.JsonNode`` (``JsonObject`` /
            ``JsonArray`` / ``JsonValue.Create``) instead of the generated
            tagged ``Val`` discriminated union.  Dates / datetimes /
            times switch to ISO 8601 strings (unless ``datetime_format``
            is ``EPOCH``), heterogeneous collections are accepted, and
            non-string dict keys are rejected because JSON object keys
            must be strings.

        dict_format: ``ANONYMOUS_RECORD`` emits native F# anonymous
            records for string-keyed, record-shaped input, without a
            generated ``Val`` union.  The default preserves the tagged
            representation for arbitrary dictionaries.

    Notes:
        The default tagged ``Val`` discriminated union does not
        round-trip through ``System.Text.Json.JsonSerializer.Serialize``
        (with or without ``FSharp.SystemTextJson``) without a custom
        ``JsonConverter<Val>``.  Two pitfalls:

        * The map case is emitted as ``FMap of (string * Val) list``, a
          tuple list rather than a ``Map<,>``, so that insertion order
          survives (F#'s built-in ``Map<,>`` is sorted by key).  A
          generic JSON encoder emits it as ``[[k, v], ...]`` instead of
          ``{"k": v}``.
        * ``FSharp.SystemTextJson``'s ``Untagged`` encoding ignores
          ``UnwrapSingleFieldCases``, so ``FInt 42L`` round-trips as
          ``{"Item": 42}`` rather than ``42`` (upstream behavior
          reproduced on 1.3.13 and 1.4.36).

        Users serializing ``Val`` to JSON must walk the constructors
        explicitly; selecting ``json_type=SYSTEM_TEXT_JSON_NODE`` avoids
        the ``Val`` union entirely so a single ``.ToJsonString()`` call
        round-trips the rendered value.
    """

    format_call_class_scope_stub = default_format_call_stub

    reserved_module_identifiers: ClassVar[frozenset[str]] = frozenset()
    immutable_variable_modifiers: ClassVar[frozenset[enum.Enum]] = frozenset()
    wrap_in_file_tolerates_pre_indent = True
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
    call_stub_result: ClassVar[CallStubResult | None] = _NULL_OBJECT_STUB
    call_literal_syntax: ClassVar[None] = None
    call_target_name_syntax: ClassVar[NewVariableNameSyntax | None] = None
    supports_multiline_dict_layout = True
    pools_map_integer_width = True

    format_integer_widened = no_format_integer_widened
    format_integer_beyond_i64 = no_format_integer_beyond_i64
    format_constructor_target: ClassVar["staticmethod[[str], str]"] = (
        staticmethod(identity_constructor_target)
    )
    sequence_binding_declarations = default_sequence_binding_declarations
    format_call_binding_body_preamble = no_call_binding_body_preamble
    format_call_binding_file_pragmas = no_call_binding_file_pragmas

    module_name: str = "Module"

    leading_preamble = no_leading_preamble
    extension = ".fs"
    pygments_name = "fsharp"
    stringifies_nested_collections = False
    supports_special_floats = True
    supports_variable_names = True
    supports_no_variable_wrap_in_file = False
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
    reserved_variable_identifiers: frozenset[str] = (
        _FSHARP_RESERVED_IDENTIFIERS
    )
    allows_empty_call_parens = True
    supports_dotted_call_stub = True
    dotted_call_stub_indexes_colliding_helpers = True
    call_returns_expression = True
    supports_json_call_result_binding = False
    supports_zero_parameter_calls = True
    max_call_parameters = NO_CALL_PARAMETER_LIMIT
    supports_inline_multiline_dict_args = True
    supports_standalone_comments_in_wrapped_calls = True
    supports_multi_param_call_wrapper_stub = True
    supports_variadic_calls = False
    supports_dict_literal_as_free_expression = True
    supports_module_name = True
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
    json_type_variant_name_suffix = "json_node"
    supports_non_ascii_string_literals = True
    supports_multiline_string_literals = False
    supports_empty_sibling_sequence_type_hints = True
    supports_typed_dict_open = False
    language_id: ClassVar[str] = "fsharp"
    variant_metadata: ClassVar[VariantMetadata] = VariantMetadata(
        round_trip_capabilities=frozenset(
            {
                RoundTripCapability.I64_BOUNDARIES,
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

    class DateFormats(DateFormatEnum):
        """Date format options for FSharp."""

        FSHARP = DateFormatConfig(
            formatter=date_ymd_formatter(
                template="System.DateOnly({year}, {month}, {day})",
            ),
            preamble_lines=(),
            type_produced=dt.date,
        )
        ISO = DateFormatConfig(
            formatter=format_date_iso, type_produced=str, preamble_lines=()
        )

    class DatetimeFormats(DatetimeFormatEnum):
        """Datetime format options for FSharp."""

        FSHARP = DatetimeFormatConfig(
            formatter=datetime_ymdhms_formatter(
                template="System.DateTime({year}, {month}, {day}, "
                "{hour}, {minute}, {second})",
                millisecond_template=None,
            ),
            preamble_lines=(),
            type_produced=dt.datetime,
        )
        ISO = DatetimeFormatConfig(
            formatter=format_datetime_iso,
            type_produced=str,
            preamble_lines=(),
        )

        EPOCH = DatetimeFormatConfig(
            formatter=_format_fsharp_datetime_epoch,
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
        """Sequence type options for F#."""

        LIST = SequenceFormatConfig(
            length_is_part_of_type=False,
            sequence_open=fixed_open(open_str="FList ["),
            close="]",
            supports_heterogeneity=True,
            single_element_trailing_comma=False,
            single_element_template=None,
            supports_trailing_comma=False,
            empty_sequence=None,
            preamble_lines=(),
            format_entry=passthrough_sequence_entry,
            typed_opener_fallback=None,
            uses_typed_literal_for_scalars=False,
            requires_uniform_record_shapes=False,
            declared_type="Val",
            narrowed_empty_form=None,
        )
        ARRAY = SequenceFormatConfig(
            length_is_part_of_type=False,
            sequence_open=fixed_open(open_str="[|"),
            close="|]",
            supports_heterogeneity=True,
            single_element_trailing_comma=False,
            single_element_template=None,
            supports_trailing_comma=False,
            empty_sequence=None,
            preamble_lines=(),
            format_entry=passthrough_sequence_entry,
            typed_opener_fallback=None,
            uses_typed_literal_for_scalars=False,
            requires_uniform_record_shapes=False,
            declared_type="Val array",
            narrowed_empty_form=None,
        )

    class SetFormats(enum.Enum):
        """Set type options for F#."""

        SET = SetFormatConfig(
            set_open=fixed_open(open_str="FSet ["),
            close="]",
            empty_set=None,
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
            prefix="(*",
            suffix=NestingCommentSuffix(object=" *)"),
        )

    class DeclarationStyles(enum.Enum):
        """Declaration style options."""

        LET = DeclarationStyleConfig(
            formatter=variable_declaration_formatter(
                template="let {name} = {value}",
            ),
            supports_redefinition=False,
        )
        LET_MUTABLE = DeclarationStyleConfig(
            formatter=variable_declaration_formatter(
                template="let mutable {name} = {value}",
            ),
            supports_redefinition=True,
        )

    class DictEntryStyles(enum.Enum):
        """Dict entry style options."""

        DEFAULT = enum.auto()

    class DictFormats(enum.Enum):
        """Dict/map format options."""

        DEFAULT = enum.auto()
        ANONYMOUS_RECORD = enum.auto()

    class EmptyDictKey(enum.Enum):
        """Empty dict key options."""

        ALLOW = enum.auto()

    class FloatFormats(
        FloatSpecialsMixin,
        enum.Enum,
        positive_infinity="infinity",
        negative_infinity="-infinity",
        nan="nan",
    ):
        """Float format options."""

        REPR = enum.member(value=format_float_repr)
        SCIENTIFIC = enum.member(value=format_float_scientific)
        FIXED = enum.member(value=format_float_fixed)

    class IntegerFormats(FormatValueMixin[Callable[[int], str]], enum.Enum):
        """Integer format options.

        Values outside the signed 64-bit range require decimal ``bigint``
        literals; non-decimal formats reject those values.
        """

        DECIMAL = _IntegerEnumMember(value=str)
        HEX = _IntegerEnumMember(value=format_integer_hex)
        OCTAL = _IntegerEnumMember(value=format_integer_octal)
        BINARY = _IntegerEnumMember(value=format_integer_binary)

        def __call__(self, value: int, /) -> str:
            """Format an integer."""
            formatter: Callable[[int], str] = self.value
            return formatter(value)

    class NumericLiteralSuffixes(enum.Enum):
        """Numeric literal suffix options."""

        NONE = enum.auto()

    class NumericSeparators(enum.Enum):
        """Numeric separator options."""

        NONE = enum.auto()

    class NumericStyles(enum.Enum):
        """Numeric literal style options."""

        OVERLOADED = enum.auto()

    class StringFormats(enum.Enum):
        """String format options."""

        DOUBLE = enum.auto()

    class TrailingCommas(enum.Enum):
        """Trailing comma options."""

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
        SAFE = enum.auto()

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

    class StatementTerminatorStyles(enum.Enum):
        """Statement terminator options."""

        SEMICOLON = enum.auto()

    statement_terminator_styles = StatementTerminatorStyles

    class CallStyles(enum.Enum):
        """FSharp call style options."""

        POSITIONAL = PositionalCallStyle(
            arg_separator=", ", parenthesize_each_arg=False
        )
        CURRIED = CommandCallStyle(
            arg_separator=" ",
        )

    call_styles = CallStyles

    class Modifiers(enum.Enum):
        """C++/Java/C#-style declaration modifiers: this language has none."""

    modifiers = Modifiers

    class HeterogeneousStrategies(enum.Enum):
        """Heterogeneous-scalar strategy options — this language only
        supports raising.
        """

        ERROR = NO_HETEROGENEOUS_BEHAVIOR

    heterogeneous_strategies = HeterogeneousStrategies

    class BoolFormats(enum.Enum):
        """Empty: this language has no alternative boolean formats."""

    bool_formats = BoolFormats

    class VersionFormats(enum.Enum):
        """Version options for F#."""

        V8 = enum.auto()

    version_formats = VersionFormats

    class JsonTypes(JsonType):
        """JSON value type options for F#."""

        SYSTEM_TEXT_JSON_NODE = "JsonNode"
        """``System.Text.Json.Nodes.JsonNode``, the built-in .NET JSON
        document object model.
        """

    json_types = JsonTypes

    module_name_case: ClassVar[IdentifierCase] = IdentifierCase.PASCAL

    modifier_combinations: ClassVar[tuple[ModifierCombination, ...]] = ()
    identifier_cases: ClassVar[tuple[IdentifierCase, ...]] = (
        IdentifierCase.CAMEL,
        IdentifierCase.PASCAL,
    )
    supported_ref_cases: ClassVar[frozenset[IdentifierCase]] = (
        NON_KEBAB_REF_CASES
    )

    def validate_spec_for_data(self, data: Value, /) -> None:
        """Validate F#-specific data / format combinations.

        Under ``json_type`` only dict keys that are strings can be
        represented as JSON object keys, so a non-string dict key is
        rejected up-front.
        """
        if self.dict_format is type(self.dict_format).ANONYMOUS_RECORD:
            if self._json_type_active:
                msg = "F# anonymous records cannot be combined with json_type"
                raise UnrepresentableInputError(msg)
            _validate_fsharp_anonymous_record(
                data=data, reserved_fields=self.reserved_variable_identifiers
            )
        if self._json_type_active:
            self._validate_json_value_keys(data)

    def _validate_json_value_keys(self, data: Value, /) -> None:
        """Reject non-string object keys for ``JsonNode`` output."""
        match data:
            case dict():
                for key, value in data.items():
                    if not isinstance(key, str):
                        msg = (
                            "F# json_type can only represent dict keys "
                            f"as JSON object strings, not {type(key).__name__}"
                        )
                        raise UnrepresentableInputError(msg)
                    self._validate_json_value_keys(value)
            case list() | set():
                for item in data:
                    self._validate_json_value_keys(item)
            case _:
                return

    validate_call_arg = default_validate_call_arg

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_call_statement(self) -> Callable[[str], str]:
        """Explicitly discard the result of an unbound call."""
        return _fsharp_discard_call

    wrap_calls_with_declarations = default_wrap_calls_with_declarations

    def wrap_in_file(
        self,
        *,
        content: str,
        context: FileWrapperContext,
    ) -> str:
        """Wrap an F# let declaration in a module."""
        if context.has_existing_bindings:
            scoped_content = textwrap.indent(text=content, prefix=self.indent)
            content = (
                f"{context.line_prefix}do\n{scoped_content}\n"
                f"{context.line_prefix}{self.indent}()"
            )
        body_preamble = tuple(
            textwrap.indent(text=entry, prefix=context.line_prefix)
            for entry in context.body_preamble
        )
        content = prepend_body_preamble(
            content=content,
            body_preamble=body_preamble,
        )
        return f"module {self.module_name}\n\n" + content

    def wrap_combined_in_file(
        self,
        *,
        declaration: str,
        assignment: str,
        context: FileWrapperContext,
    ) -> str:
        """Wrap F# declaration + assignment in separate private
        functions.
        """
        body_preamble = tuple(
            textwrap.indent(text=entry, prefix=context.line_prefix)
            for entry in context.body_preamble
        )
        if len(context.bound_variable_names) > 0:
            assignment = f"{declaration}\n{assignment}"
        decl_indented = textwrap.indent(text=declaration, prefix=self.indent)
        assign_indented = textwrap.indent(text=assignment, prefix=self.indent)
        preamble = "\n".join((*body_preamble, ""))
        camel_name = IdentifierCase.CAMEL.convert(name=self.module_name)
        body = f"module {self.module_name}\n\n" + preamble
        body += (
            f"{context.line_prefix}let private _{camel_name}Declaration () =\n"
            + decl_indented
            + f"\n{context.line_prefix}{self.indent}ignore my_data\n\n"
            + context.line_prefix
            + f"let private _{camel_name}Assignment () =\n"
            + assign_indented
            + f"\n{context.line_prefix}{self.indent}ignore my_data"
        )
        return body

    date_format: DateFormats = DateFormats.FSHARP
    datetime_format: DatetimeFormats = DatetimeFormats.FSHARP
    bytes_format: BytesFormats = BytesFormats.HEX
    sequence_format: SequenceFormats = SequenceFormats.LIST
    set_format: SetFormats = SetFormats.SET
    variable_type_hints: VariableTypeHints = VariableTypeHints.NEVER
    comment_format: CommentFormats = CommentFormats.DOUBLE_SLASH
    declaration_style: DeclarationStyles = DeclarationStyles.LET
    dict_entry_style: DictEntryStyles = DictEntryStyles.DEFAULT
    dict_format: DictFormats = DictFormats.DEFAULT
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
    trailing_comma: TrailingCommas = TrailingCommas.NO
    statement_terminator_style: StatementTerminatorStyles = (
        StatementTerminatorStyles.SEMICOLON
    )
    call_style: CallStyles = CallStyles.POSITIONAL
    heterogeneous_strategy: HeterogeneousStrategies = (
        HeterogeneousStrategies.ERROR
    )
    json_type: JsonTypes | None = None
    # Keep in sync with the `--langversion:` flag passed to the FSharp
    # linter in `.github/workflows/lint.yml`.
    language_version: VersionFormats = VersionFormats.V8
    indent: str = "    "
    type_name: str = "Val"
    constructor_prefix: str = "F"

    indent_closing_delimiter: ClassVar[bool] = False
    element_separator: ClassVar[str] = "; "
    skip_null_dict_values: ClassVar[bool] = False
    supports_collection_comments: ClassVar[bool] = True
    supports_scalar_before_comments: ClassVar[bool] = False
    supports_scalar_inline_comments: ClassVar[bool] = False
    statement_terminator: ClassVar[str] = ""
    static_preamble: ClassVar[Sequence[str]] = ()
    static_body_preamble: ClassVar[Sequence[str]] = ()
    special_float_preamble: ClassVar[tuple[str, ...]] = ()

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_string(self) -> Callable[[str], str]:
        """Format a string value as a quoted literal."""
        return format_string_backslash_nul_octal

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def data_dependent_preamble(self) -> Callable[[Value], tuple[str, ...]]:
        """Return data-dependent preamble lines."""
        return no_data_preamble

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def heterogeneous_behavior(self) -> HeterogeneousBehavior:
        """Return the heterogeneous-behavior config.

        ``json_type`` relaxes scalar-type checks unconditionally because
        ``JsonObject`` / ``JsonArray`` accept heterogeneous ``JsonNode``
        children by construction.
        """
        if self._json_type_active:
            return dataclasses.replace(
                NO_HETEROGENEOUS_BEHAVIOR,
                skip_scalar_checks=True,
            )
        if self.dict_format is type(self.dict_format).ANONYMOUS_RECORD:
            return dataclasses.replace(
                NO_HETEROGENEOUS_BEHAVIOR,
                compute_record_shapes=_fsharp_anonymous_record_shapes,
                render_record_literal=partial(
                    _fsharp_anonymous_record_literal,
                    empty_sequence_type=self.sequence_format.name.lower(),
                ),
            )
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
        if isinstance(self.call_style.value, CommandCallStyle):
            return _fsharp_curried_call_stub
        return _fsharp_call_stub

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_call_arg(self) -> Callable[[Value, str], str]:
        """Callable that rewrites a formatted direct call argument.

        Curried calls parenthesize each argument so that constructor
        applications are not parsed as additional arguments to the outer
        call.  Under ``json_type`` every argument is wrapped as a
        ``JsonNode`` (via ``JsonValue.Create`` and an explicit ``:>
        JsonNode`` widening cast) so the underlying stub receives a
        JSON value.
        """
        if self._json_type_active:
            return _format_fsharp_json_call_arg
        if self.dict_format is type(self.dict_format).ANONYMOUS_RECORD:
            return passthrough_sequence_entry
        entry_formatter = self._entry_formatter
        if isinstance(self.call_style.value, CommandCallStyle):

            @beartype
            def _curried_arg(original: Value, formatted: str, /) -> str:
                """Tag the value and parenthesize the curried argument."""
                tagged = entry_formatter(original, formatted)
                return _fsharp_format_call_arg(original, tagged)

            return _curried_arg
        return entry_formatter

    format_call_preamble_stub = default_format_call_stub

    @beartype
    def group_call_expression(self, expression: str, /) -> str:
        """Keep grouped expressions inside the binding's indentation."""
        body = textwrap.indent(text=expression.strip(), prefix=self.indent)
        return f"(\n{body}\n)"

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_call_target(self) -> Callable[[Sequence[str]], str]:
        """Quote future reserved words in each call-target component."""
        return _fsharp_call_target

    format_call_ref_identifier = default_format_call_ref_identifier

    format_call_arg_ref_identifier = default_format_call_arg_ref_identifier

    format_call_arg_ref_identifier_consumable = (
        default_format_call_arg_ref_identifier_consumable
    )

    def format_nested_ref_identifier(
        self, identifier: str, value: Value | None, /
    ) -> str:
        """Embed native arrays in Val and give JSON nodes fresh
        parents.
        """
        if self._json_type_active:
            return _JsonNodeReference(
                object=f"(if isNull {identifier} then null "
                f"else ({identifier}).DeepClone())"
            )
        if self.sequence_format is type(
            self.sequence_format
        ).ARRAY and isinstance(value, list):
            return self.format_sequence_entry(value, identifier)
        return identifier

    consumable_ref_value_inhibits_consuming_form = (
        default_consumable_ref_value_inhibits_consuming_form
    )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def _entry_formatter(self) -> Callable[[Value, str], str]:
        """Shared entry formatter with the configured constructor
        prefix.
        """
        return _build_fsharp_entry_formatter(
            prefix=self.constructor_prefix,
            date_type=self.date_format.value.type_produced,
            datetime_type=self.datetime_format.value.type_produced,
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def _collection_entry_formatter(self) -> Callable[[Value, str], str]:
        """Box nested arrays as values while preserving array bindings."""
        if self.sequence_format is not type(self.sequence_format).ARRAY:
            return self._entry_formatter
        prefix = self.constructor_prefix
        base = self._entry_formatter

        @beartype
        def _format(original: Value, formatted: str, /) -> str:
            """Wrap array entries in the matching union constructor."""
            if isinstance(original, list):
                return f"{prefix}List ({formatted})"
            return base(original, formatted)

        return _format

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def _json_type_active(self) -> bool:
        """Whether F# should render through ``JsonNode``."""
        return self.json_type is not None

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def null_literal(self) -> str:
        """Literal representing ``None``."""
        if self._json_type_active:
            return "null"
        return f"{self.constructor_prefix}Null"

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def true_literal(self) -> str:
        """Literal representing ``True``."""
        if self._json_type_active:
            return "true"
        if self.dict_format is type(self.dict_format).ANONYMOUS_RECORD:
            return "true"
        return f"{self.constructor_prefix}Bool true"

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def false_literal(self) -> str:
        """Literal representing ``False``."""
        if self._json_type_active:
            return "false"
        if self.dict_format is type(self.dict_format).ANONYMOUS_RECORD:
            return "false"
        return f"{self.constructor_prefix}Bool false"

    @staticmethod
    @beartype
    def format_sequence_expression(expressions: Sequence[str], /) -> str:
        """Construct a native list of arbitrary result expressions."""
        return "[" + "; ".join(expressions) + "]"

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def sequence_format_config(self) -> SequenceFormatConfig:
        """Configuration for the chosen sequence format."""
        if self._json_type_active:
            return SequenceFormatConfig(
                length_is_part_of_type=False,
                sequence_open=fixed_open(open_str=_FSHARP_JSON_ARRAY_OPEN),
                close=_FSHARP_JSON_ARRAY_CLOSE,
                supports_heterogeneity=True,
                single_element_trailing_comma=False,
                single_element_template=None,
                supports_trailing_comma=False,
                empty_sequence=_FSHARP_JSON_EMPTY_ARRAY,
                preamble_lines=(),
                format_entry=_format_fsharp_json_entry,
                typed_opener_fallback=None,
                uses_typed_literal_for_scalars=False,
                requires_uniform_record_shapes=False,
                declared_type="JsonNode",
                narrowed_empty_form=None,
            )
        fmt = self.sequence_format.value
        if self.dict_format is type(self.dict_format).ANONYMOUS_RECORD:
            opener = (
                "[|"
                if self.sequence_format is type(self.sequence_format).ARRAY
                else "["
            )
            return dataclasses.replace(
                fmt,
                sequence_open=fixed_open(open_str=opener),
                supports_heterogeneity=False,
            )
        if self.sequence_format is type(self.sequence_format).ARRAY:
            return fmt
        return dataclasses.replace(
            fmt,
            sequence_open=fixed_open(
                open_str=f"{self.constructor_prefix}List [",
            ),
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def sequence_open(self) -> Callable[[list[Value]], str]:
        """Callable that returns the opening delimiter for a sequence."""
        return self.sequence_format_config.sequence_open

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def set_format_config(self) -> SetFormatConfig:
        """Configuration for the chosen set format."""
        if self._json_type_active:
            return SetFormatConfig(
                set_open=fixed_open(open_str=_FSHARP_JSON_ARRAY_OPEN),
                close=_FSHARP_JSON_ARRAY_CLOSE,
                empty_set=_FSHARP_JSON_EMPTY_ARRAY,
                preamble_lines=(),
                set_opener_template="",
                supports_heterogeneity=True,
                supports_trailing_comma=False,
            )
        return dataclasses.replace(
            self.set_format.value,
            set_open=fixed_open(
                open_str=f"{self.constructor_prefix}Set [",
            ),
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def dict_format_config(self) -> DictFormatConfig:
        """Configuration for dict formatting."""
        if self._json_type_active:
            return DictFormatConfig(
                dict_open=fixed_open(open_str=_FSHARP_JSON_OBJECT_OPEN),
                close=_FSHARP_JSON_OBJECT_CLOSE,
                format_entry=tuple_dict_entry(
                    format_value=_format_fsharp_json_entry,
                ),
                empty_dict=_FSHARP_JSON_EMPTY_OBJECT,
                preamble_lines=(),
                narrowed_open=None,
                supports_trailing_comma=False,
                narrowed_empty_form=None,
            )
        if self.dict_format is type(self.dict_format).ANONYMOUS_RECORD:
            return DictFormatConfig(
                dict_open=fixed_open(open_str="{|"),
                close="|}",
                format_entry=tuple_dict_entry(
                    format_value=passthrough_sequence_entry,
                ),
                empty_dict=None,
                preamble_lines=(),
                narrowed_open=None,
                supports_trailing_comma=False,
                narrowed_empty_form=None,
            )
        return DictFormatConfig(
            dict_open=fixed_open(
                open_str=f"{self.constructor_prefix}Map [",
            ),
            close="]",
            format_entry=tuple_dict_entry(
                format_value=self._collection_entry_formatter,
            ),
            empty_dict=None,
            preamble_lines=(),
            narrowed_open=None,
            supports_trailing_comma=True,
            narrowed_empty_form=None,
        )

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
        if self._json_type_active:
            return format_date_iso
        return self.date_format

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_datetime(self) -> Callable[[dt.datetime], str]:
        """Callable that formats a datetime as a string literal.

        Under ``json_type`` the EPOCH branch emits a bare ``int64``
        literal (e.g. ``1705320600L``) rather than the tagged ``FInt
        ...`` constructor used outside json mode: the ``Val``
        discriminated union does not exist under ``json_type``, and the
        entry / top-level formatter is responsible for wrapping the
        literal with ``JsonValue.Create`` so it becomes a ``JsonNode``.
        """
        base_formatter: Callable[[dt.datetime], str] = self.datetime_format
        if self._json_type_active:
            if self.datetime_format.value.type_produced is int:
                format_integer = self.format_integer

                @beartype
                def _format_json_epoch(value: dt.datetime, /) -> str:
                    """Return an epoch-seconds ``int64`` literal."""
                    formatted = format_datetime_epoch(value)
                    return format_integer(int(formatted))

                return _format_json_epoch
            return format_datetime_iso
        if self.dict_format is type(self.dict_format).ANONYMOUS_RECORD:
            if self.datetime_format is type(self.datetime_format).EPOCH:

                @beartype
                def _format_record_epoch(value: dt.datetime, /) -> str:
                    """Render epoch seconds in a native record."""
                    return self.format_integer(
                        int(format_datetime_epoch(value))
                    )

                return _format_record_epoch
            return base_formatter
        if self.datetime_format is type(self.datetime_format).EPOCH:
            return _build_fsharp_datetime_epoch(
                prefix=self.constructor_prefix,
            )
        return base_formatter

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_time(self) -> Callable[[dt.time], str]:
        """Callable that formats a time as a string literal."""
        if self._json_type_active:
            return format_time_iso
        return format_time_fsharp

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_float(self) -> Callable[[float], str]:
        """Callable that formats a float value as a literal."""
        return self.float_format

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_integer(self) -> Callable[[int], str]:
        """Callable that formats an int value as a literal.

        Under ``json_type`` integers carry an explicit F# suffix
        (``L`` for signed-64-bit, ``UL`` for values one beyond
        ``Int64.MaxValue`` up through ``UInt64.MaxValue``) so the
        ``JsonValue.Create`` overload set can resolve unambiguously to
        ``long`` / ``ulong``.  Negative values below ``Int64.MinValue``
        and positive values above ``UInt64.MaxValue`` have no
        ``JsonValue.Create`` overload and are rejected up-front rather
        than emitted as a literal F# would refuse to compile.
        """
        if self._json_type_active:
            base = self.integer_format

            @beartype
            def _format(value: int, /) -> str:
                """Return a json-mode integer literal."""
                rendered = base(value)
                if I64_MIN <= value <= I64_MAX:
                    return f"{rendered}L"
                if 0 <= value <= U64_MAX:
                    return f"{rendered}UL"
                msg = (
                    f"F# json_type cannot represent integer {value}: "
                    "JsonValue.Create has no overload for values outside "
                    "the Int64 / UInt64 ranges."
                )
                raise UnrepresentableIntegerError(msg)

            return _format

        @beartype
        def _native_integer(value: int, /) -> str:
            """Only decimal literals support F#'s ``bigint`` suffix."""
            if not I64_MIN <= value <= I64_MAX:
                if (
                    self.integer_format
                    is not type(self.integer_format).DECIMAL
                ):
                    msg = (
                        "F# bigint literals require decimal integer_format: "
                        f"cannot represent integer {value} in "
                        f"{self.integer_format.name.lower()} format."
                    )
                    raise UnrepresentableIntegerError(msg)
                return f"{self.integer_format(value)}I"
            rendered = self.integer_format(value)
            if self.dict_format is type(self.dict_format).ANONYMOUS_RECORD:
                return f"{rendered}L"
            return rendered

        return _native_integer

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_sequence_entry(self) -> Callable[[Value, str], str]:
        """Callable that formats one sequence entry."""
        if self._json_type_active:
            return _format_fsharp_json_entry
        if self.dict_format is type(self.dict_format).ANONYMOUS_RECORD:
            return passthrough_sequence_entry
        return self._collection_entry_formatter

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_set_entry(self) -> Callable[[Value, str], str]:
        """Callable that formats one set entry."""
        if self._json_type_active:
            return _format_fsharp_json_entry
        return self._collection_entry_formatter

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def comment_config(self) -> CommentConfig:
        """Configuration for the language's comment syntax."""
        return self.comment_format.value

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def ordered_map_format_config(self) -> OrderedMapFormatConfig:
        """Configuration for ordered-map formatting."""
        if self._json_type_active:
            return OrderedMapFormatConfig(
                ordered_map_open=fixed_open(
                    open_str=_FSHARP_JSON_OBJECT_OPEN,
                ),
                close=_FSHARP_JSON_OBJECT_CLOSE,
                preamble_lines=(),
            )
        return OrderedMapFormatConfig(
            ordered_map_open=fixed_open(
                open_str=f"{self.constructor_prefix}Map [",
            ),
            close="]",
            preamble_lines=(),
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_ordered_map_entry(self) -> Callable[[str, Value, str], str]:
        """Callable that formats one ordered-map entry."""
        if self._json_type_active:
            return tuple_dict_entry(format_value=_format_fsharp_json_entry)
        return tuple_dict_entry(
            format_value=self._collection_entry_formatter,
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def _sequence_declared_type(self) -> str:
        """Resolved declared type for sequence values."""
        return self.sequence_format.value.declared_type.replace(
            "Val", self.type_name
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_variable_declaration(
        self,
    ) -> Callable[[str, str, Value, frozenset[enum.Enum]], str]:
        """Callable that formats a new variable declaration."""
        keyword = "let"
        if self.declaration_style.value.supports_redefinition:
            keyword = "let mutable"
        if self._json_type_active:
            return declaration_formatter_ignoring_modifiers(
                formatter=_build_fsharp_json_declaration_inner(
                    keyword=keyword,
                ),
            )
        if self.dict_format is type(self.dict_format).ANONYMOUS_RECORD:
            return self.declaration_style.value.formatter
        return declaration_formatter_ignoring_modifiers(
            formatter=_build_fsharp_declaration(
                template=(
                    f"{keyword} {{name}}: {{declared_type}} = {{wrapped}}"
                ),
                sequence_declared_type=self._sequence_declared_type,
                scalar_declared_type=self.type_name,
                entry_formatter=self._entry_formatter,
            ),
        )

    assignment_declares_binding = declares_binding
    reference_assignment_declares_binding = assignment_declares_binding
    call_assignment_declares_binding = True

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_variable_assignment(
        self,
    ) -> Callable[[str, str, Value], str]:
        """Callable that formats an assignment to an existing variable."""
        if self._json_type_active:
            return _format_fsharp_json_assignment
        if self.dict_format is type(self.dict_format).ANONYMOUS_RECORD:
            return variable_formatter(template="let {name} = {value}")
        return _build_fsharp_declaration(
            template="let {name}: {declared_type} = {wrapped}",
            sequence_declared_type=self._sequence_declared_type,
            scalar_declared_type=self.type_name,
            entry_formatter=self._entry_formatter,
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_call_variable_declaration(
        self,
    ) -> Callable[[str, str, Value, frozenset[enum.Enum]], str]:
        """Callable that formats a declaration binding a call expression.

        The literal-binding declaration adds a leading ``name: Val``
        type annotation and wraps the value in a tagged-enum
        constructor (``FInt``, ``FStr``, …) derived from the bound
        value's runtime type; a call expression has no such tag, so
        both the annotation and the constructor wrapper are omitted and
        F# infers the call's return type instead.
        """
        return self.declaration_style.value.formatter

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_call_variable_assignment(
        self,
    ) -> Callable[[str, str, Value], str]:
        """Callable that formats an assignment binding a call expression.

        The literal-binding assignment injects a ``: Val`` annotation
        and a tagged-enum constructor derived from the bound value's
        runtime type; a call expression has no such tag, so both are
        omitted and F# infers the return type.  Mirrors
        :attr:`format_variable_assignment`, which always emits a plain
        ``let`` (never ``let mutable``) regardless of
        ``declaration_style``: an F# rebinding shadows with ``let``, so
        the ``mutable`` keyword would be spurious here.
        """
        return variable_formatter(template="let {name} = {value}")

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def scalar_preamble(self) -> dict[type[object], tuple[str, ...]]:
        """Per-instance scalar preamble."""
        return {}

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def scalar_body_preamble(self) -> dict[type[object], tuple[str, ...]]:
        """Per-instance scalar body preamble with type declarations."""
        p = self.constructor_prefix
        header = f"type {self.type_name} ="
        f_str = f"    | {p}Str of string"
        sequence_type = (
            "array"
            if self.sequence_format is type(self.sequence_format).ARRAY
            else "list"
        )
        if self.date_format.value.type_produced is dt.date:
            effective_header = (header, f"    | {p}Date of System.DateOnly")
        else:
            effective_header = (header, f_str)
        if self.datetime_format.value.type_produced is int:
            effective_header_2 = (header, f"    | {p}Int of int64")
        elif self.datetime_format.value.type_produced is dt.datetime:
            effective_header_2 = (
                header,
                f"    | {p}Datetime of System.DateTime",
            )
        else:
            effective_header_2 = (header, f_str)
        return freeze_scalar_preamble(
            lines={
                type(None): (header, f"    | {p}Null"),
                bool: (header, f"    | {p}Bool of bool"),
                int: (header, f"    | {p}Int of int64"),
                float: (header, f"    | {p}Float of float"),
                str: (header, f_str),
                bytes: (header, f_str),
                list: (
                    header,
                    f"    | {p}List of {self.type_name} {sequence_type}",
                ),
                dict: (
                    header,
                    f"    | {p}Map of (string * {self.type_name}) list",
                ),
                OrderedMap: (
                    header,
                    f"    | {p}Map of (string * {self.type_name}) list",
                ),
                set: (header, f"    | {p}Set of {self.type_name} list"),
                dt.date: (effective_header),
                dt.time: (header, f_str),
                dt.datetime: (effective_header_2),
            }
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def compute_body_preamble(
        self,
    ) -> Callable[[frozenset[type[object]], Value], tuple[str, ...]]:
        """Compute body-preamble lines from the scalar map.

        Under ``json_type`` the file always ``open``s the
        ``System.Text.Json.Nodes`` types inside the module body so
        the ``JsonObject`` / ``JsonArray`` / ``JsonValue`` constructors
        resolve; the F# ``module`` declaration must be the first
        non-blank line, which rules out the file-level preamble that
        other languages use for an equivalent import.

        Adds a separate ``FBigInt`` variant when the
        data contains an integer outside signed 64-bit range.
        """
        if self._json_type_active:

            @beartype
            def _json_body_preamble(
                _types: frozenset[type[object]], _data: Value, /
            ) -> tuple[str, ...]:
                """Return the JsonNode ``open`` directive."""
                return (_FSHARP_JSON_USING,)

            return _json_body_preamble
        if self.dict_format is type(self.dict_format).ANONYMOUS_RECORD:
            return body_preamble_from_scalars(
                scalar_body_preamble={}, format_lines=tuple
            )
        static_compute = body_preamble_from_scalars(
            scalar_body_preamble=self.scalar_body_preamble,
            format_lines=tuple,
        )
        p = self.constructor_prefix
        header = f"type {self.type_name} ="
        bigint_override = {
            **self.scalar_body_preamble,
            int: (
                header,
                f"    | {p}Int of int64",
                f"    | {p}BigInt of bigint",
            ),
        }
        bigint_compute = body_preamble_from_scalars(
            scalar_body_preamble=bigint_override,
            format_lines=tuple,
        )

        @beartype
        def _compute(
            types: frozenset[type[object]], data: Value, /
        ) -> tuple[str, ...]:
            """Return body preamble, preferring ``bigint`` when needed."""
            if data_has_out_of_range_int(data=data):
                return bigint_compute(types, data)
            return static_compute(types, data)

        return _compute

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def call_style_config(self) -> CallStyle:
        """Configuration for the chosen call style."""
        config: CallStyle = self.call_style.value
        return config
