"""PureScript language specification."""

import dataclasses
import datetime as dt
import enum
import itertools
import math
import re
from collections.abc import Callable, Mapping, Sequence
from functools import cached_property
from typing import ClassVar

from beartype import beartype

from literalizer._checks import reject_negative_zero
from literalizer._comments import NestingCommentSuffix
from literalizer._formatters.collection_openers import (
    fixed_open,
)
from literalizer._formatters.format_dates import (
    datetime_epoch_formatter,
    datetime_epoch_seconds,
    format_date_iso,
    format_datetime_iso,
    format_time_iso,
)
from literalizer._formatters.format_entries import (
    dict_entry_with_separator,
    dict_entry_with_template,
    format_bytes_base64,
    format_bytes_hex,
    passthrough_sequence_entry,
    passthrough_set_entry,
    variable_declaration_formatter,
    variable_formatter,
)
from literalizer._formatters.format_floats import (
    format_float_fixed,
    format_float_repr,
    format_float_scientific,
)
from literalizer._formatters.format_integers import (
    format_integer_hex,
)
from literalizer._formatters.format_json_value import format_json_value_text
from literalizer._formatters.format_strings import (
    format_string_backslash_control,
)
from literalizer._formatters.preamble_roles import (
    import_preamble,
    imports_first,
    join_preamble,
    preamble_imports,
)
from literalizer._formatters.type_inference import (
    RecordShape,
    collect_record_shapes,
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
    OrderedMapFormatConfig,
    RenderedRecordLiteral,
    RoundTripCapability,
    SequenceFormatConfig,
    SetFormatConfig,
    StubReturn,
    TrailingCommaConfig,
    VariantMetadata,
    WrapCombinedInFile,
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
    identity_constructor_target,
    no_call_binding_file_pragmas,
    no_data_preamble,
    no_format_integer_beyond_i64,
    no_format_integer_widened,
    no_leading_preamble,
    no_pygments_name,
    no_validate_call_arg,
    unsupported_wrap_combined_in_file_static,
)
from literalizer._statements import split_statements
from literalizer._types import CallStubData, OrderedMap, Scalar, Value
from literalizer.exceptions import (
    UnrepresentableInputError,
    UnrepresentableIntegerError,
    UnrepresentableSpecialFloatError,
)


@beartype
def _apply_purescript_date_iso(*, value: dt.date, prefix: str) -> str:
    """Format a date as a PureScript string via ISO 8601."""
    return f"{prefix}Str {format_date_iso(value)}"


@beartype
def _build_purescript_date_iso(
    *,
    prefix: str,
) -> Callable[[dt.date], str]:
    """Build a date formatter that produces ``{prefix}Str``
    constructors.
    """

    @beartype
    def _format(value: dt.date, /) -> str:
        """Delegate to module-level implementation."""
        return _apply_purescript_date_iso(value=value, prefix=prefix)

    return _format


@beartype
def _apply_purescript_time_iso(*, value: dt.time, prefix: str) -> str:
    """Format a time as a PureScript string via ISO 8601."""
    return f"{prefix}Str {format_time_iso(value)}"


@beartype
def _build_purescript_time_iso(
    *,
    prefix: str,
) -> Callable[[dt.time], str]:
    """Build a time formatter that produces ``{prefix}Str``
    constructors.
    """

    @beartype
    def _format(value: dt.time, /) -> str:
        """Delegate to module-level implementation."""
        return _apply_purescript_time_iso(value=value, prefix=prefix)

    return _format


@beartype
def _apply_purescript_datetime_iso(*, value: dt.datetime, prefix: str) -> str:
    """Format a datetime as a PureScript string via ISO 8601."""
    return f"{prefix}Str {format_datetime_iso(value)}"


@beartype
def _build_purescript_datetime_iso(
    *,
    prefix: str,
) -> Callable[[dt.datetime], str]:
    """Build a datetime formatter that produces ``{prefix}Str``
    constructors.
    """

    @beartype
    def _format(value: dt.datetime, /) -> str:
        """Delegate to module-level implementation."""
        return _apply_purescript_datetime_iso(value=value, prefix=prefix)

    return _format


@beartype
def _build_purescript_datetime_epoch(
    *,
    prefix: str,
) -> Callable[[dt.datetime], str]:
    """Build a datetime formatter that produces ``{prefix}Int`` from
    Unix epoch seconds.
    """
    return datetime_epoch_formatter(
        format_integer=_build_purescript_integer_formatter(
            prefix=prefix,
            base=str,
        ),
    )


@beartype
def _apply_purescript_bytes_hex(*, value: bytes, prefix: str) -> str:
    """Format bytes as a PureScript hex string."""
    return f"{prefix}Str {format_bytes_hex(value)}"


@beartype
def _build_purescript_bytes_hex(prefix: str, /) -> Callable[[bytes], str]:
    """Build a bytes formatter that produces ``{prefix}Str`` hex
    constructors.
    """

    @beartype
    def _format(value: bytes, /) -> str:
        """Delegate to module-level implementation."""
        return _apply_purescript_bytes_hex(value=value, prefix=prefix)

    return _format


@beartype
def _apply_purescript_bytes_base64(*, value: bytes, prefix: str) -> str:
    """Format bytes as a PureScript base64 string."""
    return f"{prefix}Str {format_bytes_base64(value)}"


@beartype
def _build_purescript_bytes_base64(prefix: str, /) -> Callable[[bytes], str]:
    """Build a bytes formatter that produces ``{prefix}Str`` base64
    constructors.
    """

    @beartype
    def _format(value: bytes, /) -> str:
        """Delegate to module-level implementation."""
        return _apply_purescript_bytes_base64(value=value, prefix=prefix)

    return _format


_PURESCRIPT_INT32_MIN = -(2**31)
_PURESCRIPT_INT32_MAX = 2**31 - 1


@beartype
def _purescript_int_fits_in_int32(*, value: int) -> bool:
    """Return whether *value* fits in the 32-bit ``Int`` type."""
    return _PURESCRIPT_INT32_MIN <= value <= _PURESCRIPT_INT32_MAX


@beartype
def _purescript_datetime_has_large_int(
    *, value: dt.datetime, datetime_type_produced: type[object]
) -> bool:
    """Return whether an epoch datetime requires the wide integer
    carrier.
    """
    return datetime_type_produced is int and not _purescript_int_fits_in_int32(
        value=datetime_epoch_seconds(value=value),
    )


@beartype
def _purescript_has_large_int(
    *, val: Value, datetime_type_produced: type[object]
) -> bool:
    """Return True if *val* contains an integer that overflows
    PureScript's 32-bit ``Int``.

    Walked with an explicit stack rather than by recursion: a
    beartype-wrapped call costs several interpreter frames per level,
    so a recursive walk ran the stack out on a document well inside
    the shared parse-depth guard (issue #4560).
    """
    pending: list[Value] = [val]
    while len(pending) > 0:
        value = pending.pop()
        match value:
            case bool():
                continue
            case int():
                if not _purescript_int_fits_in_int32(value=value):
                    return True
            case dt.datetime():
                if _purescript_datetime_has_large_int(
                    value=value,
                    datetime_type_produced=datetime_type_produced,
                ):
                    return True
            case list() | dict() | set():
                pending.extend(_purescript_children(val=value))
            case _:
                continue
    return False


@beartype
def _purescript_int_literal(*, value: int, base: Callable[[int], str]) -> str:
    """Avoid a positive literal outside the signed ``Int`` range."""
    if value == -(2**31):
        return f"({base(value + 1)} - {base(1)})"
    return base(value)


