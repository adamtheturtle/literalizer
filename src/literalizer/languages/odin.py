"""Odin language specification."""

import dataclasses
import datetime as dt
import enum
import functools
import json
import math
import re
from collections.abc import Callable, Mapping, Sequence
from functools import cached_property
from types import MappingProxyType
from typing import TYPE_CHECKING, ClassVar

from beartype import beartype

from literalizer._formatters.call_stubs import dotted_helper_type_names
from literalizer._formatters.collection_openers import (
    fixed_open,
    make_element_to_type,
    make_type_to_opener,
)
from literalizer._formatters.format_dates import (
    datetime_epoch_seconds,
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
    variable_declaration_formatter,
    variable_formatter,
)
from literalizer._formatters.format_factories import set_format_factory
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
    format_integer_octal,
    format_integer_underscore,
    make_overflow_fallback_formatter,
    make_unsigned_overflow_fallback,
)
from literalizer._formatters.format_json_value import to_jsonable
from literalizer._formatters.format_strings import (
    make_backslash_string_formatter,
)
from literalizer._formatters.record_strategy import (
    RecordDeclarationField,
    RecordFieldType,
    RecordLiteralField,
    RecordRenderer,
    RecordStrategy,
    build_record_strategy,
    identity_field_identifier_key,
)
from literalizer._json_native_document import (
    register_json_native_document_fast,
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
    no_validate_call_arg,
    prepend_body_preamble,
    requires_declared_binding,
)
from literalizer._statements import CallLiteralSyntax
from literalizer._types import OrderedMap, Scalar, Value
from literalizer.exceptions import (
    IncompatibleFormatsError,
    UnrepresentableInputError,
    UnrepresentableIntegerError,
    UnrepresentableSpecialFloatError,
)

_NULL_OBJECT_STUB = NullableObjectCallStubResult(
    type_name="any",
    value="nil",
    conditional_template=(
        "({call} != {null} ?\n"
        "{call} \\\n"
        "{inner_comment}\n"
        ": {null}){trailing_comment}"
    ),
    comment_prefix="//",
)

_BYTE_ORDER_MARK = "\ufeff"

# Odin rejects a byte order mark anywhere in a source file, including
# inside a string literal, and spells the escape with four hex digits
# (issue #3920).
_format_string_odin = make_backslash_string_formatter(
    quote_char='"',
    extra_replacements=[("\0", "\\x00"), (_BYTE_ORDER_MARK, "\\ufeff")],
)


@beartype
def _format_set_entry(_original: Value, item: str, /) -> str:
    """Format an Odin set entry as a map entry with empty struct value.

    Example: ``"apple"`` → ``"apple" = {}``.
    """
    return f"{item} = {{}}"


@beartype
def _apply_odin_nil_safe_declaration(
    *,
    name: str,
    value: str,
    data: Value,
    modifiers: frozenset[enum.Enum],
    base_formatter: Callable[[str, str, Value, frozenset[enum.Enum]], str],
) -> str:
    """Format an Odin variable declaration, guarding top-level ``nil``."""
    if data is None:
        return f"{name}: any = {value}"
    return base_formatter(name, value, data, modifiers)


@beartype
def _nil_safe_declaration(
    *,
    base_formatter: Callable[[str, str, Value, frozenset[enum.Enum]], str],
) -> Callable[[str, str, Value, frozenset[enum.Enum]], str]:
    """Wrap *base_formatter* so top-level ``nil`` gets a typed form.

    Odin cannot infer a type from ``nil`` alone, so
    ``my_data := nil`` fails to compile.  Emit
    ``{name}: any = nil`` when the value is ``None``.
    """

    @beartype
    def _format(
        name: str, value: str, data: Value, modifiers: frozenset[enum.Enum], /
    ) -> str:
        """Delegate to module-level implementation."""
        return _apply_odin_nil_safe_declaration(
            name=name,
            value=value,
            data=data,
            modifiers=modifiers,
            base_formatter=base_formatter,
        )

    return _format


@beartype
def _odin_call_preamble_stub(
    parts: Sequence[str],
    _params: Sequence[str],
    _stub_return: StubReturn,
    _args: Sequence[Value],
    /,
) -> tuple[str, ...]:
    """Return file-scope Odin stub declarations for a call name.

    Emits only type and helper-procedure definitions; the root variable
    initialisation is deferred to :func:`_odin_call_body_stub` so it
    lives inside ``main`` rather than at package scope, avoiding an Odin
    compiler crash on nested struct literals in global scope.
    """
    return_type = _NULL_OBJECT_STUB.type_name
    return_value = _NULL_OBJECT_STUB.value
    if len(parts) == 1:
        return (
            (
                f"{parts[0]} :: proc(args: ..any) ->"
                f" {return_type} {{ return {return_value} }}"
            ),
        )
    method = parts[-1]
    chain = parts[:-1]
    type_names = dotted_helper_type_names(
        parts=chain,
        suffix="Type_",
        ignore_underscores=False,
        capitalize_parts=False,
    )
    holder = chain[-1]
    holder_type = type_names[-1]
    helper_name = f"_{holder}_{method}_"
    lines: list[str] = [
        (
            f"{helper_name} :: proc(args: ..any) ->"
            f" {return_type} {{ return {return_value} }}"
        ),
        (
            f"{holder_type} :: struct {{ {method}:"
            f" proc(..any) -> {return_type} }}"
        ),
    ]
    prev_type = holder_type
    for i in range(len(chain) - 2, 0, -1):
        child = chain[i + 1]
        curr_type = type_names[i]
        lines.append(f"{curr_type} :: struct {{ {child}: {prev_type} }}")
        prev_type = curr_type
    root_type = type_names[0]
    if len(chain) > 1:
        lines.append(f"{root_type} :: struct {{ {chain[1]}: {prev_type} }}")
    return tuple(lines)


