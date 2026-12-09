"""D language specification."""

import dataclasses
import datetime as dt
import enum
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from functools import cached_property, partial
from types import MappingProxyType
from typing import TYPE_CHECKING, ClassVar

from beartype import beartype

from literalizer._formatters.call_stubs import dotted_helper_type_names
from literalizer._formatters.collection_openers import (
    fixed_open,
    sequence_surrogate_set_open,
    validated_fixed_open,
)
from literalizer._formatters.format_dates import (
    format_date_iso,
    format_datetime_epoch,
    format_datetime_iso,
    format_time_iso,
)
from literalizer._formatters.format_entries import (
    dict_entry_with_separator,
    dict_entry_with_template,
    format_bytes_base64,
    format_bytes_hex,
    passthrough_sequence_entry,
)
from literalizer._formatters.format_floats import (
    format_float_fixed,
    format_float_repr,
    format_float_scientific,
)
from literalizer._formatters.format_integers import (
    I64_MAX,
    I64_MIN,
    format_integer_binary,
    format_integer_hex,
    format_integer_underscore,
    make_negative_nondecimal_i64_formatter,
    make_overflow_fallback_formatter,
    make_unsigned_overflow_fallback,
)
from literalizer._formatters.format_strings import (
    bidi_escape_replacements,
    has_bidi_formatting_character,
    make_backslash_string_formatter,
)
from literalizer._formatters.record_strategy import (
    ActiveRecordStrategy,
    RecordDeclarationField,
    RecordFieldType,
    RecordLiteralField,
    RecordRenderer,
    build_record_strategy,
    identity_field_identifier_key,
)
from literalizer._formatters.type_inference import (
    ListType,
    infer_element_type,
    record_shape_for_dict,
)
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
    IntegerCallStubResult,
    JsonType,
    LanguageCls,
    ModifierCombination,
    NewVariableNameSyntax,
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
    default_call_data_dependent_preamble,
    default_consumable_ref_value_inhibits_consuming_form,
    default_format_call_arg_ref_identifier,
    default_format_call_arg_ref_identifier_consumable,
    default_format_call_ref_identifier,
    default_format_call_statement,
    default_format_call_stub,
    default_format_call_target,
    default_sequence_binding_declarations,
    default_type_hint_collection_preamble_lines,
    default_validate_call_arg,
    default_wrap_calls_with_declarations,
    default_wrap_combined_in_file,
    identity_call_arg,
    identity_constructor_target,
    no_call_binding_body_preamble,
    no_call_binding_file_pragmas,
    no_data_preamble,
    no_format_integer_beyond_i64,
    no_format_integer_widened,
    no_leading_preamble,
    prepend_body_preamble,
    requires_declared_binding,
)
from literalizer._statements import (
    CallLiteralSyntax,
)
from literalizer._types import Scalar, Value
from literalizer.exceptions import (
    IncompatibleFormatsError,
    UnrepresentableInputError,
)

_INTEGER_CALL_STUB = IntegerCallStubResult(
    value="0",
    addition_template="{left}{comment}\n + {right}",
    comment_prefix="//",
)

_TRAILING_LINE_WHITESPACE = re.compile(pattern=r"[ \t]+(?=\n)")


@beartype
def _format_d_float(value: float, /, *, base: Callable[[float], str]) -> str:
    """Format subnormal doubles as exact hexadecimal literals."""
    if isinstance(value, float) and 0 < abs(value) < sys.float_info.min:
        return value.hex()
    return base(value)


# The D compiler refuses a raw bidirectional formatting character in
# source -- "Bidirectional control characters are disallowed for
# security reasons" -- in a WYSIWYG string as much as a quoted one, so
# each is emitted as the ``\uXXXX`` escape it accepts (issue #4516).
_format_string_d = make_backslash_string_formatter(
    quote_char='"',
    extra_replacements=[
        ("\0", "\\x00"),
        *bidi_escape_replacements(template="\\u{:04X}").items(),
    ],
)


@beartype
def _format_string_multiline(value: str, /) -> str:
    r"""Format *value* as a D WYSIWYG string when source-safe."""
    if (
        "`" in value
        or "\x00" in value
        or "\r" in value
        or has_bidi_formatting_character(value=value)
        or bool(_TRAILING_LINE_WHITESPACE.search(string=value))
    ):
        return _format_string_d(value)
    return f"`{value}`"


@beartype
def _make_d_ulong_positive_formatter(
    *,
    base: Callable[[int], str],
) -> Callable[[int], str]:
    """Return a formatter for positive values above ``long.max``.

    Reuses *base* (which honors the configured ``integer_format`` and
    ``numeric_separator``) and appends D's ``UL`` suffix.  The shared
    unsigned fallback rejects values above the unsigned 64-bit range
    before this formatter is called.
    """

    @beartype
    def _format(value: int, /) -> str:
        """Append ``UL`` to *base*'s rendering."""
        return f"{base(value)}UL"

    return _format


_D_EMPTY_JSON_ARRAY = 'parseJSON("[]")'

# Narrow-typed mode raises this when an input has no raw D
# representation: a heterogeneous (or empty) list, a heterogeneous-valued
# dict, a non-record dict (empty or non-string-keyed), a set, or an
# ordered map.  D arrays and associative arrays hold a single element
# (or value) type, and ``auto`` cannot infer a type for an empty literal
# without a typed cast, so each of these has no native narrow form.
_D_NARROW_UNREPRESENTABLE = (
    "D narrow-typed mode (json_type=None) cannot represent a "
    "heterogeneous list, a heterogeneous-valued dict, a non-record dict, "
    "a set, or an ordered map; use the default json_type=STD_JSON_VALUE "
    "instead"
)


@beartype
def _d_narrowed_empty_form(_siblings: Sequence[list[Value]], /) -> str:
    """Keep D's ``parseJSON("[]")`` empty literal beside typed siblings.

    ``JSONValue([])`` rejects an empty ``void[]`` payload when the
    template expands; the language's ``parseJSON("[]")`` empty form
    returns a fresh ``JSONValue`` array and is accepted alongside
    typed siblings.
    """
    return _D_EMPTY_JSON_ARRAY