@beartype
def _apply_purescript_integer_formatter(
    *, value: int, prefix: str, base: Callable[[int], str]
) -> str:
    """Format an integer with a constructor prefix."""
    if _purescript_int_fits_in_int32(value=value):
        formatted = _purescript_int_literal(value=value, base=base)
        if value < 0:
            return f"{prefix}Int ({formatted})"
        return f"{prefix}Int {formatted}"
    if not -(2**53) <= value <= 2**53:
        msg = (
            f"PureScript cannot represent integer {value} without "
            "external arbitrary-precision integer support."
        )
        raise UnrepresentableIntegerError(msg)
    if value < 0:
        return f"{prefix}Long (-{abs(value)}.0)"
    return f"{prefix}Long {value}.0"


@beartype
def _build_purescript_integer_formatter(
    *,
    prefix: str,
    base: Callable[[int], str],
) -> Callable[[int], str]:
    """Build an integer formatter that produces ``{prefix}Int``
    constructors, or ``{prefix}Long`` (with a ``Number`` argument) when
    *value* overflows PureScript's 32-bit ``Int``.
    """

    @beartype
    def _format(value: int, /) -> str:
        """Delegate to module-level implementation."""
        return _apply_purescript_integer_formatter(
            value=value, prefix=prefix, base=base
        )

    return _format


@beartype
def _purescript_float_literal(formatted: str, /) -> str:
    """Remove exponent padding rejected by the numeric grammar."""
    mantissa, marker, exponent = formatted.partition("e")
    if marker == "":
        return formatted
    sign = "+" if exponent.startswith("+") else ""
    return f"{mantissa}e{sign}{int(exponent)}"


@beartype
def _apply_purescript_float_wrapper(
    *, value: float, prefix: str, inner: Callable[[float], str]
) -> str:
    """Format a float with a constructor prefix."""
    formatted = _purescript_float_literal(inner(value))
    if math.copysign(1, value) < 0:
        return f"{prefix}Float ({formatted})"
    return f"{prefix}Float {formatted}"


@beartype
def _build_purescript_float_wrapper(
    *,
    prefix: str,
    inner: Callable[[float], str],
) -> Callable[[float], str]:
    """Build a float formatter that produces ``{prefix}Float``
    constructors.
    """

    @beartype
    def _format(value: float, /) -> str:
        """Delegate to module-level implementation."""
        return _apply_purescript_float_wrapper(
            value=value, prefix=prefix, inner=inner
        )

    return _format


@beartype
def _purescript_native_string(value: str, /) -> str:
    """Render a string with PureScript escaping rules."""
    has_greedy_hex_boundary = any(
        character <= "\x1f"
        and character not in "\t\n\r"
        and following in "0123456789abcdefABCDEF"
        for character, following in itertools.pairwise(value)
    )
    if not has_greedy_hex_boundary:
        return format_string_backslash_control(
            value=value,
            control_char_fmt="\\x{:02x}",
            escape_delete=False,
        )
    pieces: list[str] = []
    hex_run_after_control = False
    for char in value:
        if hex_run_after_control and char in "0123456789abcdefABCDEF":
            pieces.append(f"\\x{ord(char):02x}")
            continue
        formatted = format_string_backslash_control(
            value=char,
            control_char_fmt="\\x{:02x}",
            escape_delete=False,
        )[1:-1]
        pieces.append(formatted)
        hex_run_after_control = char <= "\x1f" and char not in "\t\n\r"
    return f'"{"".join(pieces)}"'


@beartype
def _apply_purescript_string(*, value: str, prefix: str) -> str:
    """Wrap the shared string representation in a value constructor."""
    return f"{prefix}Str {_purescript_native_string(value)}"


@beartype
def _build_purescript_str_formatter(
    *,
    prefix: str,
) -> Callable[[str], str]:
    """Build a string formatter that produces ``{prefix}Str``
    constructors.
    """

    @beartype
    def _format(value: str, /) -> str:
        """Delegate to module-level implementation."""
        return _apply_purescript_string(value=value, prefix=prefix)

    return _format


@beartype
def _purescript_dict_entry(
    key: str, _raw_value: Value, formatted_value: str, /
) -> str:
    """Format an entry whose key already has dictionary-key syntax."""
    return f"(Tuple {key} ({formatted_value}))"


# Backward-compatible module-level aliases used by the Enum members.
_format_purescript_date_iso = _build_purescript_date_iso(prefix="P")
_format_purescript_datetime_iso = _build_purescript_datetime_iso(prefix="P")
_format_purescript_bytes_hex = _build_purescript_bytes_hex("P")
_format_purescript_bytes_base64 = _build_purescript_bytes_base64("P")
_format_purescript_integer_decimal = _build_purescript_integer_formatter(
    prefix="P",
    base=str,
)
_format_purescript_datetime_epoch = _build_purescript_datetime_epoch(
    prefix="P",
)
_format_purescript_integer_hex = _build_purescript_integer_formatter(
    prefix="P",
    base=format_integer_hex,
)
_format_purescript_float_repr = _build_purescript_float_wrapper(
    prefix="P",
    inner=format_float_repr,
)
_format_purescript_float_scientific = _build_purescript_float_wrapper(
    prefix="P",
    inner=format_float_scientific,
)
_format_purescript_float_fixed = _build_purescript_float_wrapper(
    prefix="P",
    inner=format_float_fixed,
)
_format_purescript_string = _build_purescript_str_formatter(prefix="P")


@beartype
def _purescript_negative_float(*, val: float) -> bool:
    """Return True if *val* is a float requiring ``import Prelude``."""
    return math.copysign(1, val) < 0 or math.isinf(val) or math.isnan(val)


@beartype
def _purescript_children(*, val: Value) -> list[Value]:
    """Return the values nested inside *val*."""
    match val:
        case list():
            return list(val)
        case dict():
            return list(val.values())
        case set():
            return [
                member
                for member in val
                if isinstance(member, (int, float, dt.datetime))
                and not isinstance(member, bool)
            ]
        case _:
            return []


@beartype
def _purescript_scalar_needs_prelude(
    *, val: Value, datetime_type_produced: type[object]
) -> bool:
    """Return True if *val* is a scalar needing ``import Prelude``."""
    # Check bool before int (bool is a subclass of int).
    match val:
        case bool():
            return False
        case int():
            return val < 0
        case float():
            return _purescript_negative_float(val=val)
        case dt.datetime():
            return (
                datetime_type_produced is int
                and datetime_epoch_seconds(value=val) < 0
            )
        case _:
            return False


@beartype
def _purescript_needs_prelude(
    *, val: Value, datetime_type_produced: type[object]
) -> bool:
    """Return True if *val* needs ``import Prelude``.

    Prelude is required for ``negate`` (any negative int or float)
    and for ``/`` (infinity / NaN expressed as ``1.0 / 0.0``).

    Walked with an explicit stack rather than by recursion, for the same
    reason as :func:`_purescript_has_large_int` (issue #4560).
    """
    pending: list[Value] = [val]
    while len(pending) > 0:
        value = pending.pop()
        if _purescript_scalar_needs_prelude(
            val=value,
            datetime_type_produced=datetime_type_produced,
        ):
            return True
        pending.extend(_purescript_children(val=value))
    return False