@beartype
def _odin_call_body_stub(
    parts: Sequence[str],
    _params: Sequence[str],
    _stub_return: StubReturn,
    _args: Sequence[Value],
    /,
) -> tuple[str, ...]:
    """Return body-scope Odin variable initialisation for a dotted call.

    For single-part calls the proc is declared at file scope and no local
    variable is needed.  For dotted calls the root variable is declared
    inside ``main`` to avoid the Odin compiler crash triggered by nested
    struct literals declared at global scope.
    """
    if len(parts) == 1:
        return ()
    root = parts[0]
    method = parts[-1]
    chain = parts[:-1]
    type_names = dotted_helper_type_names(
        parts=chain,
        suffix="Type_",
        ignore_underscores=False,
        capitalize_parts=False,
    )
    holder = chain[-1]
    holder_type = type_names[-1]
    helper_name = f"_{holder}_{method}_"
    root_type = type_names[0]
    init_expr = f"{holder_type}{{ {method} = {helper_name} }}"
    for i in range(len(chain) - 2, -1, -1):
        outer_type = type_names[i]
        inner_field = chain[i + 1]
        init_expr = f"{outer_type}{{ {inner_field} = {init_expr} }}"
    return (f"{root}: {root_type} = {init_expr}",)


# The ``RECORD`` strategy supports only auto ``Record0``/``Record1``/...
# names (no ``record_shape_names``, consistent with the other non-Rust
# ports), so the shared renderer always gets an empty custom-name
# mapping.
_ODIN_NO_RECORD_SHAPE_NAMES: Mapping[frozenset[str], str] = MappingProxyType[
    frozenset[str], str
](
    mapping={},
)


_ODIN_UNUSABLE_FIELD_KEYS: frozenset[str] = frozenset(
    {
        # The compiler also reads ``not_in`` without its underscore.
        "notin",
        # A field named after a builtin type shadows that type inside
        # the struct, so a sibling field declared with it does not
        # resolve (issue #4505).
        "any",
        "b16",
        "b32",
        "b64",
        "b8",
        "bool",
        "byte",
        "complex128",
        "complex32",
        "complex64",
        "cstring",
        "f16",
        "f32",
        "f64",
        "i128",
        "i16",
        "i32",
        "i64",
        "i8",
        "int",
        "quaternion128",
        "quaternion256",
        "quaternion64",
        "rawptr",
        "rune",
        "string",
        "u128",
        "u16",
        "u32",
        "u64",
        "u8",
        "uint",
        "uintptr",
    }
)
"""Field names Odin refuses beyond the keywords a variable cannot take."""


@beartype
def _odin_record_field_identifier(
    key: str, /, *, reserved_identifiers: frozenset[str]
) -> str:
    """Return the Odin ``struct`` member name for a dict *key*.

    Odin member identifiers are the dict keys verbatim (no case
    conversion), matching the ``Record0{ id = 1, ... }`` literal form.
    Odin has no escaped spelling for a keyword member, so a key that
    is one is refused (issue #3934), along with the builtin type names
    a member would shadow (issue #4505).
    """
    if key in reserved_identifiers | _ODIN_UNUSABLE_FIELD_KEYS:
        msg = f"Odin record field name {key!r} is reserved"
        raise UnrepresentableInputError(msg)
    return key


@beartype
def _odin_int_field_type(value: int, /) -> str:
    """Return the Odin ``struct`` field type for an integer record
    field.

    Odin's ``int`` is 64-bit on the targets the fixtures build for, so
    every value within the signed 64-bit range is ``int``.  The only
    out-of-range integer the record corpus carries is the unsigned
    64-bit maximum (``2**64 - 1``); it is typed ``u64`` so the
    decimal/hex/octal/binary literal -- every integer literal is a
    bare constant in Odin with no inherent type -- fits the declared
    field.  A value beyond unsigned 64-bit range is out of scope for
    the base
    ``RECORD`` port (Rust is imprecise here too) and is not reached by
    any record golden.
    """
    if not I64_MIN <= value <= I64_MAX:
        return "u64"
    return "int"


@beartype
def _odin_render_record_declaration(
    name: str,
    fields: Sequence[RecordDeclarationField],
    /,
) -> str:
    """Render an Odin ``Name :: struct { field: Type, ... }``.

    Emitted at package scope by the data-dependent preamble (each
    fixture is its own compilation unit, so file-scope ``struct``
    declarations never collide).  The matching record *literal* stays
    inside ``main`` via the normal value path, avoiding the Odin
    compiler crash on nested struct literals at global scope that
    :func:`_odin_call_preamble_stub` already works around.
    """
    members = ", ".join(
        f"{field.identifier}: {field.type_name}" for field in fields
    )
    return f"{name} :: struct {{ {members} }}"