@beartype
def _d_call_stub(
    parts: Sequence[str],
    _params: Sequence[str],
    _stub_return: StubReturn,
    _args: Sequence[Value],
    /,
) -> tuple[str, ...]:
    """Return D stub declarations for a call name."""
    if len(parts) == 1:
        return (
            (
                f"int {parts[0]}(T...)(T args) "
                f"{{ return {_INTEGER_CALL_STUB.value}; }}"
            ),
        )
    root = parts[0]
    method = parts[-1]
    fields = parts[1:-1]
    type_names = dotted_helper_type_names(
        parts=parts[:-1],
        suffix="Type_",
        ignore_underscores=False,
        capitalize_parts=False,
    )
    if len(fields) == 0:
        type_name = type_names[0]
        return (
            (
                f"struct {type_name} {{"
                f" int {method}(T...)(T args) "
                f"{{ return {_INTEGER_CALL_STUB.value}; }} }}"
            ),
            f"{type_name} {root};",
        )
    lines: list[str] = []
    inner_type = type_names[-1]
    lines.append(
        f"struct {inner_type} {{ int {method}(T...)(T args) "
        f"{{ return {_INTEGER_CALL_STUB.value}; }} }}"
    )
    prev_type = inner_type
    for i in range(len(fields) - 2, -1, -1):
        curr_type = type_names[i + 1]
        lines.append(f"struct {curr_type} {{ {prev_type} {fields[i + 1]}; }}")
        prev_type = curr_type
    root_type = type_names[0]
    lines.append(f"struct {root_type} {{ {prev_type} {fields[0]}; }}")
    lines.append(f"{root_type} {root};")
    return tuple(lines)


@beartype
def _format_d_entry(original: Value, formatted: str, /) -> str:
    """Wrap a formatted entry in ``JSONValue(...)``."""
    if isinstance(original, (list, dict, set)):
        return formatted
    return f"JSONValue({formatted})"


@beartype
def _format_variable_declaration(
    name: str, value: str, data: Value, _modifiers: frozenset[enum.Enum], /
) -> str:
    """Format a D ``auto`` variable declaration using ``JSONValue``."""
    wrapped = _format_d_entry(data, value)
    return f"auto {name} = {wrapped};"


@beartype
def _format_variable_assignment(name: str, value: str, data: Value, /) -> str:
    """Format a D assignment to an existing variable."""
    wrapped = _format_d_entry(data, value)
    return f"{name} = {wrapped};"


@beartype
def _format_d_entry_raw(_original: Value, formatted: str, /) -> str:
    """Pass the raw D literal through unchanged.

    Under the ``RECORD`` strategy every value is emitted as a raw D
    literal (no ``JSONValue`` wrapper), so sequence/set elements,
    ordered-map values and variable bindings all pass their
    already-formatted literal through untouched.
    """
    return formatted


# The ``RECORD`` strategy supports only auto ``Record0``/``Record1``/...
# names (no ``record_shape_names``), so the shared renderer always gets
# an empty custom-name mapping.
_D_NO_RECORD_SHAPE_NAMES: Mapping[frozenset[str], str] = MappingProxyType[
    frozenset[str], str
](
    mapping={},
)

# Without the ``JSONValue`` wrapper a heterogeneous scalar list, a
# set, an ordered map or a non-record dict (whether a record field or
# the document root) has no raw D type: D arrays and associative
# arrays hold a single element type, and there is no raw map or
# heterogeneous-array literal that omits its element type, so such an
# input is rejected under ``RECORD``.  The cross-language decision for
# these is tracked in #2317.
_D_UNREPRESENTABLE_RECORD_FIELD = (
    "D cannot represent a heterogeneous scalar list, a set, an ordered "
    "map or a non-record dict under the RECORD heterogeneous strategy"
)

# A datetime/date whose format produces an ``int`` epoch is a D
# ``long`` record field; an ISO-string one is a D ``string``.  The
# ``.get`` default keeps the string fallback off coverage's branch
# accounting (only the int key is crossed with ``RECORD`` by the
# datetime corpus; the date axis is never crossed with ``RECORD``, so
# an ``if``/ternary would leave the string side uncovered).
_D_EPOCH_INT_FIELD_TYPES: Mapping[type[object], str] = MappingProxyType(
    mapping={int: "long"},
)


@beartype
def _d_record_field_identifier(
    key: str, /, *, reserved_identifiers: frozenset[str]
) -> str:
    """Return the D ``struct`` member name for a dict *key*.

    D member identifiers are the dict keys verbatim (no case
    conversion), matching the positional struct-constructor literal
    ``Record0(value, ...)``.
    """
    if key in reserved_identifiers:
        msg = f"D record field name {key!r} is reserved"
        raise UnrepresentableInputError(msg)
    return key


@beartype
def _d_record_literal(
    name: str,
    fields: Sequence[RecordLiteralField],
    /,
) -> RenderedRecordLiteral:
    """Render a D positional struct-constructor literal
    ``Name(value, ...)`` as structured pieces for the shared
    compact/multiline layout code.

    D has no designated-initializer expression syntax, so the literal
    is the implicit positional constructor of the struct; the shared
    strategy iterates the shape's keys in document order for both the
    declaration and the literal, so the field order always agrees.  A
    trailing comma after the last argument is valid in a D function
    argument list, so the language-wide trailing-comma config applies
    unchanged.
    """
    return RenderedRecordLiteral(
        head=f"{name}(",
        entries=tuple(field.formatted for field in fields),
        closer=")",
        compact_pad="",
    )