@beartype
def _build_purescript_body_preamble(
    *,
    type_name: str,
    constructor_prefix: str,
    datetime_type_produced: type[object],
) -> Callable[[frozenset[type[object]], Value], tuple[str, ...]]:
    """Build a callable that computes body-preamble lines for PureScript.

    The callable receives the set of types present in the data and returns
    the type declaration with only the constructors that are actually
    needed, plus any necessary imports.
    """

    @beartype
    def _compute(
        types: frozenset[type[object]], data: Value, /
    ) -> tuple[str, ...]:
        """Return body-preamble lines for the given *types*."""
        p = constructor_prefix
        needs_tuple = bool(types & {dict, OrderedMap})
        int_types: set[type[object]] = {int}
        str_types: set[type[object]] = {str, bytes, dt.date, dt.time}
        if datetime_type_produced is int:
            int_types.add(dt.datetime)
        else:
            str_types.add(dt.datetime)
        has_large_int = bool(types & int_types) and _purescript_has_large_int(
            val=data,
            datetime_type_produced=datetime_type_produced,
        )
        constructors = [
            constructor
            for type_set, constructor in (
                (frozenset({type(None)}), f"{p}Null"),
                (frozenset({bool}), f"{p}Bool Boolean"),
                (frozenset(int_types), f"{p}Int Int"),
                (frozenset({float}), f"{p}Float Number"),
                (frozenset(str_types), f"{p}Str String"),
                (frozenset({list}), f"{p}List (Array {type_name})"),
                (
                    frozenset({dict, OrderedMap}),
                    f"{p}Dict (Array (Tuple String {type_name}))",
                ),
                (frozenset({set}), f"{p}Set (Array {type_name})"),
            )
            if len(types & type_set) > 0
        ]
        if has_large_int:
            int_idx = next(
                i
                for i, c in enumerate(iterable=constructors)
                if c == f"{p}Int Int"
            )
            constructors.insert(int_idx + 1, f"{p}Long Number")
        needs_prelude = bool(
            types & (int_types | {float})
        ) and _purescript_needs_prelude(
            val=data,
            datetime_type_produced=datetime_type_produced,
        )
        lines: list[str]
        lines = []
        if needs_prelude:
            lines = [import_preamble(code="import Prelude")]
        if needs_tuple:
            lines.append("data Tuple a b = Tuple a b")
        first_line = f"data {type_name}\n    = {constructors[0]}"
        rest_lines = [f"    | {c}" for c in constructors[1:]]
        lines.append(join_preamble(entries=[first_line, *rest_lines]))
        return tuple(lines)

    return _compute


@beartype
def _build_purescript_call_stub_lines(
    *,
    parts: Sequence[str],
    params: Sequence[str],
    stub_return: StubReturn,
    type_name: str | None,
    call_result_slots: frozenset[int],
) -> tuple[str, ...]:
    """Return PureScript stub declarations for a call name.

    All stubs return ``Unit`` regardless of *stub_return*.
    """
    del stub_return

    quantifier = ""
    if type_name is None:
        parameter_types = [f"a{index}" for index in range(len(params))]
        if len(parameter_types) > 0:
            quantifier = f"forall {' '.join(parameter_types)}. "
    else:
        parameter_types = [
            "Unit" if index in call_result_slots else type_name
            for index in range(len(params))
        ]

    if len(parts) == 1:
        name = parts[0]
        sig = quantifier + " -> ".join([*parameter_types, "Unit"])
        lhs = " ".join([name, *["_"] * len(params)])
        return (f"{name} :: {sig}", f"{lhs} = unit")

    root = parts[0]
    method = parts[-1]
    fields = parts[1:-1]

    if len(params) == 0:
        func_type = "Unit"
        func_body = "unit"
    else:
        arg_types = " -> ".join(parameter_types)
        func_type = f"{arg_types} -> Unit"
        wildcards = " ".join("_" for _ in params)
        func_body = f"\\{wildcards} -> unit"

    inner_type = f"{{ {method} :: {func_type} }}"
    inner_val = f"{{ {method}: {func_body} }}"
    for field in reversed(fields):
        inner_type = f"{{ {field} :: {inner_type} }}"
        inner_val = f"{{ {field}: {inner_val} }}"

    return (f"{root} :: {quantifier}{inner_type}", f"{root} = {inner_val}")


@beartype
def _build_purescript_call_stub(
    *,
    type_name: str | None,
) -> Callable[
    [Sequence[str], Sequence[str], StubReturn, Sequence[Value]],
    tuple[str, ...],
]:
    """Build stubs using *type_name*, or independent type variables."""

    @beartype
    def _purescript_call_stub(
        parts: Sequence[str],
        params: Sequence[str],
        stub_return: StubReturn,
        _args: Sequence[Value],
        /,
    ) -> tuple[str, ...]:
        """Delegate to module-level implementation."""
        return _build_purescript_call_stub_lines(
            parts=parts,
            params=params,
            stub_return=stub_return,
            type_name=type_name,
            call_result_slots=(
                _args.call_result_slots
                if isinstance(_args, CallStubData)
                else frozenset()
            ),
        )

    return _purescript_call_stub


@beartype
def _purescript_format_call_arg(_original: Value, formatted: str, /) -> str:
    """Wrap a formatted PureScript value in parentheses for curried
    application.
    """
    return f"({formatted})"


@beartype
def _purescript_native_record_literal(
    _value: dict[Scalar, Value], formatted_fields: Mapping[str, str], /
) -> RenderedRecordLiteral:
    """Render a string-keyed mapping as a PureScript record."""
    return RenderedRecordLiteral(
        head="{",
        entries=tuple(
            f"{key}: {value}" for key, value in formatted_fields.items()
        ),
        closer="}",
        compact_pad=" ",
    )


@beartype
def _purescript_native_record_shapes(
    data: Value, /
) -> Mapping[int, RecordShape]:
    """Collect record-shaped dictionaries for native rendering."""
    return collect_record_shapes(data=data)


@beartype
def _purescript_native_shape(*, data: Value) -> str:
    """Describe the inferred type of a native record field."""
    if isinstance(data, dict):
        return repr(
            tuple(
                sorted(
                    (key, _purescript_native_shape(data=value))
                    for key, value in data.items()
                )
            )
        )
    if isinstance(data, list):
        element_types = sorted(
            {_purescript_native_shape(data=value) for value in data}
        )
        return f"array:{element_types!r}"
    if isinstance(data, int) and not isinstance(data, bool):
        return "Int" if _purescript_int_fits_in_int32(value=data) else "Number"
    if isinstance(data, float):
        return "Number"
    if isinstance(data, (str, bytes, dt.date, dt.time)):
        return "String"
    return type(data).__name__


@beartype
def _check_purescript_native_int_widths(*, data: list[Value]) -> None:
    """Require one numeric representation for array integers."""
    int_widths = {
        _purescript_native_shape(data=value)
        for value in data
        if isinstance(value, int) and not isinstance(value, bool)
    }
    if len(int_widths) > 1:
        msg = "PureScript record mode requires uniform integer widths"
        raise UnrepresentableInputError(msg)


@beartype
def _validate_purescript_native_record(
    *, data: Value, reserved_fields: frozenset[str]
) -> None:
    """Reject shapes that cannot be inferred as native records."""
    if isinstance(data, OrderedMap):
        msg = "PureScript record mode cannot represent ordered maps"
        raise UnrepresentableInputError(msg)
    if isinstance(data, dict):
        if len(data) == 0:
            msg = "PureScript record mode cannot represent empty records"
            raise UnrepresentableInputError(msg)
        for key, value in data.items():
            if (
                not isinstance(key, str)
                or re.fullmatch(pattern=r"[a-z][A-Za-z0-9_]*", string=key)
                is None
                or key in reserved_fields
            ):
                msg = f"PureScript record mode cannot represent field {key!r}"
                raise UnrepresentableInputError(msg)
            _validate_purescript_native_record(
                data=value, reserved_fields=reserved_fields
            )
    elif isinstance(data, list):
        record_types = {
            _purescript_native_shape(data=value)
            for value in data
            if isinstance(value, dict)
        }
        if len(record_types) > 1:
            msg = "PureScript record mode requires uniform record array types"
            raise UnrepresentableInputError(msg)
        _check_purescript_native_int_widths(data=data)
        for value in data:
            _validate_purescript_native_record(
                data=value, reserved_fields=reserved_fields
            )
    elif isinstance(data, (set, type(None))):
        msg = f"PureScript record mode cannot represent {type(data).__name__}"
        raise UnrepresentableInputError(msg)