@beartype
def _odin_record_literal(
    name: str,
    fields: Sequence[RecordLiteralField],
    /,
) -> RenderedRecordLiteral:
    """Render an Odin ``Name{ field = value, ... }`` struct literal as
    structured pieces for the shared compact/multiline layout code.

    A trailing comma after the last field is valid in an Odin compound
    literal, so the language-wide trailing-comma config applies
    unchanged in the multiline form.
    """
    return RenderedRecordLiteral(
        head=f"{name}{{",
        entries=tuple(
            f"{field.identifier} = {field.formatted}" for field in fields
        ),
        closer="}",
        compact_pad=" ",
    )


# Static preamble lines emitted under ``json_type=JSON_VALUE``.  The
# helper procedure normalizes ``json.parse_string`` (which returns a
# ``(Value, Error)`` pair and defaults ``parse_integers`` to ``false``)
# into a single-expression call returning a ``json.Value`` with
# integers parsed as ``Integer`` rather than ``Float``, so every
# declaration/assignment/call-argument site can render as a plain
# ``_json_parse(`...`)``.
_JSON_VALUE_STATIC_PREAMBLE: tuple[str, ...] = (
    "#+feature dynamic-literals",
    "package main",
    'import "core:encoding/json"',
    "_json_parse :: proc(s: string) -> json.Value {",
    "\tv, _ := json.parse_string(s, parse_integers=true)",
    "\treturn v",
    "}",
)


# Permissive format-config records used while ``json_type`` is active.  The
# framework still walks the data to compute a formatted ``value``, but
# that string is discarded by :func:`_format_odin_json_declaration` and
# friends in favor of a fresh ``_json_parse(`...`)`` call against the
# raw data.  These definitions only need to be permissive enough that
# the formatting pass does not error on heterogeneous data or nulls
# inside containers.
_JSON_VALUE_SEQUENCE_CONFIG = SequenceFormatConfig(
    length_is_part_of_type=False,
    sequence_open=fixed_open(open_str="["),
    close="]",
    supports_heterogeneity=True,
    single_element_trailing_comma=False,
    single_element_template=None,
    supports_trailing_comma=True,
    empty_sequence="[]",
    preamble_lines=(),
    format_entry=passthrough_sequence_entry,
    typed_opener_fallback=None,
    uses_typed_literal_for_scalars=False,
    requires_uniform_record_shapes=False,
    declared_type=None,
    narrowed_empty_form=None,
)

_JSON_VALUE_SET_CONFIG = SetFormatConfig(
    set_open=fixed_open(open_str="["),
    close="]",
    empty_set="[]",
    preamble_lines=(),
    set_opener_template="",
    supports_heterogeneity=True,
    supports_trailing_comma=True,
)

_JSON_VALUE_DICT_CONFIG = DictFormatConfig(
    dict_open=fixed_open(open_str="{"),
    close="}",
    format_entry=dict_entry_with_template(
        template="{key}: {value}",
        format_value=passthrough_sequence_entry,
    ),
    empty_dict="{}",
    preamble_lines=(),
    narrowed_open=None,
    supports_trailing_comma=True,
    narrowed_empty_form=None,
)

_JSON_VALUE_ORDERED_MAP_CONFIG = OrderedMapFormatConfig(
    ordered_map_open=fixed_open(open_str="{"),
    close="}",
    preamble_lines=(),
)


@beartype
def _format_odin_json_value(*, data: Value) -> str:
    """Serialize *data* as a single-line JSON expression.

    A byte order mark is written as its JSON escape rather than as the
    code point: Odin rejects the raw byte anywhere in a source file,
    and the raw string the text is carried in has no escapes of its
    own (issue #3920).
    """
    text = json.dumps(obj=to_jsonable(data=data), ensure_ascii=False)
    return text.replace(_BYTE_ORDER_MARK, "\\uFEFF")


@beartype
def _odin_parse_expression(*, data: Value) -> str:
    """Render an ``_json_parse`` call call.

    Odin's raw-string literal (backtick-delimited) carries the JSON
    text verbatim, including embedded double quotes and backslash
    escapes, without needing further escaping.  :func:`json.dumps`
    never produces a literal backtick, so the raw string is safe.
    """
    json_text = _format_odin_json_value(data=data)
    return f"_json_parse(`{json_text}`)"


@beartype
def _format_odin_json_declaration(
    name: str, _value: str, data: Value, _modifiers: frozenset[enum.Enum], /
) -> str:
    """Format a ``json.Value`` declaration backed by ``_json_parse``."""
    return f"{name} := {_odin_parse_expression(data=data)}"


@beartype
def _format_odin_json_assignment(
    name: str, _value: str, data: Value, /
) -> str:
    """Format a ``json.Value`` assignment backed by ``_json_parse``."""
    return f"{name} = {_odin_parse_expression(data=data)}"