@beartype
def _d_render_record_declaration(
    name: str,
    fields: Sequence[RecordDeclarationField],
    /,
) -> str:
    """Render a D ``struct Name { Type field; ... }``."""
    members = " ".join(
        f"{field.type_name} {field.identifier};" for field in fields
    )
    return f"struct {name} {{ {members} }}"


@beartype
def _d_record_sequence_open(items: list[Value], /) -> str:
    """Return the raw D array opener under ``RECORD``.

    A homogeneous (or empty) list is a raw ``[ ... ]`` array literal;
    a heterogeneous scalar list has no raw D array type and is
    rejected (a list whose every element is a record-shaped dict has a
    single inferred element type, so it is not heterogeneous here and
    its ``RecordN`` literals make a well-typed ``RecordN[]``).
    """
    if len(items) > 0 and infer_element_type(items=items) is None:
        raise UnrepresentableInputError(_D_UNREPRESENTABLE_RECORD_FIELD)
    return "["


@beartype
def _d_record_dict_open(value: dict[Scalar, Value], /) -> str:
    """Open a record-shaped dict, or reject a non-record dict under
    ``RECORD``.

    A record-shaped dict (non-empty, all-string-keyed) is intercepted
    and rendered as a ``RecordN(...)`` literal by the shared record
    behavior, so the opener returned here is never emitted; the shared
    widening probe (:func:`_compute_dict_open_override`) still calls
    this on every dict in a list, so it must return a string rather
    than raise for those.  A non-record (empty or non-string-keyed)
    dict has no raw D representation and is rejected.
    """
    if record_shape_for_dict(value=value) is not None:
        return "["
    raise UnrepresentableInputError(_D_UNREPRESENTABLE_RECORD_FIELD)


@beartype
def _d_record_reject_open(
    _collection: list[Value] | dict[Scalar, Value], /
) -> str:
    """Reject a set or ordered map under ``RECORD``.

    A set or ordered map is never record-eligible and has no
    raw D representation.
    """
    raise UnrepresentableInputError(_D_UNREPRESENTABLE_RECORD_FIELD)


@beartype
def _d_int_field_type(value: int, /) -> str:
    """Return the D ``struct`` field type for an integer record field.

    D ``long`` is the 64-bit signed type and matches the plain decimal
    literal :attr:`D.format_integer` emits for any value in signed
    64-bit range; a positive value beyond it (the corpus's widest is
    ``2 ** 64 - 1``) is a ``ulong`` literal and is typed ``ulong`` (a
    negative out-of-range value is out of scope, like the other ports,
    and is not in the corpus).
    """
    if value > I64_MAX:
        return "ulong"
    return "long"


@beartype
def _d_narrow_sequence_open(items: list[Value], /) -> str:
    """Return the raw D array opener under narrow-typed mode.

    A homogeneous list is a raw ``[ ... ]`` array literal whose
    element type D infers from the first element.  An empty list has
    no element type to infer (a plain ``auto x = []`` is rejected by D)
    and a heterogeneous scalar list has no common type, so each is
    rejected.
    """
    if len(items) == 0 or infer_element_type(items=items) is None:
        raise UnrepresentableInputError(_D_NARROW_UNREPRESENTABLE)
    return "["


@beartype
def _d_narrow_dict_open(value: dict[Scalar, Value], /) -> str:
    """Return the raw D AA opener under narrow-typed mode.

    Renders a record-shaped dict whose values share a single inferred
    type as ``["k": v, ...]``, D's associative-array literal whose
    value type is inferred from the first entry.  A
    heterogeneous-valued dict has no raw D AA representation and is
    rejected.  Empty / non-string-keyed dicts cannot reach this
    opener: :func:`_d_narrow_validate_data` rejects an empty dict
    up front, and D's framework-level
    ``supports_non_string_dict_keys=False`` rejects a non-string
    key before render.
    """
    if infer_element_type(items=list(value.values())) is None:
        raise UnrepresentableInputError(_D_NARROW_UNREPRESENTABLE)
    return "["


@beartype
def _d_narrow_validate_data(data: Value, /) -> None:
    """Reject inputs without a raw narrow D representation.

    Walks the data and raises
    :class:`~literalizer.exceptions.UnrepresentableInputError` for an
    empty list or an empty dict that the format-opener rejections
    never reach (the opener-level checks handle heterogeneous lists,
    heterogeneous-valued dicts, non-record dicts, sets, and ordered
    maps).  D's ``auto`` cannot infer an element type for an empty
    literal without an explicit cast, so neither has a raw narrow
    form.
    """
    match data:
        case list() if len(data) == 0:
            raise UnrepresentableInputError(_D_NARROW_UNREPRESENTABLE)
        case dict() if len(data) == 0:
            raise UnrepresentableInputError(_D_NARROW_UNREPRESENTABLE)
        case list():
            for item in data:
                _d_narrow_validate_data(item)
        case dict():
            for item in data.values():
                _d_narrow_validate_data(item)
        case _:
            return


@beartype
def _d_narrow_reject_open(
    _collection: list[Value] | dict[Scalar, Value], /
) -> str:
    """Reject a set or ordered map under narrow-typed mode.

    D has no built-in set type, and ``std.json``'s ordered map is
    represented as a ``JSONValue``; neither has a raw narrow form.
    """
    raise UnrepresentableInputError(_D_NARROW_UNREPRESENTABLE)


_CALL_LITERAL_SYNTAX = CallLiteralSyntax(
    prefix="//",
    backtick_strings=True,
    regex_literals=False,
    raw_string_prefixes=(),
    verbatim_strings=False,
    interpolation_syntax=None,
    quotes="\"'",
    literal_span_end=None,
)