@beartype
def _purescript_native_integer(
    *, value: int, base: Callable[[int], str]
) -> str:
    """Emit an ``Int`` or exactly representable ``Number`` literal."""
    if _purescript_int_fits_in_int32(value=value):
        return _purescript_int_literal(value=value, base=base)
    if not -(2**53) <= value <= 2**53:
        msg = f"PureScript cannot represent integer {value} exactly"
        raise UnrepresentableIntegerError(msg)
    return f"{value}.0"


@beartype
def _build_purescript_native_float(
    *,
    finite: Callable[[float], str],
) -> Callable[[float], str]:
    """Build a bare Number formatter including non-finite values."""

    @beartype
    def _format(value: float, /) -> str:
        """Render a Number without a ``Val`` constructor."""
        if math.isinf(value):
            return "(-(1.0 / 0.0))" if value < 0 else "(1.0 / 0.0)"
        if math.isnan(value):
            return "(0.0 / 0.0)"
        return _purescript_float_literal(finite(value))

    return _format


@beartype
def _purescript_native_body_preamble(
    _types: frozenset[type[object]], _data: Value, /
) -> tuple[str, ...]:
    """Import Prelude for native numeric expressions."""
    return (import_preamble(code="import Prelude"),)


@beartype
def _indent_purescript_let_calls(*, calls: str, indent: str) -> str:
    """Indent call expressions for a PureScript ``let`` block.

    Each statement receives two levels of *indent* plus ``_ = ``.  The
    binding belongs to the statement rather than to each of its lines: a
    multiline collection argument spans several, and the rest are
    continuations that need only the same margin (issue #4527).
    """
    binding_indent = indent * 2
    return join_preamble(
        entries=tuple(
            f"{binding_indent}_ = {statement}".replace(
                "\n", f"\n{binding_indent}"
            )
            for statement in split_statements(
                content=calls,
                quotes='"',
                line_comment_prefixes=("--",),
            )
        )
    )


@beartype
def _hoist_purescript_imports(*, preamble: str) -> str:
    """Move every ``import ...`` line to the top of *preamble* and
    drop duplicates.

    PureScript rejects ``import`` declarations that appear after any
    other declaration.  Call-binding and ``json_type`` preambles can
    interleave imports with stub declarations (or repeat
    ``import Prelude`` in both halves of a composed preamble); this
    helper restores a single block of imports at the top while
    preserving the relative order of non-import lines.
    """
    return join_preamble(
        entries=imports_first(entries=(preamble,), deduplicate_imports=True)
    )


@beartype
def _build_purescript_call_output(
    *,
    preamble: str,
    decl_part: str,
    calls: str,
    indent: str,
    module_name: str,
) -> str:
    """Build a complete PureScript module string for call mode.

    Ensures ``import Prelude`` is present (needed for ``Unit`` and
    ``unit``), hoists every ``import`` line above the declarations in
    *decl_part*, and wraps the call expressions in a ``let … in unit``
    block.  *decl_part* is an optional newline-prefixed block of
    module-scope declarations to insert before ``main``.
    """
    if import_preamble(code="import Prelude") not in preamble_imports(
        (preamble,)
    ):
        preamble = join_preamble(
            entries=tuple(
                part
                for part in (import_preamble(code="import Prelude"), preamble)
                if part != ""
            )
        )
    preamble = _hoist_purescript_imports(preamble=preamble)
    return (
        f"module {module_name} where\n\n\n"
        + preamble
        + decl_part
        + "\n\n\nmain :: Unit\nmain =\n"
        + indent
        + "let\n"
        + _indent_purescript_let_calls(calls=calls, indent=indent)
        + "\n"
        + indent
        + "in\n"
        + indent
        + "unit"
    )


_INT_BASE: dict[str, Callable[[int], str]] = {
    "DECIMAL": str,
    "HEX": format_integer_hex,
}

_FLOAT_BASE: dict[str, Callable[[float], str]] = {
    "REPR": format_float_repr,
    "SCIENTIFIC": format_float_scientific,
    "FIXED": format_float_fixed,
}

_BYTES_FORMATTERS: dict[
    str,
    Callable[[str], Callable[[bytes], str]],
] = {
    "HEX": _build_purescript_bytes_hex,
    "BASE64": _build_purescript_bytes_base64,
}


# Imports emitted under ``json_type=ARGONAUT_JSON``.  The data flows
# through a single ``jsonParser`` call, so the generated module only
# needs Argonaut's ``Json`` type, the parser entry point, and
# ``Data.Either.fromRight`` for the (statically unreachable) failure arm.
_ARGONAUT_JSON_BODY_PREAMBLE: tuple[str, ...] = (
    import_preamble(code="import Data.Argonaut.Core (Json, jsonNull)"),
    import_preamble(code="import Data.Argonaut.Parser (jsonParser)"),
    import_preamble(code="import Data.Either (fromRight)"),
)