@beartype
def _format_odin_json_call_arg(raw_value: Value, _formatted: str, /) -> str:
    """Format a direct call argument as a ``json.Value`` literal."""
    return _odin_parse_expression(data=raw_value)


# Work around https://github.com/astral-sh/ty/issues/4573.
if TYPE_CHECKING:
    _BytesEnumMember = enum.member[Callable[[bytes], str]]
else:
    _BytesEnumMember = enum.member


_CALL_LITERAL_SYNTAX = CallLiteralSyntax(
    prefix="//",
    quotes="\"'",
    regex_literals=False,
    backtick_strings=True,
    raw_string_prefixes=(),
    verbatim_strings=False,
    interpolation_syntax=None,
    literal_span_end=None,
)


@beartype
@dataclasses.dataclass(frozen=True, kw_only=True)
class Odin(metaclass=LanguageCls):
    """Odin language specification."""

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

    leading_preamble = no_leading_preamble
    extension = ".odin"
    pygments_name = "odin"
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
    reserved_variable_identifiers: frozenset[str] = frozenset(
        {
            "_",
            "asm",
            "auto_cast",
            "bit_field",
            "bit_set",
            "break",
            "case",
            "cast",
            "context",
            "continue",
            "defer",
            "distinct",
            "do",
            "dynamic",
            "else",
            "enum",
            "fallthrough",
            "false",
            "for",
            "for_all",
            "for_any",
            "foreign",
            "if",
            "import",
            "in",
            "inline",
            "main",
            "map",
            "matrix",
            "not_in",
            "or_break",
            "or_continue",
            "or_else",
            "or_return",
            "package",
            "proc",
            "return",
            "struct",
            "switch",
            "transmute",
            "true",
            "typeid",
            "union",
            "using",
            "when",
            "where",
        }
    )
    allows_empty_call_parens = True
    supports_dotted_call_stub = True
    dotted_call_stub_indexes_colliding_helpers = True
    call_returns_expression = True
    supports_json_call_result_binding = True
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
    supports_default_set_element_type = True
    supports_default_ordered_map_value_type = False
    json_type_variant_name_suffix: ClassVar[str | None] = None
    supports_non_ascii_string_literals = True
    supports_multiline_string_literals = False
    supports_empty_sibling_sequence_type_hints = True
    supports_typed_dict_open = False
    language_id: ClassVar[str] = "odin"
    variant_metadata: ClassVar[VariantMetadata] = VariantMetadata(
        round_trip_capabilities=frozenset(
            {
                RoundTripCapability.I64_BOUNDARIES,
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

    class DateFormats(DateFormatEnum):
        """Date format options for Odin."""

        ISO = DateFormatConfig(
            formatter=format_date_iso, type_produced=str, preamble_lines=()
        )

    class DatetimeFormats(DatetimeFormatEnum):
        """Datetime format options for Odin."""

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
        """Sequence type options for Odin."""

        DYNAMIC_ARRAY = SequenceFormatConfig(
            length_is_part_of_type=False,
            sequence_open=fixed_open(open_str="[dynamic]any{"),
            close="}",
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

    class SetFormats(
        FormatValueMixin[Callable[[str], SetFormatConfig]], enum.Enum
    ):
        """Set type options for Odin."""

        SET = enum.member(
            value=set_format_factory(
                open_template="map[{type}]struct{{}}{{",
                close="}}",
                empty_template=None,
                preamble_lines=(),
                set_opener_template="",
                supports_heterogeneity=False,
                supports_trailing_comma=True,
            )
        )

        def __call__(self, *, default_type: str) -> SetFormatConfig:
            """Create a set format config for the given type."""
            return self.value(default_type)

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

        SHORT = DeclarationStyleConfig(
            formatter=variable_declaration_formatter(
                template="{name} := {value}"
            ),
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
        positive_infinity="math.inf_f64(1)",
        negative_infinity="math.inf_f64(-1)",
        nan="math.nan_f64()",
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

    class StringFormats(enum.Enum):
        """String format options."""

        DOUBLE = enum.auto()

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
        """Odin call style options."""

        POSITIONAL = PositionalCallStyle(
            arg_separator=", ", parenthesize_each_arg=False
        )

    call_styles = CallStyles

    class Modifiers(enum.Enum):
        """C++/Java/C#-style declaration modifiers: this language has none."""

    modifiers = Modifiers

    class HeterogeneousStrategies(enum.Enum):
        """Heterogeneous-scalar strategy options.

        ``ERROR`` raises on a heterogeneous scalar collection.
        ``RECORD`` instead renders each record-shaped dict (non-empty,
        string-keyed) as a generated package-scope ``struct`` plus a
        matching ``Record0{ field = value, ... }`` literal, so a dict
        may mix scalars and containers that the homogeneous
        ``map[string]V`` cannot.
        """

        ERROR = enum.auto()
        RECORD = enum.auto()

    heterogeneous_strategies = HeterogeneousStrategies

    class JsonTypes(JsonType):
        """JSON value type options for Odin."""

        JSON_VALUE = "json.Value"
        """Odin's standard ``core:encoding/json`` ``Value`` sum type."""

    json_types = JsonTypes

    class BoolFormats(enum.Enum):
        """Empty: this language has no alternative boolean formats."""

    bool_formats = BoolFormats

    class VersionFormats(enum.Enum):
        """Version options for Odin."""

        DEV_2024 = enum.auto()

    version_formats = VersionFormats

    modifier_combinations: ClassVar[tuple[ModifierCombination, ...]] = ()
    identifier_cases: ClassVar[tuple[IdentifierCase, ...]] = (
        IdentifierCase.SNAKE,
        IdentifierCase.PASCAL,
        IdentifierCase.UPPER_SNAKE,
    )
    supported_ref_cases: ClassVar[frozenset[IdentifierCase]] = (
        NON_KEBAB_REF_CASES
    )

    def validate_spec_for_data(self, data: Value, /) -> None:
        """Raise if the spec cannot produce valid code for *data*.

        When :attr:`json_type` is active, walk *data* to reject
        non-string dict keys (which JSON objects cannot represent) and
        strings (string values or string-typed dict keys) carrying a
        literal backtick (which would terminate the Odin raw-string
        delimiter that wraps the embedded JSON text).
        """
        if self._json_type_active:
            self._validate_json_value(data)

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def supports_collection_comments(self) -> bool:
        """Whether a comment can sit inside the rendered value.

        ``json.parse_string`` is handed one JSON document, and JSON has
        no comments, so a comment written inside it would be text
        the parser refuses.  The comments go before the
        declaration instead (issue #4546).
        """
        return not self._json_type_active

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def _json_type_active(self) -> bool:
        """Return whether Odin should render via ``json.Value``."""
        return self.json_type is not None

    def __post_init__(self) -> None:
        """Reject ``json_type`` combinations the generator cannot emit."""
        self._validate_json_type_spec()

    def _validate_json_type_spec(self) -> None:
        """Reject ``json_type`` combinations the generator cannot emit.

        Under ``json_type`` the rendered data flows through a single
        ``_json_parse`` call, which is incompatible with
        ``heterogeneous_strategy=RECORD`` (which would generate ``struct``
        declarations parallel to the JSON text).
        """
        if not self._json_type_active:
            return
        if self.heterogeneous_strategy is self.heterogeneous_strategies.RECORD:
            msg = (
                "Odin json_type renders data through "
                "_json_parse(`...`) and is incompatible with "
                "heterogeneous_strategy=RECORD, which generates typed "
                "struct declarations. Use heterogeneous_strategy=ERROR."
            )
            raise IncompatibleFormatsError(msg)

    def _validate_json_value(self, data: Value, /) -> None:
        """Reject inputs ``json.Value`` cannot carry.

        Walks the value tree and rejects non-string object keys (no
        JSON representation), any string value or string-typed key
        containing a literal backtick character (which would terminate
        the Odin raw-string delimiter wrapping the embedded JSON
        text), and non-finite floats (``NaN`` / ``+Infinity`` /
        ``-Infinity``) which JSON has no syntax for and which
        ``json.parse_string`` rejects at runtime.

        Two more inputs the parser accepts without carrying: an object
        name that is empty, which it discards along with its value, and
        an integer outside the ``i64`` range it stores integers in,
        which wraps around (issue #4477).
        """
        match data:
            case OrderedMap() | dict():
                self._validate_json_object(members=data)
            case list() | set():
                for item in data:
                    self._validate_json_value(item)
            case _:
                self._reject_uncarried_scalar(value=data)

    def _validate_json_object(
        self,
        *,
        members: Mapping[Scalar, Value],
    ) -> None:
        """Reject an object member the JSON text cannot name or carry."""
        for key, value in members.items():
            if not isinstance(key, str):
                msg = (
                    "Odin json_type can only represent dict keys "
                    f"as JSON object strings, not {type(key).__name__}"
                )
                raise UnrepresentableInputError(msg)
            self._reject_empty_key(key=key)
            self._reject_backtick(value=key)
            self._validate_json_value(value)

    @staticmethod
    def _reject_uncarried_scalar(*, value: Value) -> None:
        """Reject a scalar the embed-and-parse route does not carry."""
        match value:
            case str():
                Odin._reject_backtick(value=value)
            case bool():
                return
            case int() if not I64_MIN <= value <= I64_MAX:
                msg = (
                    "Odin json_type parses the embedded JSON text with "
                    "parse_integers=true, which stores every integer as an "
                    f"i64; {value} is outside that range and wraps around "
                    "silently."
                )
                raise UnrepresentableIntegerError(msg)
            case float() if not math.isfinite(value):
                msg = (
                    "Odin json_type renders the literalized value as a "
                    "JSON text; JSON has no representation for non-finite "
                    "floats (NaN / +Infinity / -Infinity) and "
                    "json.parse_string rejects them at runtime."
                )
                raise UnrepresentableSpecialFloatError(msg)
            case _:
                return

    @staticmethod
    def _reject_empty_key(*, key: str) -> None:
        """Raise if *key* is the empty name Odin's parser discards."""
        if key == "":
            msg = (
                "Odin json_type parses the embedded JSON text at runtime, "
                "and its parser drops an object member whose name is "
                "empty, so the entry would be missing from the value."
            )
            raise UnrepresentableInputError(msg)

    @staticmethod
    def _reject_backtick(*, value: str) -> None:
        """Raise if *value* contains an Odin raw-string terminator."""
        if "`" in value:
            msg = (
                "Odin json_type embeds the rendered JSON text inside a "
                "backtick-delimited raw string; a literal backtick in a "
                "string value or dict key would terminate the literal "
                "and yield non-compiling output."
            )
            raise UnrepresentableInputError(msg)

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def validate_call_arg(self) -> Callable[[Value], None]:
        """Return call-argument validation for this language.

        Under :attr:`json_type` direct call arguments flow through
        the same ``_json_parse`` shortcut as variable bindings, so
        they need the same dict-key / backtick rejection that
        :meth:`validate_spec_for_data` applies on the variable path.
        """
        if self._json_type_active:
            return self._validate_json_value
        return no_validate_call_arg

    format_call_statement = default_format_call_statement

    wrap_calls_with_declarations = default_wrap_calls_with_declarations

    @staticmethod
    def wrap_in_file(
        *,
        content: str,
        context: FileWrapperContext,
    ) -> str:
        """Wrap an Odin declaration in a main procedure."""
        variable_name = context.variable_name
        body_preamble = context.body_preamble
        content = prepend_body_preamble(
            content=content,
            body_preamble=body_preamble,
        )
        use_line = ""
        if variable_name != "":
            use_line = f"\n_ = {variable_name}"
        return f"\nmain :: proc() {{\n{content}{use_line}\n}}"

    wrap_combined_in_file = default_wrap_combined_in_file

    date_format: DateFormats = DateFormats.ISO
    datetime_format: DatetimeFormats = DatetimeFormats.ISO
    bytes_format: BytesFormats = BytesFormats.HEX
    sequence_format: SequenceFormats = SequenceFormats.DYNAMIC_ARRAY
    set_format: SetFormats = SetFormats.SET
    default_set_element_type: str = "string"
    variable_type_hints: VariableTypeHints = VariableTypeHints.NEVER
    comment_format: CommentFormats = CommentFormats.DOUBLE_SLASH
    declaration_style: DeclarationStyles = DeclarationStyles.SHORT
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
    heterogeneous_strategy: HeterogeneousStrategies = (
        HeterogeneousStrategies.ERROR
    )
    json_type: JsonTypes | None = None
    record_struct_name_prefix: str = "Record"
    language_version: VersionFormats = VersionFormats.DEV_2024
    indent: str = "\t"

    null_literal: ClassVar[str] = "nil"
    true_literal: ClassVar[str] = "true"
    false_literal: ClassVar[str] = "false"
    indent_closing_delimiter: ClassVar[bool] = False
    element_separator: ClassVar[str] = ", "
    skip_null_dict_values: ClassVar[bool] = False
    supports_scalar_before_comments: ClassVar[bool] = False
    supports_scalar_inline_comments: ClassVar[bool] = True
    statement_terminator: ClassVar[str] = ";"
    static_body_preamble: ClassVar[Sequence[str]] = ()

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def static_preamble(self) -> Sequence[str]:
        """File-scope preamble.

        Under :attr:`json_type` the package gains a ``core:encoding/json``
        import plus a tiny ``_json_parse`` helper so every literalized
        value can render as a single ``_json_parse`` call call.
        """
        if self._json_type_active:
            return _JSON_VALUE_STATIC_PREAMBLE
        return (
            "#+feature dynamic-literals",
            "package main",
        )

    special_float_preamble: ClassVar[tuple[str, ...]] = ('import "core:math"',)
    call_style: CallStyles = CallStyles.POSITIONAL

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def call_style_config(self) -> CallStyle:
        """Configuration for the chosen call style."""
        return self.call_style.value

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_string(self) -> Callable[[str], str]:
        """Format a string value as a quoted literal."""
        return _format_string_odin

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_sequence_entry(self) -> Callable[[Value, str], str]:
        """Format a sequence entry."""
        return passthrough_sequence_entry

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_set_entry(self) -> Callable[[Value, str], str]:
        """Format a set entry.

        Under :attr:`json_type` set entries fold into the JSON text
        and the per-entry string is discarded, so the framework just
        needs a permissive identity arm rather than the
        ``"key" = {}`` map-as-set form.
        """
        if self._json_type_active:
            return passthrough_sequence_entry
        return _format_set_entry

    assignment_declares_binding = requires_declared_binding
    reference_assignment_declares_binding = assignment_declares_binding
    call_assignment_declares_binding = False

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_variable_assignment(self) -> Callable[[str, str, Value], str]:
        """Format an assignment to an existing variable.

        Under :attr:`json_type` the assignment uses the
        ``_json_parse`` call shortcut instead of the framework's
        formatted value.
        """
        if self._json_type_active:
            return _format_odin_json_assignment
        return variable_formatter(template="{name} = {value}")

    def _odin_record_field_type(
        self,
        request: RecordFieldType,
        /,
    ) -> str:
        """Return the Odin ``struct`` field type for a record field,
        derived structurally from the raw value.

        A field whose value is itself a nested record-shaped dict uses
        that record's generated name.  Every container Odin renders is
        ``any``-boxed -- a list is ``[dynamic]any{...}`` and an ordered
        map or non-record dict is ``map[string]any{...}`` -- so the
        declared field type is the matching ``any`` container; no
        element type is inferred.  A scalar maps to its Odin type, with
        an integer's width following its own value (so a wide-integer
        literal still fits its field) and a datetime typed ``int`` only
        when the active datetime format renders it as an epoch number.
        A set or non-record dict field is out of scope for the base
        ``RECORD`` port (the cross-language decision is tracked in
        #2317); a non-record dict still renders as a plain
        ``map[string]any`` so the catch-all type matches its literal.
        """
        if request.record_name is not None:
            return request.record_name
        value = request.value
        match value:
            case None:
                field_type = "any"
            case bool():
                field_type = "bool"
            case int():
                field_type = _odin_int_field_type(value)
            case float():
                field_type = "f64"
            case dt.datetime() if (
                self.datetime_format.value.type_produced is int
            ):
                field_type = _odin_int_field_type(
                    datetime_epoch_seconds(value=value),
                )
            case str() | bytes() | dt.date() | dt.time():
                field_type = "string"
            case list():
                field_type = "[dynamic]any"
            case _:
                field_type = "map[string]any"
        return field_type

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def _record_renderer(self) -> RecordRenderer:
        """Odin syntax hooks for the ``RECORD`` strategy."""
        return RecordRenderer(
            name_prefix=self.record_struct_name_prefix,
            record_shape_names=_ODIN_NO_RECORD_SHAPE_NAMES,
            field_identifier=functools.partial(
                _odin_record_field_identifier,
                reserved_identifiers=self.reserved_variable_identifiers,
            ),
            field_identifier_key=identity_field_identifier_key,
            field_type=self._odin_record_field_type,
            render_declaration=_odin_render_record_declaration,
            render_literal=_odin_record_literal,
            field_type_names_nested_records=False,
            suppressed_custom_names=frozenset(),
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def _record_strategy(self) -> RecordStrategy:
        """Resolve the active strategy to its behavior + preamble.

        ``RECORD`` resolves to the shared record behavior plus the
        package-scope ``struct``-declaration preamble; ``ERROR`` keeps
        the raising behavior and emits no data preamble.
        """
        cls = type(self.heterogeneous_strategy)
        if self.heterogeneous_strategy is cls.RECORD:
            return build_record_strategy(
                renderer=self._record_renderer,
                widen_unrecordizable_nested_sibling_maps=True,
                derecordized_map_open=None,
            )
        return RecordStrategy(
            behavior=NO_HETEROGENEOUS_BEHAVIOR,
            preamble=no_data_preamble,
            record_name_for_value=None,
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def data_dependent_preamble(self) -> Callable[[Value], tuple[str, ...]]:
        """Return data-dependent preamble lines.

        Under :attr:`json_type` the data rides inside a single JSON
        string, so no per-data preamble applies.  For
        ``HeterogeneousStrategies.RECORD`` emits one ``struct``
        declaration per record shape present in the data; otherwise
        produces no preamble.
        """
        if self._json_type_active:
            return no_data_preamble
        return self._record_strategy.preamble

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def heterogeneous_behavior(self) -> HeterogeneousBehavior:
        """Return the behavior for the chosen heterogeneous strategy.

        Under :attr:`json_type` heterogeneous scalars all flow through
        the JSON text, so scalar-uniformity checks are skipped.
        """
        if self._json_type_active:
            return dataclasses.replace(
                NO_HETEROGENEOUS_BEHAVIOR,
                skip_scalar_checks=True,
            )
        return self._record_strategy.behavior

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
        return _odin_call_body_stub

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_call_preamble_stub(
        self,
    ) -> Callable[
        [Sequence[str], Sequence[str], StubReturn, Sequence[Value]],
        tuple[str, ...],
    ]:
        """Return file-scope stubs for a call expression."""
        return _odin_call_preamble_stub

    format_call_target = default_format_call_target

    @staticmethod
    @beartype
    def group_call_expression(expression: str, /) -> str:
        """Continue a grouped expression before its inner line
        comments.
        """
        comments = _CALL_LITERAL_SYNTAX.split(expression)
        return f"({comments.code} \\\n{comments.trailing_comments.lstrip()})"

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
    def format_call_variable_declaration(
        self,
    ) -> Callable[[str, str, Value, frozenset[enum.Enum]], str]:
        """Callable that formats a declaration binding a call result.

        Always uses the plain ``{name} := {value}`` form regardless of
        :attr:`json_type`: a call's return type is opaque to the
        renderer (the generated proc stub returns ``any``), and the
        json-mode ``_json_parse`` shortcut applied to literal bindings
        would discard the formatted call expression and substitute the
        argument data, which is not the call's return value.
        """

        @beartype
        def _format_call_decl(
            name: str,
            value: str,
            _data: Value,
            _modifiers: frozenset[enum.Enum],
            /,
        ) -> str:
            """Format an inferred Odin declaration binding a call."""
            return f"{name} := {value}"

        return _format_call_decl

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_call_variable_assignment(
        self,
    ) -> Callable[[str, str, Value], str]:
        """Callable that formats an assignment binding a call result.

        The call-expression counterpart of
        :attr:`format_call_variable_declaration`; the json-mode
        ``_json_parse`` shortcut applied to literal assignments would
        substitute the argument data for the formatted call
        expression and is dropped here.
        """

        @beartype
        def _format_call_assign(name: str, value: str, _data: Value, /) -> str:
            """Format an Odin assignment binding a call."""
            return f"{name} = {value}"

        return _format_call_assign

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_call_arg(self) -> Callable[[Value, str], str]:
        """Callable that rewrites a formatted direct call argument.

        Under :attr:`json_type` each argument is a ``json.Value``
        produced by ``_json_parse``; otherwise the framework's
        formatted text passes through unchanged.
        """
        if self._json_type_active:
            return _format_odin_json_call_arg
        return identity_call_arg

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def sequence_format_config(self) -> SequenceFormatConfig:
        """Configuration for the chosen sequence format.

        Under :attr:`json_type` lists fold into the JSON text and the
        framework's formatted output is discarded.
        """
        if self._json_type_active:
            return _JSON_VALUE_SEQUENCE_CONFIG
        return self.sequence_format.value

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def sequence_open(self) -> Callable[[list[Value]], str]:
        """Callable that returns the opening delimiter for a sequence."""
        if self._json_type_active:
            return _JSON_VALUE_SEQUENCE_CONFIG.sequence_open
        return self.sequence_format.value.sequence_open

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def set_format_config(self) -> SetFormatConfig:
        """Configuration for the chosen set format."""
        if self._json_type_active:
            return _JSON_VALUE_SET_CONFIG
        init_element_to_type = make_element_to_type(
            dict_value_to_type=None,
            str_type="string",
            bool_type="bool",
            int_type="int",
            float_type="f64",
            mixed_numeric_type="f64",
            bytes_type="string",
            date_type="string",
            datetime_type=(
                "int"
                if self.datetime_format.value.type_produced is int
                else "string"
            ),
            time_type="string",
            list_template="[dynamic]{inner}",
            enable_list_type=True,
            dict_type_template="map[string]{inner}",
            fallback_value_type="string",
            wide_int_type=None,
            beyond_i64_type=None,
        )
        base_set_config: SetFormatConfig = self.set_format(
            default_type=self.default_set_element_type,
        )
        return base_set_config.with_typed_opener(
            type_to_opener=make_type_to_opener(
                element_to_type=init_element_to_type,
                opener_template="map[{type_name}]struct{{}}{{",
            ),
            fallback=base_set_config.set_open([]),
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def dict_format_config(self) -> DictFormatConfig:
        """Configuration for dict formatting."""
        if self._json_type_active:
            return _JSON_VALUE_DICT_CONFIG
        return DictFormatConfig(
            dict_open=fixed_open(
                open_str="map[string]any{",
            ),
            close="}",
            format_entry=dict_entry_with_separator(
                separator=" = ",
                format_value=passthrough_sequence_entry,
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
        return self.float_format

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_integer(self) -> Callable[[int], str]:
        """Format an int within Odin's signed or unsigned 64-bit range."""
        base = self.integer_format.get_formatter(
            numeric_separator=self.numeric_separator,
        )

        @beartype
        def _format_unsigned(value: int, /) -> str:
            """Render an unsigned integer using the selected base."""
            return f"u64({base(value)})"

        return make_overflow_fallback_formatter(
            base=base,
            fallback=make_unsigned_overflow_fallback(
                format_positive=_format_unsigned,
                language_name="Odin",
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
        """Configuration for ordered-map formatting."""
        if self._json_type_active:
            return _JSON_VALUE_ORDERED_MAP_CONFIG
        return OrderedMapFormatConfig(
            ordered_map_open=fixed_open(open_str="map[string]any{"),
            close="}",
            preamble_lines=(),
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_ordered_map_entry(self) -> Callable[[str, Value, str], str]:
        """Callable that formats one ordered-map entry."""
        return dict_entry_with_separator(
            separator=" = ",
            format_value=passthrough_sequence_entry,
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_variable_declaration(
        self,
    ) -> Callable[[str, str, Value, frozenset[enum.Enum]], str]:
        """Callable that formats a new variable declaration.

        Under :attr:`json_type` the declaration is a
        ``_json_parse`` call call (the inferred return type is
        ``json.Value``), bypassing both the framework's formatted value
        and the nil-safe ``: any = nil`` shim.
        """
        if self._json_type_active:
            return _format_odin_json_declaration
        return _nil_safe_declaration(
            base_formatter=self.declaration_style.value.formatter,
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def scalar_preamble(self) -> dict[type[object], tuple[str, ...]]:
        """Per-instance scalar preamble (Odin needs none)."""
        return {}

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def scalar_body_preamble(self) -> dict[type[object], tuple[str, ...]]:
        """Per-instance scalar body preamble (Odin needs none)."""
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


register_json_native_document_fast(language_cls=Odin)