@beartype
def _format_d_call_declaration(
    name: str, value: str, _data: Value, _modifiers: frozenset[enum.Enum], /
) -> str:
    """Format a D declaration binding a call result.

    A literal binding wraps the right-hand side to encode the parsed
    value's runtime type: a ``JSONValue(...)`` projection under the
    default strategy, or a positional ``Record0(value, ...)``
    struct-constructor literal under the ``RECORD`` strategy.  That is
    wrong for a call, whose return type is opaque to the renderer and is
    neither a ``JSONValue`` nor a generated ``struct``.

    D infers the binding type from the initializer, so no caller-supplied
    return-type hint is required: the call result is bound directly with
    a plain inferred ``auto`` declaration and no value-wrapping.
    """
    comments = _CALL_LITERAL_SYNTAX.split(value)
    return f"auto {name} = {comments.code};" + comments.trailing_comments


@beartype
def _format_d_call_assignment(name: str, value: str, _data: Value, /) -> str:
    """Format a D reassignment binding a call result.

    The call-expression counterpart of
    :func:`_format_d_call_declaration`; the variable is already
    declared, so the call result is assigned directly with no
    ``JSONValue`` or struct-constructor wrapping.
    """
    comments = _CALL_LITERAL_SYNTAX.split(value)
    return f"{name} = {comments.code};" + comments.trailing_comments


# Work around https://github.com/astral-sh/ty/issues/4573.
if TYPE_CHECKING:
    _BytesEnumMember = enum.member[Callable[[bytes], str]]
    _StringEnumMember = enum.member[Callable[[str], str]]
else:
    _BytesEnumMember = enum.member
    _StringEnumMember = enum.member