# Sequence/dict/set/ordered-map format definitions used while ``json_type`` is
# active.  The framework still walks the data to produce a formatted
# value, but that string is discarded by
# :func:`_format_purescript_json_declaration` and friends in favor of a
# fresh :func:`format_json_value_text` of the raw data.  These
# format definitions only need to be permissive enough that the format
# pass does not error on heterogeneous data or nulls inside containers.
_ARGONAUT_JSON_SEQUENCE_CONFIG = SequenceFormatConfig(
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

_ARGONAUT_JSON_SET_CONFIG = SetFormatConfig(
    set_open=fixed_open(open_str="["),
    close="]",
    empty_set="[]",
    preamble_lines=(),
    set_opener_template="",
    supports_heterogeneity=True,
    supports_trailing_comma=True,
)

_ARGONAUT_JSON_DICT_CONFIG = DictFormatConfig(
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

_ARGONAUT_JSON_ORDERED_MAP_CONFIG = OrderedMapFormatConfig(
    ordered_map_open=fixed_open(open_str="{"),
    close="}",
    preamble_lines=(),
)


@beartype
def _argonaut_value_body_preamble(
    _types: frozenset[type[object]], _data: Value, /
) -> tuple[str, ...]:
    """Return the ``Data.Argonaut.Core`` import preamble lines."""
    return _ARGONAUT_JSON_BODY_PREAMBLE


@beartype
def _argonaut_parse_expression(*, data: Value) -> str:
    """Render a ``fromRight jsonNull (jsonParser "...")`` expression.

    ``jsonParser`` returns ``Either String Json``.  The literalizer
    always emits a JSON document produced by :func:`json.dumps`, so the
    ``Left`` branch is statically unreachable; ``fromRight jsonNull`` is
    used instead of a partial ``fromRight'`` to keep the generated
    module free of ``unsafePartial``.
    """
    json_text = format_json_value_text(data=data)
    purescript_literal = format_string_backslash_control(
        value=json_text,
        control_char_fmt="\\x{:06x}",
        escape_delete=False,
    )
    return f"fromRight jsonNull (jsonParser {purescript_literal})"


@beartype
def _format_purescript_json_declaration(
    name: str, _value: str, data: Value, _modifiers: frozenset[enum.Enum], /
) -> str:
    """Format a ``Json`` declaration backed by ``jsonParser``."""
    expression = _argonaut_parse_expression(data=data)
    return f"{name} :: Json\n{name} = {expression}"


@beartype
def _format_purescript_json_assignment(
    name: str, _value: str, data: Value, /
) -> str:
    """Format a ``Json`` assignment backed by ``jsonParser``.

    PureScript top-level bindings are immutable, so an
    ``ExistingVariable`` assignment at module scope is just another
    binding.  Emit it with the same ``name :: Json`` signature as the
    declaration form so the rendered file keeps the ``Json`` import
    live and matches the declaration's shape.
    """
    expression = _argonaut_parse_expression(data=data)
    return f"{name} :: Json\n{name} = {expression}"


@beartype
def _format_purescript_json_call_arg(
    raw_value: Value, _formatted: str, /
) -> str:
    """Format a direct call argument as a ``Json`` parse expression.

    PureScript curried calls parenthesize each argument so the inner
    ``fromRight ...`` application is not parsed as additional arguments
    to the outer call.
    """
    return f"({_argonaut_parse_expression(data=raw_value)})"


@beartype
def _reject_negative_zero_call_arg(value: Value, /) -> None:
    """Reject a call argument whose signed zero would not survive."""
    reject_negative_zero(data=value, language_name="PureScript")


_MODULE_NAME = re.compile(
    pattern=r"[A-Z][A-Za-z0-9_]*(?:\.[A-Z][A-Za-z0-9_]*)*"
)


@beartype
@dataclasses.dataclass(frozen=True, kw_only=True)
class PureScript(metaclass=LanguageCls):
    """PureScript language specification.

    The generated output uses custom constructors (``PNull``, ``PBool``,
    ``PList``, ``PDict``, ``PSet``) that are **not** built-in PureScript
    types. To compile the generated code, define a ``Val`` ADT in the
    consuming module:

    .. code-block:: haskell

       import Prelude

       data Tuple a b = Tuple a b

       data Val
           = PNull
           | PBool Boolean
           | PInt Int
           | PFloat Number
           | PStr String
           | PList (Array Val)
           | PDict (Array (Tuple String Val))
           | PSet (Array Val)

    The body preamble automatically emits only the constructors that are
    actually used by the data.

    Args:
        date_format: How to format :class:`datetime.date` values.

            * ``date_formats.ISO`` — ISO 8601 string,
              e.g. ``PStr "2024-01-15"``.

        datetime_format: How to format :class:`datetime.datetime` values.

            * ``datetime_formats.ISO`` — ISO 8601 string,
              e.g. ``PStr "2024-01-15T12:30:00"``.

        module_name: Uppercase-prefixed identifier for wrapped modules.
            Defaults to ``"Check"``.

        type_name: Name of the generated custom type.  Defaults to
            ``"Val"``.

        constructor_prefix: Prefix for generated constructor names.
            Defaults to ``"P"``, producing constructors like ``PNull``,
            ``PBool``, ``PInt``, etc.

        dict_format: ``RECORD`` emits native PureScript records for
            valid string-keyed fields.  The default preserves the
            generated tagged ``Val`` representation.
    """

    format_call_class_scope_stub = default_format_call_stub

    reserved_module_identifiers: ClassVar[frozenset[str]] = frozenset()
    immutable_variable_modifiers: ClassVar[frozenset[enum.Enum]] = frozenset()
    module_name_shares_variable_scope = False
    reserved_variable_identifier_pattern: ClassVar[re.Pattern[str] | None] = (
        None
    )
    reserved_call_parameter_identifiers: ClassVar[frozenset[str]] = frozenset()
    reserved_call_parameter_identifier_pattern: ClassVar[
        re.Pattern[str] | None
    ] = None
    uses_data_keyword_for_algebraic_constructors = True
    accepts_type_name_call_target = True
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
    module_name_must_start_uppercase = True
    max_variable_identifier_length: ClassVar[int | None] = None
    supports_multiline_dict_layout = True
    pools_map_integer_width = True

    # A PureScript value name begins lowercase; a capitalized
    # one is a constructor the parser refuses in this
    # position.  A leading underscore is fine (issue #4525).
    # A wrapped file declares the call target as a function, and a
    # capitalized name is a constructor rather than a function name,
    # so the constructor-target exemption stops there (issue #4525).
    declares_type_name_call_target: ClassVar[bool] = False
    new_variable_name_syntax: ClassVar[NewVariableNameSyntax] = (
        NewVariableNameSyntax.LOWER_ASCII
    )
    # A qualified target names a module, which PureScript spells
    # with an initial capital; the declaration grammar above
    # governs what a wrapped file can declare (issue #4525).
    call_stub_result: ClassVar[CallStubResult | None] = None
    call_literal_syntax: ClassVar[None] = None
    call_target_name_syntax: ClassVar[NewVariableNameSyntax] = (
        NewVariableNameSyntax.ASCII
    )

    format_integer_widened = no_format_integer_widened
    format_integer_beyond_i64 = no_format_integer_beyond_i64
    format_constructor_target: ClassVar["staticmethod[[str], str]"] = (
        staticmethod(identity_constructor_target)
    )
    format_call_variable_assignment = default_format_call_variable_assignment
    sequence_binding_declarations = default_sequence_binding_declarations
    format_call_binding_file_pragmas = no_call_binding_file_pragmas

    leading_preamble = no_leading_preamble
    extension = ".purs"
    pygments_name: ClassVar[str | None] = no_pygments_name
    stringifies_nested_collections = False
    supports_special_floats = True
    supports_variable_names = True
    wrap_in_file_tolerates_pre_indent: ClassVar[bool] = False
    supports_no_variable_wrap_in_file = False
    wraps_data_dependent_preamble_in_body = False
    dict_supports_heterogeneous_values = True
    supports_local_binding_documents = False
    supports_stateful_free_call_consumers = False
    supports_stateful_receiver_result_checks = False
    supports_native_invocations = False
    supports_dotted_calls = True
    has_free_function_calls = True
    reserved_identifiers: ClassVar[frozenset[str]] = frozenset()
    declares_call_parameter_names = True
    reserved_variable_identifiers_case_sensitive: bool = True
    reserved_variable_identifiers: frozenset[str] = frozenset(
        {
            "ado",
            "as",
            "case",
            "class",
            "data",
            "derive",
            "do",
            "else",
            "false",
            "forall",
            "foreign",
            "if",
            "import",
            "in",
            "infix",
            "infixl",
            "infixr",
            "instance",
            "let",
            "module",
            "newtype",
            "of",
            "then",
            "type",
            "where",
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
    supports_standalone_comments_in_wrapped_calls = False
    supports_multi_param_call_wrapper_stub = True
    supports_variadic_calls = False
    supports_dict_literal_as_free_expression = True
    supports_module_name = True
    module_name_case: ClassVar[IdentifierCase] = IdentifierCase.PASCAL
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
    supports_multiline_string_literals = False
    supports_empty_sibling_sequence_type_hints = True
    supports_typed_dict_open = False
    language_id: ClassVar[str] = "purescript"
    variant_metadata: ClassVar[VariantMetadata] = VariantMetadata(
        round_trip_capabilities=frozenset(
            {
                RoundTripCapability.INTERPOLATION_STRINGS,
                RoundTripCapability.CONTROL_STRINGS,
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
        """Date format options for PureScript."""

        ISO = DateFormatConfig(
            formatter=_format_purescript_date_iso,
            type_produced=str,
            preamble_lines=(),
        )

    class DatetimeFormats(DatetimeFormatEnum):
        """Datetime format options for PureScript."""

        ISO = DatetimeFormatConfig(
            formatter=_format_purescript_datetime_iso,
            type_produced=str,
            preamble_lines=(),
        )

        EPOCH = DatetimeFormatConfig(
            formatter=_format_purescript_datetime_epoch,
            type_produced=int,
            preamble_lines=(),
        )

    class BytesFormats(FormatValueMixin[Callable[[bytes], str]], enum.Enum):
        """Bytes formatting options."""

        HEX = enum.member(value=_format_purescript_bytes_hex)
        BASE64 = enum.member(value=_format_purescript_bytes_base64)

        def __call__(self, data: bytes, /) -> str:
            """Format bytes."""
            return self.value(data)

    class SequenceFormats(enum.Enum):
        """Sequence type options for PureScript."""

        LIST = SequenceFormatConfig(
            length_is_part_of_type=False,
            sequence_open=fixed_open(open_str="PList ["),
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
            declared_type="Val",
            narrowed_empty_form=None,
        )

    class SetFormats(enum.Enum):
        """Set type options for PureScript."""

        SET = SetFormatConfig(
            set_open=fixed_open(open_str="PSet ["),
            close="]",
            empty_set=None,
            preamble_lines=(),
            set_opener_template="",
            supports_heterogeneity=True,
            supports_trailing_comma=True,
        )

    class CommentFormats(enum.Enum):
        """Comment style options."""

        DOUBLE_DASH = CommentConfig(
            prefix="--",
            suffix="",
        )
        BLOCK = CommentConfig(
            prefix="{-",
            suffix=NestingCommentSuffix(object=" -}"),
        )

    class DeclarationStyles(enum.Enum):
        """Declaration style options."""

        ASSIGN = DeclarationStyleConfig(
            formatter=variable_declaration_formatter(
                template="{name} = {value}"
            ),
            supports_redefinition=False,
        )

    class DictEntryStyles(enum.Enum):
        """Dict entry style options."""

        DEFAULT = enum.auto()

    class DictFormats(enum.Enum):
        """Dict/map format options."""

        DEFAULT = enum.auto()
        RECORD = enum.auto()

    class EmptyDictKey(enum.Enum):
        """Empty dict key options."""

        ALLOW = enum.auto()

    class FloatFormats(
        FloatSpecialsMixin,
        enum.Enum,
        positive_infinity="PFloat (1.0 / 0.0)",
        negative_infinity="PFloat (-(1.0 / 0.0))",
        nan="PFloat (0.0 / 0.0)",
    ):
        """Float format options."""

        REPR = enum.member(value=_format_purescript_float_repr)
        SCIENTIFIC = enum.member(value=_format_purescript_float_scientific)
        FIXED = enum.member(value=_format_purescript_float_fixed)

    class IntegerFormats(FormatValueMixin[Callable[[int], str]], enum.Enum):
        """Integer format options."""

        DECIMAL = enum.member(value=_format_purescript_integer_decimal)
        HEX = enum.member(value=_format_purescript_integer_hex)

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
        """PureScript call style options."""

        COMMAND = CommandCallStyle(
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

    class JsonTypes(JsonType):
        """JSON value type options for PureScript."""

        ARGONAUT_JSON = "Data.Argonaut.Core.Json"
        """``Data.Argonaut.Core.Json`` -- the dynamic JSON value type
        from the ``argonaut-core`` package.
        """

    json_types = JsonTypes

    class VersionFormats(enum.Enum):
        """Version options for PureScript."""

        V0_15 = enum.auto()

    version_formats = VersionFormats

    modifier_combinations: ClassVar[tuple[ModifierCombination, ...]] = ()
    identifier_cases: ClassVar[tuple[IdentifierCase, ...]] = (
        IdentifierCase.CAMEL,
        IdentifierCase.PASCAL,
    )
    supported_ref_cases: ClassVar[frozenset[IdentifierCase]] = (
        NON_KEBAB_REF_CASES
    )

    def validate_spec_for_data(self, data: Value, /) -> None:
        """Raise if the spec cannot produce valid code for *data*.

        Under :attr:`json_type` the data must round-trip through a JSON
        document, so walk *data* to reject non-string dict keys and
        non-finite floats -- both inputs JSON cannot represent -- and
        negative zero, whose sign ``JSON.stringify`` drops (issue #4543).
        """
        if self.dict_format is type(self.dict_format).RECORD:
            if self._json_type_active:
                msg = "PureScript records cannot be combined with json_type"
                raise UnrepresentableInputError(msg)
            _validate_purescript_native_record(
                data=data, reserved_fields=self.reserved_variable_identifiers
            )
        if self._json_type_active:
            reject_negative_zero(data=data, language_name="PureScript")
            self._validate_json_value(data)

    def _validate_json_value(self, data: Value, /) -> None:
        """Reject inputs that JSON cannot represent under
        ``json_type``.
        """
        match data:
            case bool():
                return
            case float() if math.isinf(data) or math.isnan(data):
                msg = (
                    "PureScript json_type=ARGONAUT_JSON cannot represent "
                    "the special float value "
                    f"{data!r} because JSON has no syntax for NaN or "
                    "infinity."
                )
                raise UnrepresentableSpecialFloatError(msg)
            case OrderedMap() | dict():
                for key, value in data.items():
                    if not isinstance(key, str):
                        msg = (
                            "PureScript json_type=ARGONAUT_JSON can only "
                            "represent dict keys as JSON object "
                            f"strings, not {type(key).__name__}."
                        )
                        raise UnrepresentableInputError(msg)
                    self._validate_json_value(value)
            case list() | set():
                for item in data:
                    self._validate_json_value(item)
            case _:
                return

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def supports_collection_comments(self) -> bool:
        """Whether a comment can sit inside the rendered value.

        ``jsonParser`` is handed one JSON document, and JSON has no
        comments, so a comment written inside
        it would be text the parser refuses.  The comments go
        before the declaration instead (issue #4546).
        """
        return not self._json_type_active

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def _json_type_active(self) -> bool:
        """Return whether PureScript should render via
        ``Data.Argonaut.Core.Json``.
        """
        return self.json_type is not None

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def validate_call_arg(self) -> Callable[[Value], None]:
        """Return call-argument validation for this language.

        Under ``json_type`` an argument is built as the same JSON value
        a declared one is, and that type has no signed zero, so it
        faces the same rejection; ``validate_spec_for_data`` covers
        only the ``literalize`` path (issue #4543).
        """
        if self._json_type_active:
            return _reject_negative_zero_call_arg
        return no_validate_call_arg

    format_call_statement = default_format_call_statement

    def wrap_calls_with_declarations(
        self,
        *,
        declarations: tuple[str, ...],
        calls: str,
        context: FileWrapperContext,
    ) -> str:
        """Wrap declarations and calls in a PureScript module.

        Variable declarations go at module scope before ``main``; call
        expressions are bound inside a ``let … in unit`` block so that
        bare expressions are not required at the top level.
        """
        body_preamble = context.body_preamble
        preamble = join_preamble(entries=body_preamble)
        declaration_block = join_preamble(entries=declarations)
        decl_part = ""
        if declaration_block != "":
            decl_part = "\n" + declaration_block
        return _build_purescript_call_output(
            preamble=preamble,
            decl_part=decl_part,
            calls=calls,
            indent=self.indent,
            module_name=self.module_name,
        )

    @property
    def call_wrapper_entrypoint_name(self) -> str:
        """Return the generated complete-file entry-point name."""
        return "main"

    def wrap_in_file(
        self,
        *,
        content: str,
        context: FileWrapperContext,
    ) -> str:
        """Wrap a PureScript value declaration in a module."""
        variable_name = context.variable_name
        body_preamble = context.body_preamble
        preamble = join_preamble(entries=body_preamble)
        if variable_name == "":
            return _build_purescript_call_output(
                preamble=preamble,
                decl_part="",
                calls=content,
                indent=self.indent,
                module_name=self.module_name,
            )
        # An inference-bound call result contributes its own
        # ``import Prelude`` (for the stub's ``Unit``) on top of any
        # ``import Prelude`` the data already required, and under
        # ``json_type`` the Argonaut imports must also precede the
        # stub declarations; hoist every import to the top of the
        # preamble.
        preamble = _hoist_purescript_imports(preamble=preamble)
        return (
            f"module {self.module_name} where\n\n\n{preamble}\n\n\n{content}"
        )

    wrap_combined_in_file: ClassVar[WrapCombinedInFile] = (
        unsupported_wrap_combined_in_file_static
    )

    date_format: DateFormats = DateFormats.ISO
    datetime_format: DatetimeFormats = DatetimeFormats.ISO
    bytes_format: BytesFormats = BytesFormats.HEX
    sequence_format: SequenceFormats = SequenceFormats.LIST
    set_format: SetFormats = SetFormats.SET
    variable_type_hints: VariableTypeHints = VariableTypeHints.NEVER
    comment_format: CommentFormats = CommentFormats.DOUBLE_DASH
    declaration_style: DeclarationStyles = DeclarationStyles.ASSIGN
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
    call_style: CallStyles = CallStyles.COMMAND
    heterogeneous_strategy: HeterogeneousStrategies = (
        HeterogeneousStrategies.ERROR
    )
    json_type: JsonTypes | None = None
    # ``V0_15`` (PureScript 0.15.x) matches the ``purescript: 0.15.15``
    # pin in the ``lint-haskell-family`` job of
    # ``.github/workflows/lint.yml``; keep them in sync.
    language_version: VersionFormats = VersionFormats.V0_15
    indent: str = "    "
    module_name: str = "Check"
    """Name of the module emitted for wrapped literals and calls."""

    type_name: str = "Val"
    constructor_prefix: str = "P"
    qualified_imports: tuple[tuple[str, str], ...] = ()
    """Module and alias pairs for qualified imports, in emission order."""

    indent_closing_delimiter: ClassVar[bool] = False
    element_separator: ClassVar[str] = ", "
    skip_null_dict_values: ClassVar[bool] = False
    supports_scalar_before_comments: ClassVar[bool] = False
    supports_scalar_inline_comments: ClassVar[bool] = True
    statement_terminator: ClassVar[str] = ""
    static_preamble: ClassVar[Sequence[str]] = ()
    static_body_preamble: ClassVar[Sequence[str]] = ()
    special_float_preamble: ClassVar[tuple[str, ...]] = ()

    def __post_init__(self) -> None:
        """Reject names outside the qualified module syntax."""
        for module, alias in self.qualified_imports:
            if (
                _MODULE_NAME.fullmatch(string=module) is None
                or _MODULE_NAME.fullmatch(string=alias) is None
            ):
                msg = f"Invalid qualified import {module!r} as {alias!r}"
                raise ValueError(msg)

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def call_style_config(self) -> CallStyle:
        """Configuration for the chosen call style."""
        return self.call_style.value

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

    def assignment_declares_binding(self, _data: Value, /) -> bool:
        """Retain whether the configured literal assignment declares a
        name.
        """
        return (
            self._json_type_active
            or self.dict_format is type(self.dict_format).RECORD
        )

    reference_assignment_declares_binding = assignment_declares_binding

    @property
    def call_assignment_declares_binding(self) -> bool:
        """JSON assignments carry a literal-only annotation and parser."""
        return not self._json_type_active

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_variable_assignment(self) -> Callable[[str, str, Value], str]:
        """Format an assignment to an existing variable."""
        if self._json_type_active:
            return _format_purescript_json_assignment
        return variable_formatter(template="{name} = {value}")

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def data_dependent_preamble(self) -> Callable[[Value], tuple[str, ...]]:
        """Return data-dependent preamble lines."""
        return no_data_preamble

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def heterogeneous_behavior(self) -> HeterogeneousBehavior:
        """Return the heterogeneous-behavior config.

        Under :attr:`json_type` heterogeneous scalars all flow through
        the JSON text, so the framework's scalar-uniformity checks are
        skipped.
        """
        if self._json_type_active:
            return dataclasses.replace(
                self.heterogeneous_strategy.value,
                skip_scalar_checks=True,
            )
        if self.dict_format is type(self.dict_format).RECORD:
            return dataclasses.replace(
                NO_HETEROGENEOUS_BEHAVIOR,
                compute_record_shapes=_purescript_native_record_shapes,
                render_record_literal=_purescript_native_record_literal,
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
        """Return stub declarations for a call expression.

        Under :attr:`json_type` the stub's parameter types are ``Json``
        rather than the generated ``Val`` ADT.
        Native-record mode uses independent universally quantified types
        so each ignored argument can have its own native type.
        """
        if self.dict_format is type(self.dict_format).RECORD:
            return _build_purescript_call_stub(type_name=None)
        stub_type_name = "Json"
        if not self._json_type_active:
            stub_type_name = self.type_name
        return _build_purescript_call_stub(type_name=stub_type_name)

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_call_arg(self) -> Callable[[Value, str], str]:
        """Wrap each formatted call argument in parentheses.

        Under :attr:`json_type` the argument is rendered as a ``Json``
        value produced by ``jsonParser`` instead of the framework's
        formatted ``Val`` literal.
        """
        if self._json_type_active:
            return _format_purescript_json_call_arg
        return _purescript_format_call_arg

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

    scalar_preamble: ClassVar[dict[type[object], tuple[str, ...]]] = {}
    scalar_body_preamble: ClassVar[dict[type[object], tuple[str, ...]]] = {}

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def null_literal(self) -> str:
        """Null literal using the configured constructor prefix."""
        return f"{self.constructor_prefix}Null"

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def true_literal(self) -> str:
        """True literal using the configured constructor prefix."""
        if self.dict_format is type(self.dict_format).RECORD:
            return "true"
        return f"{self.constructor_prefix}Bool true"

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def false_literal(self) -> str:
        """False literal using the configured constructor prefix."""
        if self.dict_format is type(self.dict_format).RECORD:
            return "false"
        return f"{self.constructor_prefix}Bool false"

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def _seq_open(self) -> Callable[[list[Value]], str]:
        """Sequence opener built from the configured constructor
        prefix.
        """
        if self.dict_format is type(self.dict_format).RECORD:
            return fixed_open(open_str="[")
        return fixed_open(
            open_str=f"{self.constructor_prefix}List [",
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def sequence_format_config(self) -> SequenceFormatConfig:
        """Configuration for the chosen sequence format."""
        if self._json_type_active:
            return _ARGONAUT_JSON_SEQUENCE_CONFIG
        return dataclasses.replace(
            self.sequence_format.value,
            sequence_open=self._seq_open,
            supports_heterogeneity=(
                self.dict_format is not type(self.dict_format).RECORD
            ),
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def sequence_open(self) -> Callable[[list[Value]], str]:
        """Callable that returns the opening delimiter for a sequence."""
        if self._json_type_active:
            return _ARGONAUT_JSON_SEQUENCE_CONFIG.sequence_open
        return self._seq_open

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def set_format_config(self) -> SetFormatConfig:
        """Configuration for the chosen set format."""
        if self._json_type_active:
            return _ARGONAUT_JSON_SET_CONFIG
        return dataclasses.replace(
            self.set_format.value,
            set_open=fixed_open(
                open_str=f"{self.constructor_prefix}Set [",
            ),
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def _dict_entry(self) -> Callable[[str, Value, str], str]:
        """Shared dict-entry formatter using the configured prefix."""
        return _purescript_dict_entry

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def dict_format_config(self) -> DictFormatConfig:
        """Configuration for dict formatting."""
        if self._json_type_active:
            return _ARGONAUT_JSON_DICT_CONFIG
        if self.dict_format is type(self.dict_format).RECORD:
            return DictFormatConfig(
                dict_open=fixed_open(open_str="{"),
                close="}",
                format_entry=dict_entry_with_separator(
                    separator=": ",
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
                open_str=f"{self.constructor_prefix}Dict [",
            ),
            close="]",
            format_entry=self._dict_entry,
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
        if self.dict_format is type(self.dict_format).RECORD:
            return {
                "HEX": format_bytes_hex,
                "BASE64": format_bytes_base64,
            }[self.bytes_format.name]
        if self.constructor_prefix == "P":
            return self.bytes_format
        return _BYTES_FORMATTERS[self.bytes_format.name](
            self.constructor_prefix
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_date(self) -> Callable[[dt.date], str]:
        """Callable that formats a date as a string literal."""
        if self.dict_format is type(self.dict_format).RECORD:
            return format_date_iso
        if self.constructor_prefix == "P":
            return self.date_format
        return _build_purescript_date_iso(prefix=self.constructor_prefix)

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_datetime(self) -> Callable[[dt.datetime], str]:
        """Callable that formats a datetime as a string literal."""
        base_formatter: Callable[[dt.datetime], str] = self.datetime_format
        if self.dict_format is type(self.dict_format).RECORD:
            return (
                datetime_epoch_formatter(format_integer=self.format_integer)
                if self.datetime_format is type(self.datetime_format).EPOCH
                else format_datetime_iso
            )
        if self.datetime_format is type(self.datetime_format).EPOCH:
            return _build_purescript_datetime_epoch(
                prefix=self.constructor_prefix,
            )
        if self.constructor_prefix == "P":
            return base_formatter
        return _build_purescript_datetime_iso(prefix=self.constructor_prefix)

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_time(self) -> Callable[[dt.time], str]:
        """Callable that formats a time as a string literal."""
        if self.dict_format is type(self.dict_format).RECORD:
            return format_time_iso
        return _build_purescript_time_iso(prefix=self.constructor_prefix)

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_dict_key(self) -> Callable[[str], str]:
        """Render a string key without a value constructor."""
        return _purescript_native_string

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_string(self) -> Callable[[str], str]:
        """Callable that formats a string value as a quoted literal."""
        if self.dict_format is type(self.dict_format).RECORD:
            return _purescript_native_string
        if self.constructor_prefix == "P":
            return _format_purescript_string
        return _build_purescript_str_formatter(
            prefix=self.constructor_prefix,
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_integer(self) -> Callable[[int], str]:
        """Callable that formats an int value as a literal."""
        if self.dict_format is type(self.dict_format).RECORD:
            base = _INT_BASE[self.integer_format.name]

            @beartype
            def _native_integer(value: int, /) -> str:
                """Render a bare native numeric literal."""
                return _purescript_native_integer(value=value, base=base)

            return _native_integer
        if self.constructor_prefix == "P":
            return self.integer_format
        return _build_purescript_integer_formatter(
            prefix=self.constructor_prefix,
            base=_INT_BASE[self.integer_format.name],
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_float(self) -> Callable[[float], str]:
        """Callable that formats a float value as a literal."""
        if self.dict_format is type(self.dict_format).RECORD:
            return _build_purescript_native_float(
                finite=_FLOAT_BASE[self.float_format.name]
            )
        if self.constructor_prefix == "P":
            return self.float_format
        prefix = self.constructor_prefix
        _pos_inf = f"{prefix}Float (1.0 / 0.0)"
        _neg_inf = f"{prefix}Float (-(1.0 / 0.0))"
        _nan_val = f"{prefix}Float (0.0 / 0.0)"
        _float_finite = _build_purescript_float_wrapper(
            prefix=prefix,
            inner=_FLOAT_BASE[self.float_format.name],
        )

        @beartype
        def _format_float_with_specials(value: float, /) -> str:
            """Format a float, handling inf and nan."""
            if math.isinf(value):
                if value < 0:
                    return _neg_inf
                return _pos_inf
            if math.isnan(value):
                return _nan_val
            return _float_finite(value)

        return _format_float_with_specials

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
            return _ARGONAUT_JSON_ORDERED_MAP_CONFIG
        return OrderedMapFormatConfig(
            ordered_map_open=fixed_open(
                open_str=f"{self.constructor_prefix}Dict [",
            ),
            close="]",
            preamble_lines=(),
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_ordered_map_entry(self) -> Callable[[str, Value, str], str]:
        """Callable that formats one ordered-map entry."""
        return self._dict_entry

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_variable_declaration(
        self,
    ) -> Callable[[str, str, Value, frozenset[enum.Enum]], str]:
        """Callable that formats a new variable declaration."""
        if self._json_type_active:
            return _format_purescript_json_declaration
        _base_declaration = self.declaration_style.value.formatter
        if self.dict_format is type(self.dict_format).RECORD:
            return _base_declaration
        _scalar_type = self.type_name

        @beartype
        def _purescript_declaration(
            name: str,
            value: str,
            data: Value,
            _modifiers: frozenset[enum.Enum],
            /,
        ) -> str:
            """Format a variable declaration with type annotation."""
            base = _base_declaration(name, value, data, _modifiers)
            return f"{name} :: {_scalar_type}\n{base}"

        return _purescript_declaration

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_call_variable_declaration(
        self,
    ) -> Callable[[str, str, Value, frozenset[enum.Enum]], str]:
        """Callable that formats a declaration binding a call expression.

        The literal-binding declaration is prepended with a
        ``name :: Type`` annotation derived from the bound value's
        runtime tagged-enum type (``PInt``, ``PStr``, ...); a call
        expression has no such tag, so the annotation is omitted and
        PureScript infers the call's return type instead.
        """
        return self.declaration_style.value.formatter

    @staticmethod
    def format_call_binding_body_preamble() -> tuple[str, ...]:
        """Module-internal preamble lines for an inference-bound call
        result.

        The call stub returns ``Unit`` (``make_widget _ = unit``), so a
        ``wrap_in_file`` scaffold whose top level binds a call result
        must ``import Prelude`` to bring ``Unit`` / ``unit`` into scope.
        The literal binding for the same data needs no such import, so
        this is emitted only on the call-binding path.
        """
        return (import_preamble(code="import Prelude"),)

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def compute_body_preamble(
        self,
    ) -> Callable[[frozenset[type[object]], Value], tuple[str, ...]]:
        """Compute body-preamble lines from the scalar map.

        Under :attr:`json_type` the body preamble is reduced to the
        ``Data.Argonaut.Core``, ``Data.Argonaut.Parser``, and
        ``Data.Either`` imports needed by the ``jsonParser``-backed
        binding, so the custom ``Val`` algebraic type and its
        ``Tuple`` helper are not emitted.
        """
        if self._json_type_active:
            preamble = _argonaut_value_body_preamble
        elif self.dict_format is type(self.dict_format).RECORD:
            preamble = _purescript_native_body_preamble
        else:
            preamble = _build_purescript_body_preamble(
                type_name=self.type_name,
                constructor_prefix=self.constructor_prefix,
                datetime_type_produced=self.datetime_format.value.type_produced,
            )
        imports = tuple(
            import_preamble(code=f"import {module} as {alias}")
            for module, alias in self.qualified_imports
        )
        if len(imports) == 0:
            return preamble

        @beartype
        def _with_qualified_imports(
            types: frozenset[type[object]], data: Value, /
        ) -> tuple[str, ...]:
            """Keep qualified imports inside the generated module."""
            return imports_first(
                entries=(*preamble(types, data), *imports),
                deduplicate_imports=True,
            )

        return _with_qualified_imports


register_json_native_document_fast(language_cls=PureScript)