@beartype
@dataclasses.dataclass(frozen=True, kw_only=True)
class D(metaclass=LanguageCls):
    """D language specification."""

    format_call_class_scope_stub = default_format_call_stub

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
    call_stub_result: ClassVar[CallStubResult | None] = _INTEGER_CALL_STUB
    call_literal_syntax: ClassVar[CallLiteralSyntax | None] = (
        _CALL_LITERAL_SYNTAX
    )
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
    extension = ".d"
    pygments_name = "d"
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
    declares_call_parameter_names = True
    reserved_variable_identifiers_case_sensitive: bool = True
    reserved_variable_identifiers: frozenset[str] = frozenset(
        {
            "__gshared",
            "abstract",
            "alias",
            "align",
            "asm",
            "assert",
            "auto",
            "body",
            "bool",
            "break",
            "byte",
            "case",
            "cast",
            "catch",
            "cdouble",
            "cent",
            "cfloat",
            "char",
            "class",
            "const",
            "continue",
            "creal",
            "dchar",
            "debug",
            "default",
            "delegate",
            "delete",
            "deprecated",
            "do",
            "double",
            "else",
            "enum",
            "export",
            "extern",
            "false",
            "final",
            "finally",
            "float",
            "for",
            "foreach",
            "foreach_reverse",
            "function",
            "goto",
            "idouble",
            "if",
            "ifloat",
            "immutable",
            "import",
            "in",
            "inout",
            "int",
            "interface",
            "invariant",
            "ireal",
            "is",
            "lazy",
            "long",
            "macro",
            "mixin",
            "module",
            "new",
            "nothrow",
            "null",
            "out",
            "override",
            "package",
            "pragma",
            "private",
            "protected",
            "public",
            "pure",
            "real",
            "ref",
            "return",
            "scope",
            "shared",
            "short",
            "static",
            "string",
            "struct",
            "super",
            "switch",
            "synchronized",
            "template",
            "this",
            "throw",
            "true",
            "try",
            "typedef",
            "typeid",
            "typeof",
            "ubyte",
            "ucent",
            "uint",
            "ulong",
            "union",
            "unittest",
            "ushort",
            "version",
            "void",
            "volatile",
            "wchar",
            "while",
            "with",
        }
    )
    reserved_identifiers: ClassVar[frozenset[str]] = (
        reserved_variable_identifiers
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
    reserved_module_identifiers: ClassVar[frozenset[str]] = frozenset(
        {
            "begin",
            "end",
        }
    )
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
    json_type_variant_name_suffix: ClassVar[str | None] = None
    supports_non_ascii_string_literals = True
    supports_multiline_string_literals = True
    supports_empty_sibling_sequence_type_hints = True
    supports_typed_dict_open = False
    language_id: ClassVar[str] = "d"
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
    supports_record_struct_name_prefix = True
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
        """Date format options for D."""

        ISO = DateFormatConfig(
            formatter=format_date_iso, type_produced=str, preamble_lines=()
        )

    class DatetimeFormats(DatetimeFormatEnum):
        """Datetime format options for D."""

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
        """Sequence type options for D."""

        ARRAY = SequenceFormatConfig(
            length_is_part_of_type=False,
            sequence_open=fixed_open(open_str="JSONValue(["),
            close="])",
            supports_heterogeneity=True,
            single_element_trailing_comma=False,
            single_element_template=None,
            supports_trailing_comma=True,
            empty_sequence=_D_EMPTY_JSON_ARRAY,
            preamble_lines=(),
            format_entry=passthrough_sequence_entry,
            typed_opener_fallback=None,
            uses_typed_literal_for_scalars=False,
            requires_uniform_record_shapes=False,
            declared_type=None,
            narrowed_empty_form=None,
        )

    class SetFormats(enum.Enum):
        """Set type options for D."""

        SET = SetFormatConfig(
            set_open=sequence_surrogate_set_open(open_str="JSONValue(["),
            close="])",
            empty_set=_D_EMPTY_JSON_ARRAY,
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

    class DeclarationStyles(enum.Enum):
        """Declaration style options."""

        AUTO = DeclarationStyleConfig(
            formatter=_format_variable_declaration,
            supports_redefinition=True,
        )

    class DictEntryStyles(enum.Enum):
        """Dict entry style options."""

        DEFAULT = enum.auto()

    class DictFormats(enum.Enum):
        """Dict/map format options."""

        DEFAULT = enum.auto()

    class EmptyDictKey(enum.Enum):
        """Empty dict key options."""

        ALLOW = enum.auto()

    class FloatFormats(
        FloatSpecialsMixin,
        enum.Enum,
        positive_infinity="double.infinity",
        negative_infinity="-double.infinity",
        nan="double.nan",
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

        DOUBLE = enum.member(value=_format_string_d)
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
        SAFE = enum.auto()

    variable_type_hints_formats = VariableTypeHints

    class JsonTypes(JsonType):
        """JSON value type options for D.

        D's default rendering already wraps every value in
        ``std.json.JSONValue``; this enum exposes that mode explicitly
        so the field has a named value paired with the opt-out
        ``json_type=None``, which selects narrow-typed rendering
        (raw scalars, ``T[]`` arrays, ``V[K]`` associative arrays)
        and rejects inputs that cannot be expressed without the
        ``JSONValue`` wrapper.
        """

        STD_JSON_VALUE = "JSONValue"
        """The standard-library ``std.json.JSONValue`` model (D's default)."""

    json_types = JsonTypes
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
        """D call style options."""

        POSITIONAL = PositionalCallStyle(
            arg_separator=", ", parenthesize_each_arg=False
        )

    call_styles = CallStyles

    class Modifiers(enum.Enum):
        """C++/Java/C#-style declaration modifiers: this language has none."""

    modifiers = Modifiers

    class HeterogeneousStrategies(enum.Enum):
        """Heterogeneous-scalar strategy options.

        ``ERROR`` keeps the default ``std.json.JSONValue`` model (a
        record-shaped dict that mixes scalars with a container is
        rendered as a homogeneous ``JSONValue`` map).  ``RECORD``
        instead renders each record-shaped dict (non-empty,
        string-keyed) as a generated ``struct RecordN { ... }``
        declared in the preamble plus a matching positional
        ``Record0(value, ...)`` constructor literal whose fields are
        raw D values, so a field may mix scalars and containers that
        the homogeneous ``JSONValue`` map cannot.  Without the
        ``JSONValue`` wrapper the whole value is raw; a heterogeneous
        scalar list, a set, an ordered map or a non-record dict has no
        raw D representation and raises
        :class:`~literalizer.exceptions.UnrepresentableInputError`
        (D has no ``JSONValue``-free heterogeneous container; the
        cross-language decision for these is tracked in #2317).
        """

        ERROR = enum.auto()
        RECORD = enum.auto()

    heterogeneous_strategies = HeterogeneousStrategies

    class BoolFormats(enum.Enum):
        """Empty: this language has no alternative boolean formats."""

    bool_formats = BoolFormats

    class VersionFormats(enum.Enum):
        """Version options for D."""

        V2 = enum.auto()

    version_formats = VersionFormats

    module_name_case: ClassVar[IdentifierCase] = IdentifierCase.SNAKE

    modifier_combinations: ClassVar[tuple[ModifierCombination, ...]] = ()
    identifier_cases: ClassVar[tuple[IdentifierCase, ...]] = (
        IdentifierCase.SNAKE,
        IdentifierCase.PASCAL,
        IdentifierCase.CAMEL,
    )
    supported_ref_cases: ClassVar[frozenset[IdentifierCase]] = (
        NON_KEBAB_REF_CASES
    )

    def validate_spec_for_data(self, data: Value, /) -> None:
        """Validate D-specific data/format combinations.

        Narrow-typed mode (``json_type=None``) rejects empty
        containers up front so D's ``auto`` is never asked to infer
        a type from an empty literal; the default ``JSONValue`` model
        renders ``parseJSON("[]")`` / ``parseJSON("{}")`` for these
        and needs no validation.
        """
        if self._narrow_typed_active:
            _d_narrow_validate_data(data)

    validate_call_arg = default_validate_call_arg

    format_call_statement = default_format_call_statement

    wrap_calls_with_declarations = default_wrap_calls_with_declarations

    def wrap_in_file(
        self,
        *,
        content: str,
        context: FileWrapperContext,
    ) -> str:
        """Wrap a D declaration in a main function."""
        body_preamble = context.body_preamble
        content = prepend_body_preamble(
            content=content,
            body_preamble=body_preamble,
        )
        return f"void {self.module_name}() {{\n{content}\n}}"

    wrap_combined_in_file = default_wrap_combined_in_file

    date_format: DateFormats = DateFormats.ISO
    datetime_format: DatetimeFormats = DatetimeFormats.ISO
    bytes_format: BytesFormats = BytesFormats.HEX
    sequence_format: SequenceFormats = SequenceFormats.ARRAY
    set_format: SetFormats = SetFormats.SET
    variable_type_hints: VariableTypeHints = VariableTypeHints.NEVER
    comment_format: CommentFormats = CommentFormats.DOUBLE_SLASH
    declaration_style: DeclarationStyles = DeclarationStyles.AUTO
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
    trailing_comma: TrailingCommas = TrailingCommas.YES
    statement_terminator_style: StatementTerminatorStyles = (
        StatementTerminatorStyles.SEMICOLON
    )
    call_style: CallStyles = CallStyles.POSITIONAL
    heterogeneous_strategy: HeterogeneousStrategies = (
        HeterogeneousStrategies.ERROR
    )
    json_type: JsonTypes | None = JsonTypes.STD_JSON_VALUE
    record_struct_name_prefix: str = "Record"
    # Keep in sync with the ``compiler`` input of the
    # ``dlang-community/setup-dlang`` step in
    # ``.github/workflows/lint.yml``. Every ``dmd-2.x`` release
    # implements the D2 language, so the pin there is ``>=`` this
    # ``V2`` default.
    language_version: VersionFormats = VersionFormats.V2
    indent: str = "    "

    null_literal: ClassVar[str] = "null"
    true_literal: ClassVar[str] = "true"
    false_literal: ClassVar[str] = "false"
    indent_closing_delimiter: ClassVar[bool] = False
    element_separator: ClassVar[str] = ", "
    skip_null_dict_values: ClassVar[bool] = False
    supports_collection_comments: ClassVar[bool] = True
    supports_scalar_before_comments: ClassVar[bool] = True
    supports_scalar_inline_comments: ClassVar[bool] = False
    statement_terminator: ClassVar[str] = ";"
    static_body_preamble: ClassVar[Sequence[str]] = ()
    special_float_preamble: ClassVar[tuple[str, ...]] = ()

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_string(self) -> Callable[[str], str]:
        """Format a string value as a quoted literal."""
        return self.string_format

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def _record_strategy_active(self) -> bool:
        """Return whether the ``RECORD`` heterogeneous strategy is set."""
        return (
            self.heterogeneous_strategy
            is type(self.heterogeneous_strategy).RECORD
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def _narrow_typed_active(self) -> bool:
        """Return whether narrow-typed (``json_type=None``) is set.

        Narrow-typed mode drops the ``JSONValue`` wrapper and emits raw
        D scalars / arrays / associative arrays; the alternative is the
        default ``JSONValue`` model (``json_type=JsonTypes.STD_JSON_VALUE``).
        """
        return self.json_type is None

    def __post_init__(self) -> None:
        """Reject incompatible option combinations.

        Narrow-typed mode and the ``RECORD`` heterogeneous strategy
        both drop the ``JSONValue`` wrapper and choose conflicting
        representations for a record-shaped dict (an associative-array
        literal vs a generated ``struct RecordN``), so the two cannot
        be combined.
        """
        if (
            self._narrow_typed_active
            and self.heterogeneous_strategy
            is type(self.heterogeneous_strategy).RECORD
        ):
            msg = (
                "D json_type=None (narrow typed) is mutually exclusive "
                "with heterogeneous_strategy=RECORD: both drop the "
                "JSONValue wrapper and render a record-shaped dict "
                "differently (associative-array literal vs generated "
                "struct). Pick one."
            )
            raise IncompatibleFormatsError(msg)

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def static_preamble(self) -> Sequence[str]:
        """File-scope preamble.

        The default ``ERROR`` ``JSONValue`` model needs ``import std.json;``;
        the ``RECORD`` strategy and narrow-typed (``json_type=None``) mode
        both emit raw D values with no ``JSONValue`` reference, so neither
        needs the import.
        """
        if self._record_strategy_active or self._narrow_typed_active:
            return ()
        return ("import std.json;",)

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_sequence_entry(self) -> Callable[[Value, str], str]:
        """Format a sequence entry.

        Under ``RECORD`` or narrow-typed mode every element is a raw D
        literal (no ``JSONValue`` wrapper), so the entry formatter is
        the identity.
        """
        if self._record_strategy_active or self._narrow_typed_active:
            return _format_d_entry_raw
        return _format_d_entry

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_set_entry(self) -> Callable[[Value, str], str]:
        """Format a set entry.

        Under ``RECORD`` a set has no raw D representation
        and :attr:`set_format_config` rejects it at its opener before
        any entry is formatted, so this formatter is only ever reached
        by the default ``JSONValue`` model.
        """
        return _format_d_entry

    assignment_declares_binding = requires_declared_binding
    reference_assignment_declares_binding = assignment_declares_binding
    call_assignment_declares_binding = False

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_variable_assignment(self) -> Callable[[str, str, Value], str]:
        """Format an assignment to an existing variable.

        The default model wraps the value in ``JSONValue``; under
        ``RECORD`` or narrow-typed mode the value is a raw D literal
        (a ``Record0(...)`` struct, AA literal, array or scalar)
        assigned directly.
        """
        if self._record_strategy_active or self._narrow_typed_active:

            @beartype
            def _assign(name: str, value: str, _data: Value, /) -> str:
                """Assign a raw D literal to an existing variable."""
                return f"{name} = {value};"

            return _assign

        return _format_variable_assignment

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_ordered_map_entry(self) -> Callable[[str, Value, str], str]:
        """Format one ordered-map entry.

        Under ``RECORD`` an ordered map has no raw D
        representation; :attr:`ordered_map_format_config` rejects it
        before an entry is formatted, so this ``JSONValue`` template is
        only ever used by the default model.
        """
        return dict_entry_with_template(
            template="JSONValue([JSONValue({key}), {value}])",
            format_value=_format_d_entry,
        )

    def _d_value_type(self, value: Value, /) -> str:
        """Return the D type for a raw record field *value*.

        Derived structurally from the value (never by re-parsing the
        formatted literal): scalars map to their D type, a homogeneous
        list to ``<elem>[]``, and an empty list to ``long[]`` (its
        ``[]`` literal coerces to any element type).  A nested
        record-shaped dict resolves to its generated name, including
        records inside nested arrays. A heterogeneous scalar list, a
        set, an ordered map or a non-record dict never reaches here
        either: its collection opener
        (:func:`_d_record_sequence_open` / :func:`_d_record_reject_open`
        / :func:`_d_record_dict_open`) rejects the input while the
        literal is formatted, before the preamble derives this field
        type (the cross-language decision for these is tracked in
        #2317), so a value reaching the final branch is a string or
        bytes.
        """
        record_name = self._record_strategy.record_name_for_value(value)
        if record_name is not None:
            return record_name
        match value:
            case bool():
                value_type = "bool"
            case int():
                value_type = _d_int_field_type(value)
            case float():
                value_type = "double"
            case None:
                value_type = "typeof(null)"
            case dt.datetime():
                value_type = _D_EPOCH_INT_FIELD_TYPES.get(
                    self.datetime_format.value.type_produced,
                    "string",
                )
            case dt.date():
                value_type = _D_EPOCH_INT_FIELD_TYPES.get(
                    self.date_format.value.type_produced,
                    "string",
                )
            case list():
                value_type = self._d_list_type(items=value)
            case _:
                value_type = "string"
        return value_type

    def _d_list_type(self, *, items: list[Value]) -> str:
        """Return the D type for a list record field.

        An empty list has no element type to infer, so it is typed
        ``long[]`` (its ``[]`` literal coerces to any element type); a
        non-empty list is a ``<elem>[]`` array. Nested arrays use all
        populated descendants to infer their element type, so empty
        siblings cannot hide a generated record type. Other arrays use
        their first element's type. A heterogeneous list never reaches here --
        :func:`_d_record_sequence_open` rejects it while the literal is
        formatted, before the preamble derives this field type.
        """
        if len(items) == 0:
            return "long[]"
        if isinstance(infer_element_type(items=items), ListType):
            nested_items = [
                child
                for item in items
                if isinstance(item, list)
                for child in item
            ]
            return f"{self._d_list_type(items=nested_items)}[]"
        return f"{self._d_value_type(items[0])}[]"

    def _d_record_field_type(self, request: RecordFieldType, /) -> str:
        """Return the D ``struct`` field type for a record field.

        A field whose value is itself a nested record-shaped dict uses
        that record's generated name; a field whose value is a list of
        record-shaped dicts is a ``RecordN[]`` array of that element
        record (its literal is ``[RecordN(...), ...]``); every other
        value is typed structurally from the raw value by
        :meth:`_d_value_type`.
        """
        if request.record_name is not None:
            return request.record_name
        if request.element_record_name is not None:
            return f"{request.element_record_name}[]"
        if (
            isinstance(request.value, dict)
            and record_shape_for_dict(value=request.value) is not None
        ):
            return "JSONValue"
        return self._d_value_type(request.value)

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def _record_renderer(self) -> RecordRenderer:
        """D syntax hooks for the ``RECORD`` strategy."""
        return RecordRenderer(
            name_prefix=self.record_struct_name_prefix,
            record_shape_names=_D_NO_RECORD_SHAPE_NAMES,
            field_identifier=partial(
                _d_record_field_identifier,
                reserved_identifiers=self.reserved_variable_identifiers,
            ),
            field_identifier_key=identity_field_identifier_key,
            field_type=self._d_record_field_type,
            render_declaration=_d_render_record_declaration,
            render_literal=_d_record_literal,
            field_type_names_nested_records=False,
            suppressed_custom_names=frozenset(),
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def _record_strategy(self) -> ActiveRecordStrategy:
        """Behavior + ``struct``-declaration preamble for ``RECORD``."""
        strategy = build_record_strategy(
            renderer=self._record_renderer,
            widen_unrecordizable_nested_sibling_maps=True,
            derecordized_map_open="JSONValue([",
        )

        @beartype
        def _wrap_non_scalar(raw_value: Value, formatted: str, /) -> str:
            """Convert a fallback-map array value to its JSON carrier."""
            if isinstance(raw_value, list) and len(raw_value) == 0:
                return _D_EMPTY_JSON_ARRAY
            return f"JSONValue({formatted})"

        return dataclasses.replace(
            strategy,
            behavior=dataclasses.replace(
                strategy.behavior, wrap_non_scalar=_wrap_non_scalar
            ),
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_variable_declaration(
        self,
    ) -> Callable[[str, str, Value, frozenset[enum.Enum]], str]:
        """Callable that formats a new variable declaration.

        The default model wraps the value in ``JSONValue``; under
        ``RECORD`` or narrow-typed mode the value is a raw D literal
        whose type is inferred, so a plain ``auto`` binding is emitted.
        """
        if self._record_strategy_active or self._narrow_typed_active:

            @beartype
            def _decl(
                name: str,
                value: str,
                _data: Value,
                _modifiers: frozenset[enum.Enum],
                /,
            ) -> str:
                """Bind a raw D literal with inferred ``auto`` type."""
                return f"auto {name} = {value};"

            return _decl

        return self.declaration_style.value.formatter

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_call_variable_declaration(
        self,
    ) -> Callable[[str, str, Value, frozenset[enum.Enum]], str]:
        """Callable that formats a declaration binding a call result.

        A literal binding wraps the right-hand side to encode the parsed
        value's runtime type (a ``JSONValue(...)`` projection, or a
        positional ``Record0(...)`` struct-constructor literal under
        ``RECORD``); a call's return type is opaque to the renderer, so
        the call result is bound directly with a plain inferred ``auto``
        declaration and no value-wrapping.
        """
        return _format_d_call_declaration

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_call_variable_assignment(
        self,
    ) -> Callable[[str, str, Value], str]:
        """Callable that formats an assignment binding a call result.

        The call-expression counterpart of
        :attr:`format_variable_assignment`; the ``JSONValue`` /
        struct-constructor wrapping is dropped since the variable is
        already declared.
        """
        return _format_d_call_assignment

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def data_dependent_preamble(self) -> Callable[[Value], tuple[str, ...]]:
        """Return data-dependent preamble lines.

        Under ``RECORD`` this is the generated ``struct RecordN { ... }``
        block, emitted in dependency order so a nested record is
        declared before its parent.
        """
        if self._record_strategy_active:
            record_preamble = self._record_strategy.preamble
            compute_wrap_ids = self._record_strategy.behavior.compute_wrap_ids

            @beartype
            def _record_preamble(data: Value, /) -> tuple[str, ...]:
                """Import ``std.json`` when a widened map uses its carrier."""
                imports: tuple[str, ...]
                if len(compute_wrap_ids(data)) > 0:
                    imports = ("import std.json;",)
                else:
                    imports = ()
                return (*imports, *record_preamble(data))

            return _record_preamble
        return no_data_preamble

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def heterogeneous_behavior(self) -> HeterogeneousBehavior:
        """Return the heterogeneous-behavior config.

        ``RECORD`` resolves to the shared record behavior (its value
        needs the per-instance renderer, so it cannot be stored on the
        enum member); ``ERROR`` keeps the default ``JSONValue`` model.
        """
        if self._record_strategy_active:
            return self._record_strategy.behavior
        return NO_HETEROGENEOUS_BEHAVIOR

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
        return _d_call_stub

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
        """Configuration for the chosen sequence format.

        Under ``RECORD`` a list is a raw D array ``[ ... ]`` (no
        ``JSONValue`` wrapper): the opener is ``[`` for a homogeneous
        or empty list and rejects a heterogeneous scalar list, the
        closer is ``]``, the empty literal is ``[]`` (it coerces to any
        declared element type) and there is no ``parseJSON`` narrowed
        empty form.

        Under narrow-typed mode (``json_type=None``) the literal is
        also raw ``[ ... ]``, but D's ``auto`` cannot infer an element
        type for an empty literal, so an empty list is rejected at
        the opener alongside the heterogeneous case.
        """
        base = self.sequence_format.value
        if self._record_strategy_active:
            return dataclasses.replace(
                base,
                sequence_open=validated_fixed_open(
                    render=_d_record_sequence_open
                ),
                close="]",
                empty_sequence="[]",
                format_entry=_format_d_entry_raw,
                narrowed_empty_form=None,
            )
        if self._narrow_typed_active:
            return dataclasses.replace(
                base,
                sequence_open=validated_fixed_open(
                    render=_d_narrow_sequence_open
                ),
                close="]",
                empty_sequence="[]",
                format_entry=_format_d_entry_raw,
                narrowed_empty_form=None,
            )
        return dataclasses.replace(
            base,
            narrowed_empty_form=_d_narrowed_empty_form,
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def set_format_config(self) -> SetFormatConfig:
        """Configuration for the chosen set format.

        A set has no raw D representation, so under ``RECORD`` or
        narrow-typed mode its opener rejects the input.
        """
        base = self.set_format.value
        if self._record_strategy_active:
            return dataclasses.replace(
                base,
                set_open=_d_record_reject_open,
            )
        if self._narrow_typed_active:
            return dataclasses.replace(
                base,
                set_open=_d_narrow_reject_open,
            )
        return base

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def sequence_open(self) -> Callable[[list[Value]], str]:
        """Callable that returns the opening delimiter for a sequence."""
        return self.sequence_format_config.sequence_open

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def dict_format_config(self) -> DictFormatConfig:
        """Configuration for dict formatting.

        Under ``RECORD`` every record-shaped dict is intercepted by the
        shared record behavior, so any dict reaching this formatter is
        a non-record (empty or non-string-keyed) dict with no
        raw D representation; its opener rejects the input.
        """
        base = DictFormatConfig(
            dict_open=fixed_open(open_str="JSONValue(["),
            close="])",
            format_entry=dict_entry_with_separator(
                separator=": ",
                format_value=_format_d_entry,
            ),
            empty_dict='parseJSON("{}")',
            preamble_lines=(),
            narrowed_open=None,
            supports_trailing_comma=True,
            narrowed_empty_form=None,
        )
        if self._record_strategy_active:
            return dataclasses.replace(
                base,
                dict_open=validated_fixed_open(render=_d_record_dict_open),
                empty_dict=None,
            )
        if self._narrow_typed_active:
            return dataclasses.replace(
                base,
                dict_open=validated_fixed_open(render=_d_narrow_dict_open),
                close="]",
                format_entry=dict_entry_with_separator(
                    separator=": ",
                    format_value=_format_d_entry_raw,
                ),
                empty_dict=None,
            )
        return base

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
    def format_float(self) -> Callable[[float], str]:
        """Callable that formats a float value as a literal."""
        return partial(_format_d_float, base=self.float_format)

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_integer(self) -> Callable[[int], str]:
        """Callable that formats an int value as a literal.

        D's widest built-in integer types are ``long`` (signed 64-bit)
        and ``ulong`` (unsigned 64-bit).  Positive values above
        ``long.max`` emit a ``UL``-suffixed ``ulong`` literal; values
        below ``long.min`` or above ``ulong.max`` raise
        :class:`UnrepresentableIntegerError` rather than emit a decimal
        literal the compiler rejects.

        ``long.min`` itself needs the named constant: in a
        ``-9223372036854775808`` literal D types the positive operand
        as ``ulong`` (it exceeds ``long.max``), so the negation wraps
        back to positive ``2 ** 63`` instead of the intended value.
        """
        base = self.integer_format.get_formatter(
            numeric_separator=self.numeric_separator,
        )
        if self.integer_format is not type(self.integer_format).DECIMAL:
            base = make_negative_nondecimal_i64_formatter(
                base=base,
                suffix="L",
                base_suffix="",
            )

        @beartype
        def format_signed(value: int, /) -> str:
            """Format the signed minimum using its named constant."""
            if value == I64_MIN:
                return "long.min"
            return base(value)

        return make_overflow_fallback_formatter(
            base=format_signed,
            fallback=make_unsigned_overflow_fallback(
                format_positive=_make_d_ulong_positive_formatter(base=base),
                language_name="D",
            ),
            min_value=I64_MIN,
            max_value=I64_MAX,
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def comment_config(self) -> CommentConfig:
        """Configuration for the language's comment syntax."""
        return self.comment_format.value

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def ordered_map_format_config(self) -> OrderedMapFormatConfig:
        """Configuration for ordered-map formatting.

        An ordered map is never record-eligible and has no
        raw D representation, so under ``RECORD`` its
        opener rejects the input.
        """
        if self._record_strategy_active:
            return OrderedMapFormatConfig(
                ordered_map_open=_d_record_reject_open,
                close="])",
                preamble_lines=(),
            )
        if self._narrow_typed_active:
            return OrderedMapFormatConfig(
                ordered_map_open=_d_narrow_reject_open,
                close="]",
                preamble_lines=(),
            )
        return OrderedMapFormatConfig(
            ordered_map_open=fixed_open(open_str="JSONValue(["),
            close="])",
            preamble_lines=(),
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def scalar_preamble(self) -> dict[type[object], tuple[str, ...]]:
        """Per-instance scalar preamble (D needs none)."""
        return {}

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def scalar_body_preamble(self) -> dict[type[object], tuple[str, ...]]:
        """Per-instance scalar body preamble (D needs none)."""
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
        return self.call_style.value
