"""V language specification."""

import dataclasses
import datetime as dt
import enum
import re
import textwrap
from collections.abc import Callable, Mapping, Sequence
from functools import cached_property, partial
from types import MappingProxyType
from typing import TYPE_CHECKING, ClassVar

from beartype import beartype

from literalizer._formatters.collection_openers import (
    fixed_open,
    make_element_to_type,
)
from literalizer._formatters.format_dates import (
    datetime_epoch_formatter,
    datetime_epoch_seconds,
    format_date_iso,
    format_datetime_epoch,
    format_datetime_iso,
    format_time_iso,
)
from literalizer._formatters.format_entries import (
    dict_entry_with_separator,
    format_bytes_base64,
    passthrough_sequence_entry,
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
    format_integer_binary,
    format_integer_hex,
    format_integer_octal,
    format_integer_underscore,
    make_overflow_fallback_formatter,
    make_unsigned_overflow_fallback,
)
from literalizer._formatters.format_strings import (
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
    nested_record_sequence_type,
)
from literalizer._formatters.type_inference import (
    DictType,
    ListType,
    infer_element_type,
    record_shape_for_dict,
)
from literalizer._heterogeneous import (
    collect_heterogeneous_container_ids,
    collect_sibling_map_wrap_ids,
)
from literalizer._language import (
    NO_CALL_PARAMETER_LIMIT,
    NO_HETEROGENEOUS_BEHAVIOR,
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
    OrderedMapFormatConfig,
    PositionalCallStyle,
    RenderedEmptySequence,
    RenderedRecordLiteral,
    RoundTripCapability,
    SequenceFormatConfig,
    SetFormatConfig,
    StubReturn,
    TrailingCommaConfig,
    VariantMetadata,
    body_preamble_from_scalars,
    default_consumable_ref_value_inhibits_consuming_form,
    default_format_call_arg_ref_identifier_consumable,
    default_format_call_statement,
    default_format_call_stub,
    default_format_call_target,
    default_format_call_variable_assignment,
    default_format_call_variable_declaration,
    default_sequence_binding_declarations,
    default_type_hint_collection_preamble_lines,
    default_validate_call_arg,
    default_wrap_calls_with_declarations,
    default_wrap_combined_in_file,
    identity_call_arg,
    identity_call_ref_identifier,
    identity_constructor_target,
    identity_known_null_ref_identifier,
    no_call_binding_body_preamble,
    no_call_binding_file_pragmas,
    no_compute_call_slot_wrap_ids,
    no_empty_container_literal_overrides,
    no_leading_preamble,
    prepend_body_preamble,
    requires_declared_binding,
)
from literalizer._types import OrderedMap, Scalar, Value
from literalizer.exceptions import (
    NullInCollectionError,
    UnrepresentableInputError,
)

# V interpolates ``$`` and requires an escaped zero byte.
_format_string = make_backslash_string_formatter(
    quote_char="'",
    extra_replacements=[("$", "\\$"), ("\0", "\\x00")],
)


@beartype
@dataclasses.dataclass(frozen=True)
class _VEmptyArrayShape:
    """Uniform empty-array rank and retained fallback-element use."""

    rank: int
    uses_fallback_element_type: bool


@beartype
def _v_empty_array_shape(
    value: Value,
    /,
    *,
    empty_container_overrides: Mapping[int, str | RenderedEmptySequence],
) -> _VEmptyArrayShape | None:
    """Infer an empty array's rank and the types chosen for its leaves."""
    if not isinstance(value, list):
        return None
    if len(value) == 0:
        override = empty_container_overrides.get(id(value))
        uses_fallback = override is None
        if isinstance(override, RenderedEmptySequence):
            uses_fallback = override.uses_fallback_element_type
        return _VEmptyArrayShape(
            rank=1, uses_fallback_element_type=uses_fallback
        )
    shapes = [
        _v_empty_array_shape(
            item, empty_container_overrides=empty_container_overrides
        )
        for item in value
    ]
    ranks = {None if shape is None else shape.rank for shape in shapes}
    if len(ranks) != 1:
        return None
    (rank,) = ranks
    if rank is None:
        return None
    return _VEmptyArrayShape(
        rank=rank + 1,
        uses_fallback_element_type=any(
            shape is not None and shape.uses_fallback_element_type
            for shape in shapes
        ),
    )


@beartype
def _format_v_empty_array_entry(
    original: Value,
    formatted: str,
    /,
    *,
    empty_container_overrides: Mapping[int, str | RenderedEmptySequence],
) -> str:
    """Name the type of nested empty arrays that V cannot infer
    together.
    """
    shape = _v_empty_array_shape(
        original, empty_container_overrides=empty_container_overrides
    )
    if (
        shape is None
        or shape.rank == 1
        or not shape.uses_fallback_element_type
    ):
        return formatted
    return f"{'[]' * shape.rank}{_V_IFACE_NAME}({formatted})"


@beartype
def _format_v_bytes_hex(value: bytes, /) -> str:
    """Format hexadecimal bytes through V's string formatter."""
    return _format_string(value.hex())


@beartype
def _format_v_bytes_base64(value: bytes, /) -> str:
    """Format base64 bytes through V's string formatter."""
    encoded = format_bytes_base64(value)[1:-1]
    return _format_string(encoded)


_V_I32_MIN = -(2**31)  # -2147483648
_V_I32_MAX = 2**31 - 1  # 2147483647

_V_IFACE_NAME = "IVal"
_V_IFACE_DECL = f"interface {_V_IFACE_NAME} {{}}"
_V_NULL_WRAPPED = f"{_V_IFACE_NAME}(unsafe {{ nil }})"

_v_element_to_type = make_element_to_type(
    dict_value_to_type=None,
    str_type="string",
    bool_type="bool",
    int_type="int",
    wide_int_type="i64",
    beyond_i64_type="u64",
    float_type="f64",
    bytes_type="string",
    mixed_numeric_type="string",
    date_type="string",
    datetime_type="string",
    time_type="string",
    list_template="[]{inner}",
    enable_list_type=True,
    dict_type_template=None,
    fallback_value_type=_V_IFACE_NAME,
)


@beartype
def _v_empty_element_uses_fallback(
    element_type: type[object] | ListType | DictType | None,
    /,
) -> bool:
    """Retain whether inference needs the interface-valued leaf type."""
    if isinstance(element_type, ListType):
        return _v_empty_element_uses_fallback(element_type.inner)
    return element_type is None or _v_element_to_type(element_type) is None


@beartype
def _v_narrowed_empty_form(
    siblings: Sequence[list[Value]], /
) -> RenderedEmptySequence:
    """Render a sibling-typed empty array with its inference decision."""
    element_type = infer_element_type(items=siblings[0])
    type_name = None
    if element_type is not None:
        type_name = _v_element_to_type(element_type)
    if type_name is None:
        type_name = _V_IFACE_NAME
    return RenderedEmptySequence(
        code=f"[]{type_name}{{}}",
        uses_fallback_element_type=_v_empty_element_uses_fallback(
            element_type
        ),
    )


@beartype
def _format_v_u64_positive(value: int, /) -> str:
    """Format a positive value outside signed 64-bit range as a V
    ``u64`` typed conversion.
    """
    return f"u64({value})"


@beartype
def _make_v_i64_formatter(
    *,
    base: Callable[[int], str],
) -> Callable[[int], str]:
    """Return a formatter that wraps *base*-formatted values in
    ``i64(...)``.

    Used for values that overflow V's 32-bit ``int`` but fit in ``i64``.
    The inner representation preserves the requested integer format (hex,
    octal, binary, etc.) rather than forcing decimal.
    """

    @beartype
    def _format(value: int, /) -> str:
        """Format *value* as ``i64(<base(value)>)``."""
        return f"i64({base(value)})"

    return _format


@beartype
def _v_collect_ids_needing_wrap(data: Value, /) -> frozenset[int]:
    """Return container ids that need interface-type wrapping in V.

    Extends :func:`collect_heterogeneous_container_ids` with a
    bottom-up traversal that also catches:

    * Empty containers (V requires explicit typed empty literals).
    * Containers with any ``None`` values (V cannot store ``none`` in
      typed collections).
    * Sets with mixed Python types.
    * Containers whose children have mixed V types because some
      children are in wrap_ids and others are not.
    * Maps that are individually homogeneous yet must widen because a
      sibling map at the same slot does
      (:func:`collect_sibling_map_wrap_ids`, issue #2896).
    """
    base_ids = collect_heterogeneous_container_ids(
        data=data
    ) | collect_sibling_map_wrap_ids(data=data)
    wrap_ids: set[int] = set(base_ids)

    @beartype
    def _visit(*, item: Value) -> None:
        """Recursively mark *item* and its containers if wrapping
        needed.
        """
        match item:
            case dict():
                children: list[Value] = list(item.values())
            case list() | set():
                children = list(item)
            case _:
                return
        for child in children:
            _visit(item=child)
        if id(item) in wrap_ids:
            return
        if len(children) == 0 or any(v is None for v in children):
            wrap_ids.add(id(item))
            return
        python_types = {type(v) for v in children if v is not None}
        if len(python_types) > 1:
            wrap_ids.add(id(item))
            return
        container_children = [
            v for v in children if isinstance(v, (list, dict, set))
        ]
        wrapped = [v for v in container_children if id(v) in wrap_ids]
        if 0 < len(wrapped) < len(container_children):
            wrap_ids.add(id(item))

    _visit(item=data)
    return frozenset(wrap_ids)


@beartype
def _build_v_interface_behavior() -> HeterogeneousBehavior:
    """INTERFACE strategy: wrap scalars in ``IVal(...)``."""

    @beartype
    def _compute(data: Value, /) -> frozenset[int]:
        """Return container ids whose scalar children should be
        wrapped.
        """
        return _v_collect_ids_needing_wrap(data)

    @beartype
    def _wrap_scalar(raw_value: Scalar, formatted: str, /) -> str:
        """Wrap a scalar as ``IVal(formatted)`` or the null sentinel."""
        if raw_value is None:
            return _V_NULL_WRAPPED
        return f"{_V_IFACE_NAME}({formatted})"

    @beartype
    def _wrap_non_scalar(_raw_value: Value, formatted: str, /) -> str:
        """Wrap a ref marker or container's formatted form as
        ``IVal(formatted)``.
        """
        return f"{_V_IFACE_NAME}({formatted})"

    return HeterogeneousBehavior(
        skip_scalar_checks=True,
        compute_wrap_ids=_compute,
        wrap_scalar=_wrap_scalar,
        wrap_non_scalar=_wrap_non_scalar,
        wrap_empty_container=None,
        empty_container_literal_overrides=no_empty_container_literal_overrides,
        compute_call_slot_wrap_ids=no_compute_call_slot_wrap_ids,
        dict_open_for_wrap_ids=None,
        widens_nested_maps_by_wrapping_scalars=True,
        widens_unrecordizable_nested_sibling_maps=False,
        render_record_literal=None,
        compute_record_shapes=None,
        render_tuple_literal=None,
        compute_tuple_list_ids=None,
        alias_record_ids=None,
    )


@beartype
def _build_v_interface_preamble(
    *,
    compute_wrap_ids: Callable[[Value], frozenset[int]],
) -> Callable[[Value], tuple[str, ...]]:
    """Emit ``interface IVal {}`` when an interface-wrapped map is used.

    ``INTERFACE`` supplies its broad collector, while ``RECORD`` passes
    the narrower set of maps excluded from record rendering by its
    shared nested-map fallback.
    """

    @beartype
    def _preamble(data: Value, /) -> tuple[str, ...]:
        """Emit ``interface IVal {}`` when any container needs
        wrapping.
        """
        wrap_ids = compute_wrap_ids(data)
        if len(wrap_ids) == 0:
            return ()
        return (_V_IFACE_DECL,)

    return _preamble


@beartype
def _build_v_empty_container_preamble() -> Callable[[Value], tuple[str, ...]]:
    """ERROR strategy: emit ``interface IVal {}`` when empty containers
    will render as ``[]IVal{}`` / ``map[string]IVal{}``.
    """

    @beartype
    def _has_empty_container(*, item: Value) -> bool:
        """Return True if *item* or any descendant is an empty list,
        dict, or set.
        """
        match item:
            case dict():
                return len(item) == 0 or any(
                    _has_empty_container(item=v) for v in item.values()
                )
            case list() | set():
                return len(item) == 0 or any(
                    _has_empty_container(item=v) for v in item
                )
            case _:
                return False

    @beartype
    def _preamble(data: Value, /) -> tuple[str, ...]:
        """Emit ``interface IVal {}`` when an empty collection literal
        will reference it.
        """
        if not _has_empty_container(item=data):
            return ()
        return (_V_IFACE_DECL,)

    return _preamble


@beartype
def _has_null_only_container(*, item: Value) -> bool:
    """Return ``True`` if *item* or a descendant is a non-empty list,
    set, or map whose members are all ``None``.

    Such a container has no element type V can infer: the default
    ``ERROR`` strategy renders each ``None`` member as a bare
    ``unsafe { nil }`` (a ``voidptr``), and a homogeneous ``voidptr``
    collection is rejected by the V/C back end rather than the compiler
    front end (issues #3017 and #3018).
    """
    match item:
        case dict():
            children: list[Value] = list(item.values())
        case list() | set():
            children = list(item)
        case _:
            return False
    if len(children) > 0 and all(child is None for child in children):
        return True
    return any(_has_null_only_container(item=child) for child in children)


@beartype
def _v_call_preamble_stub(
    parts: Sequence[str],
    params: Sequence[str],
    stub_return: StubReturn,
    _args: Sequence[Value],
    /,
    *,
    indent: str,
) -> tuple[str, ...]:
    """Return V preamble stub declarations for a call name.

    Includes ``interface ICallArg_ {}`` in every result so that
    duplicate copies can be dropped when multiple stubs are combined.
    For dotted targets like ``app.client.fetch``, one struct per
    prefix level is emitted together with the method declaration.
    Methods use fixed-arity interface parameters: the pinned V compiler
    tries to convert interface-backed array elements to ``ICallArg_``
    when such arrays are passed to variadic methods (issue #5730).
    """
    iface = "interface ICallArg_ {}"

    if len(parts) == 1:
        if stub_return is StubReturn.VOID:
            return (iface, f"fn {parts[0]}(args ...ICallArg_) {{}}")
        return (
            iface,
            f"fn {parts[0]}(args ...ICallArg_) ICallArg_ {{ return 0 }}",
        )

    @beartype
    def _cap_type(name: str, /) -> str:
        """Return *name* with an upper-case first letter and ``Type_``
        suffix.
        """
        return name[0].upper() + name[1:] + "Type_"

    root = parts[0]
    method = parts[-1]
    fields = parts[1:-1]
    if len(fields) > 0:
        receiver_type = _cap_type(fields[-1])
    else:
        receiver_type = _cap_type(root)

    method_params = ", ".join(f"arg{i} ICallArg_" for i in range(len(params)))
    if stub_return is StubReturn.VOID:
        method_line = f"fn (r {receiver_type}) {method}({method_params}) {{}}"
    else:
        method_line = (
            f"fn (r {receiver_type}) {method}({method_params})"
            f" ICallArg_ {{ return 0 }}"
        )

    lines: list[str] = [iface, f"struct {receiver_type} {{}}", method_line]

    if len(fields) > 0:
        prev_type = receiver_type
        for i in range(len(fields) - 2, -1, -1):
            curr_type = _cap_type(fields[i])
            field = fields[i + 1]
            lines.append(
                f"struct {curr_type} {{\n{indent}{field} {prev_type}\n}}"
            )
            prev_type = curr_type
        root_type = _cap_type(root)
        lines.append(
            f"struct {root_type} {{\n{indent}{fields[0]} {prev_type}\n}}"
        )

    return tuple(lines)


@beartype
def _v_call_stub(
    parts: Sequence[str],
    _params: Sequence[str],
    _stub_return: StubReturn,
    _args: Sequence[Value],
    /,
) -> tuple[str, ...]:
    """Return V body-level variable stubs for a call name.

    For dotted targets the root variable is declared inside ``fn main``
    so it is in scope when the call expression is evaluated.  Simple
    one-part targets are declared at file level (preamble) and need no
    body stub.
    """
    if len(parts) == 1:
        return ()
    root = parts[0]
    root_type = root[0].upper() + root[1:] + "Type_"
    return (f"{root} := {root_type}{{}}",)


# The ``RECORD`` strategy supports only auto ``Record0``/``Record1``/...
# names (no ``record_shape_names``, consistent with the other non-Rust
# ports), so the shared renderer always gets an empty custom-name
# mapping.
_V_NO_RECORD_SHAPE_NAMES: Mapping[frozenset[str], str] = MappingProxyType[
    frozenset[str], str
](
    mapping={},
)

# V scalar type for a record field, keyed by the value's exact Python
# type.  ``bool`` and ``int`` are not here (they have dedicated handling
# -- ``bool`` matches before ``int`` and an integer is sized by its own
# magnitude).  ``None`` renders as ``unsafe { nil }``, whose V type is
# ``voidptr``.  A ``bytes`` value renders as a hex/base64 string and
# every date/datetime/time format V supports renders a string, so they
# all map to ``string``; an ``EPOCH`` datetime is converted to its
# epoch integer before this lookup is reached, so the ``datetime`` entry
# only ever resolves an ISO datetime.
_V_SCALAR_FIELD_TYPE: Mapping[type[object], str] = MappingProxyType(
    mapping={
        type(None): "voidptr",
        float: "f64",
        str: "string",
        bytes: "string",
        dt.date: "string",
        dt.datetime: "string",
        dt.time: "string",
    },
)


@beartype
def _v_int_field_type(value: int, /) -> str:
    """Return the V ``struct`` field type for an integer record field.

    Mirrors the literal :attr:`V.format_integer` emits: a value inside
    signed 32-bit range is a bare literal typed ``int``; a value only
    inside signed 64-bit range is wrapped ``i64(...)`` and is therefore
    ``i64``; a positive value beyond signed 64-bit range is wrapped
    ``u64(...)`` and is therefore ``u64`` (a negative value beyond
    signed 64-bit range raises at format time, so that side is never
    reached here).
    """
    if _V_I32_MIN <= value <= _V_I32_MAX:
        return "int"
    if I64_MIN <= value <= I64_MAX:
        return "i64"
    return "u64"


@beartype
def _v_inner_type(items: list[Value], /) -> str:
    """Return the V element type a homogeneous *items* list compiles
    to.

    A non-empty homogeneous list is the only kind that reaches here: a
    heterogeneous one raises before the preamble is built (V has no
    unwrapped heterogeneous container under ``RECORD``).  The shared
    element-type inference resolves the common Python element type (an
    ``int`` outside signed 32-bit range widens to the ``i64`` the value
    formatter casts every element to), and an empty list -- the one
    ``None`` case still reachable here (e.g. ``record_sequence``'s
    empty ``tags``) -- falls back to the empty-collection element type
    ``IVal``, exactly matching the ``[]IVal{}`` literal the value
    formatter emits.
    """
    inner = infer_element_type(items=items)
    resolved = None
    if inner is not None:
        resolved = _v_element_to_type(inner)
    if resolved is not None and resolved != "":
        return resolved
    return _V_IFACE_NAME


@beartype
def _v_ordered_map_field_inner_type(
    items: list[Value],
    /,
    *,
    record_name_for_value: Callable[[Value], str | None],
    normalize_value: Callable[[Value], Value],
) -> str:
    """Resolve nested collection fields using their rendered record names.

    Maps and lists retain their structural types, while native
    record leaves keep their generated nominal names. Scalar leaves use
    the shared pooled inference for integer widths.
    """
    names = {record_name_for_value(item) for item in items}
    if len(names) == 1 and None not in names:
        return f"{next(iter(names))}"
    if len(names) > 1 and None not in names:
        message = (
            "V cannot represent ordered-map values with multiple "
            "native record types under the RECORD heterogeneous "
            "strategy"
        )
        raise UnrepresentableInputError(message)
    if len(items) > 0 and all(isinstance(item, dict) for item in items):
        values = [
            value
            for item in items
            if isinstance(item, dict)
            for value in item.values()
        ]
        inner = _v_ordered_map_field_inner_type(
            values,
            record_name_for_value=record_name_for_value,
            normalize_value=normalize_value,
        )
        return f"map[string]{inner}"
    if len(items) > 0 and all(isinstance(item, list) for item in items):
        values = [
            value for item in items if isinstance(item, list) for value in item
        ]
        inner = _v_ordered_map_field_inner_type(
            values,
            record_name_for_value=record_name_for_value,
            normalize_value=normalize_value,
        )
        return f"[]{inner}"
    return _v_inner_type([normalize_value(item) for item in items])


@beartype
def _v_record_field_identifier(key: str, /) -> str:
    """Return the V ``struct`` member name for a dict *key*.

    V member identifiers are the dict keys verbatim (no case
    conversion), matching the ``Record0{ id: 1, ... }`` literal form.
    The compiler holds a field name to snake case: it refuses an
    uppercase letter, and refuses a leading underscore on anything
    longer than the blank name (issue #4505).
    """
    if key != "_" and key.startswith("_"):
        msg = (
            f"V cannot represent the dict key {key!r} as a struct field "
            "name: a field name cannot start with an underscore"
        )
        raise UnrepresentableInputError(msg)
    if any(character.isupper() for character in key):
        msg = (
            f"V cannot represent the dict key {key!r} as a struct field "
            "name: a field name cannot contain uppercase letters"
        )
        raise UnrepresentableInputError(msg)
    return key


@beartype
def _v_record_literal(
    name: str,
    fields: Sequence[RecordLiteralField],
    /,
) -> RenderedRecordLiteral:
    """Render a V ``Name{ field: value, ... }`` struct literal as
    structured pieces for the shared compact/multiline layout code.

    A trailing comma after the last field is valid in a V struct
    literal, so the language-wide trailing-comma config applies
    unchanged in the multiline form.
    """
    return RenderedRecordLiteral(
        head=f"{name}{{",
        entries=tuple(
            f"{field.identifier}: {field.formatted}" for field in fields
        ),
        closer="}",
        compact_pad=" ",
    )


@beartype
def _build_v_record_preamble(
    *,
    record_preamble: Callable[[Value], tuple[str, ...]],
    interface_preamble: Callable[[Value], tuple[str, ...]],
) -> Callable[[Value], tuple[str, ...]]:
    """Build the ``RECORD``-strategy ``data_dependent_preamble``.

    Composes the ``interface IVal {}`` line (emitted for an empty
    collection or a nested map excluded from record rendering) followed by
    generated
    ``struct`` declarations.  The interface precedes declarations so a
    declared field may name ``[]IVal`` or ``map[string]IVal``.
    """
    empty_container_preamble = _build_v_empty_container_preamble()

    @beartype
    def _record_pre(data: Value, /) -> tuple[str, ...]:
        """Return the ``interface IVal {}`` line (when needed) plus the
        ``struct`` declarations.
        """
        return tuple(
            dict.fromkeys(
                (
                    *empty_container_preamble(data),
                    *interface_preamble(data),
                    *record_preamble(data),
                ),
            ),
        )

    return _record_pre


# Work around https://github.com/astral-sh/ty/issues/4573.
if TYPE_CHECKING:
    _BytesEnumMember = enum.member[Callable[[bytes], str]]
else:
    _BytesEnumMember = enum.member


@beartype
@dataclasses.dataclass(frozen=True, kw_only=True)
class V(metaclass=LanguageCls):
    """V language specification.

    Args:
        declaration_style: How to declare variables.

            * ``declaration_styles.ASSIGN`` — immutable short
              declaration, e.g. ``x := value``.
            * ``declaration_styles.MUT`` — mutable short
              declaration, e.g. ``mut x := value``.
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
    declares_type_name_call_target = False
    dotted_call_root_shares_entrypoint_namespace = True
    reserved_bare_call_target_identifiers: ClassVar[frozenset[str]] = (
        frozenset()
    )
    reserved_call_target_head_identifiers: ClassVar[frozenset[str]] = (
        frozenset({"literalizer_ref_value"})
    )
    contextual_call_target_identifiers: ClassVar[frozenset[str]] = frozenset()
    call_parameter_shadowing = CallParameterShadowing.ALLOWED
    reserved_call_target_keywords_case_sensitive = True
    module_name_must_start_uppercase = False
    max_variable_identifier_length: ClassVar[int | None] = None
    supports_multiline_dict_layout = True
    pools_map_integer_width = True

    format_call_variable_declaration = default_format_call_variable_declaration
    format_call_variable_assignment = default_format_call_variable_assignment
    format_constructor_target: ClassVar["staticmethod[[str], str]"] = (
        staticmethod(identity_constructor_target)
    )
    sequence_binding_declarations = default_sequence_binding_declarations
    format_call_binding_body_preamble = no_call_binding_body_preamble
    format_call_binding_file_pragmas = no_call_binding_file_pragmas

    leading_preamble = no_leading_preamble
    extension = ".v"
    pygments_name = "v"
    stringifies_nested_collections = False
    supports_special_floats = True
    supports_variable_names = True
    supports_no_variable_wrap_in_file = False
    wraps_data_dependent_preamble_in_body = False
    dict_supports_heterogeneous_values = False
    supports_local_binding_documents = False
    supports_stateful_free_call_consumers = False
    supports_stateful_receiver_result_checks = True
    supports_native_invocations = False
    supports_dotted_calls = True
    has_free_function_calls = True
    reserved_identifiers: ClassVar[frozenset[str]] = frozenset()
    new_variable_name_syntax: ClassVar[NewVariableNameSyntax] = (
        NewVariableNameSyntax.LOWER_SNAKE_ASCII
    )
    call_stub_result: ClassVar[CallStubResult | None] = None
    call_literal_syntax: ClassVar[None] = None
    call_target_name_syntax: ClassVar[NewVariableNameSyntax] = (
        NewVariableNameSyntax.LOWER_SNAKE_OR_TYPE_ASCII
    )
    declares_call_parameter_names = True
    reserved_variable_identifiers_case_sensitive: bool = True
    reserved_variable_identifiers: frozenset[str] = frozenset(
        {
            "__global",
            "literalizer_ref_value",
            "as",
            "asm",
            "assert",
            "atomic",
            "break",
            "const",
            "continue",
            "defer",
            "dump",
            "else",
            "enum",
            "exit",
            "false",
            "fn",
            "for",
            "go",
            "goto",
            "if",
            "import",
            "in",
            "interface",
            "is",
            "isreftype",
            "lock",
            "match",
            "module",
            "mut",
            "nil",
            "none",
            "or",
            "panic",
            "print",
            "println",
            "pub",
            "return",
            "rlock",
            "select",
            "shared",
            "sizeof",
            "spawn",
            "static",
            "struct",
            "true",
            "type",
            "typeof",
            "union",
            "unsafe",
            "unwrap",
            "volatile",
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
    supports_multiline_string_literals = False
    supports_empty_sibling_sequence_type_hints = True
    supports_typed_dict_open = False
    language_id: ClassVar[str] = "v"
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
        """Date format options for V."""

        ISO = DateFormatConfig(
            formatter=format_date_iso, type_produced=str, preamble_lines=()
        )

    class DatetimeFormats(DatetimeFormatEnum):
        """Datetime format options for V."""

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

        HEX = _BytesEnumMember(value=_format_v_bytes_hex)
        BASE64 = _BytesEnumMember(value=_format_v_bytes_base64)

        def __call__(self, data: bytes, /) -> str:
            """Format bytes."""
            return self.value(data)

    class SequenceFormats(enum.Enum):
        """Sequence type options for V."""

        ARRAY = SequenceFormatConfig(
            length_is_part_of_type=False,
            sequence_open=fixed_open(open_str="["),
            close="]",
            supports_heterogeneity=False,
            single_element_trailing_comma=False,
            single_element_template=None,
            supports_trailing_comma=True,
            empty_sequence=f"[]{_V_IFACE_NAME}{{}}",
            preamble_lines=(),
            format_entry=passthrough_sequence_entry,
            typed_opener_fallback=None,
            uses_typed_literal_for_scalars=False,
            requires_uniform_record_shapes=False,
            declared_type=None,
            narrowed_empty_form=_v_narrowed_empty_form,
        )

    class SetFormats(enum.Enum):
        """Set type options for V."""

        ARRAY = SetFormatConfig(
            set_open=fixed_open(open_str="["),
            close="]",
            empty_set=f"[]{_V_IFACE_NAME}{{}}",
            preamble_lines=(),
            set_opener_template="",
            supports_heterogeneity=False,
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

        ASSIGN = DeclarationStyleConfig(
            formatter=variable_declaration_formatter(
                template="{name} := {value}"
            ),
            supports_redefinition=False,
        )
        MUT = DeclarationStyleConfig(
            formatter=variable_declaration_formatter(
                template="mut {name} := {value}"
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
        positive_infinity="math.inf(1)",
        negative_infinity="math.inf(-1)",
        nan="math.nan()",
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

        SINGLE = enum.auto()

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

        NEWLINE = enum.auto()

    statement_terminator_styles = StatementTerminatorStyles

    class CallStyles(enum.Enum):
        """V call style options."""

        POSITIONAL = PositionalCallStyle(
            arg_separator=", ", parenthesize_each_arg=False
        )

    call_styles = CallStyles

    class Modifiers(enum.Enum):
        """C++/Java/C#-style declaration modifiers: this language has none."""

    modifiers = Modifiers

    class HeterogeneousStrategies(enum.Enum):
        """Heterogeneous-scalar strategy options for V."""

        ERROR = enum.auto()
        """Raise on heterogeneous scalar collections (default).

        V is statically typed and rejects unwrapped heterogeneous
        collections, so the default refuses to render them rather than
        emit code the V compiler will not accept.  Callers that want
        to materialize such data must opt in to ``INTERFACE`` or
        ``RECORD``.

        Still emits ``interface IVal {}`` when the data contains an
        empty list, dict, or set, because the empty-literal rendering
        (``[]IVal{}`` / ``map[string]IVal{}``) references it regardless
        of strategy.
        """

        INTERFACE = enum.auto()
        """Wrap heterogeneous scalars and null values with ``IVal(...)``
        and emit ``interface IVal {}`` in the file preamble.
        """

        RECORD = enum.auto()
        """Render each record-shaped dict (non-empty, string-keyed) as a
        generated file-scope ``struct`` plus a matching
        ``Record0{ field: value, ... }`` literal, so a dict may mix
        scalars and containers that a homogeneous ``map[string]V``
        cannot.

        The behavior and preamble are resolved per instance from
        :attr:`_record_strategy` (the shared record behavior needs the
        per-instance renderer, so it cannot be stored on the enum
        member).
        """

    heterogeneous_strategies = HeterogeneousStrategies

    class JsonTypes(JsonType):
        """Empty: this language has no JSON value-type variants."""

    json_types = JsonTypes

    class BoolFormats(enum.Enum):
        """Empty: this language has no alternative boolean formats."""

    bool_formats = BoolFormats

    class VersionFormats(enum.Enum):
        """Version options for V."""

        V0_4 = enum.auto()

    version_formats = VersionFormats

    modifier_combinations: ClassVar[tuple[ModifierCombination, ...]] = ()
    identifier_cases: ClassVar[tuple[IdentifierCase, ...]] = (
        IdentifierCase.SNAKE,
    )
    supported_ref_cases: ClassVar[frozenset[IdentifierCase]] = frozenset(
        {IdentifierCase.SNAKE}
    )

    def validate_spec_for_data(self, data: Value, /) -> None:
        """Reject shapes V's default strategy cannot type.

        A non-empty list, set, or map whose members are all ``None`` has
        no element type to infer.  Under the default ``ERROR`` strategy
        its members render as bare ``unsafe { nil }`` and the V/C back end
        rejects the result (issues #3017 and #3018), so the shape is
        refused up front.  The ``INTERFACE`` strategy wraps such nulls in
        ``IVal(...)`` and the ``RECORD`` strategy fields them, so those
        strategies keep rendering.
        """
        if (
            self.heterogeneous_strategy
            is not type(self.heterogeneous_strategy).ERROR
        ):
            return
        if _has_null_only_container(item=data):
            msg = (
                "V cannot infer an element type for a collection whose "
                "members are all null; remove the nulls or select the "
                "INTERFACE or RECORD heterogeneous strategy."
            )
            raise NullInCollectionError(msg)

    validate_call_arg = default_validate_call_arg

    format_call_statement = default_format_call_statement

    wrap_calls_with_declarations = default_wrap_calls_with_declarations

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
        """Wrap a V declaration in ``fn main()``."""
        variable_name = context.variable_name
        body_preamble = context.body_preamble
        content = prepend_body_preamble(
            content=content,
            body_preamble=body_preamble,
        )
        indented = textwrap.indent(text=content, prefix=self.indent)
        use_line = ""
        if variable_name != "":
            use_line = f"\n{self.indent}_ = {variable_name}"
        return f"\nfn main() {{\n{indented}{use_line}\n}}"

    wrap_combined_in_file = default_wrap_combined_in_file

    date_format: DateFormats = DateFormats.ISO
    datetime_format: DatetimeFormats = DatetimeFormats.ISO
    bytes_format: BytesFormats = BytesFormats.HEX
    sequence_format: SequenceFormats = SequenceFormats.ARRAY
    set_format: SetFormats = SetFormats.ARRAY
    variable_type_hints: VariableTypeHints = VariableTypeHints.NEVER
    comment_format: CommentFormats = CommentFormats.DOUBLE_SLASH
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
    string_format: StringFormats = StringFormats.SINGLE
    trailing_comma: TrailingCommas = TrailingCommas.YES
    statement_terminator_style: StatementTerminatorStyles = (
        StatementTerminatorStyles.NEWLINE
    )
    heterogeneous_strategy: HeterogeneousStrategies = (
        HeterogeneousStrategies.ERROR
    )
    record_struct_name_prefix: str = "Record"
    # Keep in sync with the pinned V release downloaded by the
    # ``Install V`` step of the ``lint-v`` job in
    # ``.github/workflows/lint.yml``: the pinned ``weekly.2026.08``
    # release is ``>=`` this ``V0_4`` default, so the fixture gate
    # runs under a compiler that accepts the declared language
    # version.  (The ``0.5.1`` stable is too old: it emits broken C
    # for the interface-strategy float fixtures.)
    language_version: VersionFormats = VersionFormats.V0_4
    indent: str = "\t"
    call_style: CallStyles = CallStyles.POSITIONAL

    null_literal: ClassVar[str] = "unsafe { nil }"
    true_literal: ClassVar[str] = "true"
    false_literal: ClassVar[str] = "false"
    indent_closing_delimiter: ClassVar[bool] = False
    element_separator: ClassVar[str] = ", "
    skip_null_dict_values: ClassVar[bool] = False
    supports_collection_comments: ClassVar[bool] = True
    supports_scalar_before_comments: ClassVar[bool] = False
    supports_scalar_inline_comments: ClassVar[bool] = True
    statement_terminator: ClassVar[str] = ";"
    static_preamble: ClassVar[Sequence[str]] = ()
    unresolved_reference_preamble: ClassVar[tuple[str, ...]] = (
        (
            "fn literalizer_ref_value[T](value T) T {\n"
            "    $if T is $array_dynamic || T is $map {\n"
            "        return value.clone()\n"
            "    } $else {\n"
            "        return value\n"
            "    }\n"
            "}"
        ),
    )
    static_body_preamble: ClassVar[Sequence[str]] = ()
    special_float_preamble: ClassVar[tuple[str, ...]] = ("import math",)

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def call_style_config(self) -> CallStyle:
        """Return the active call-style configuration."""
        return self.call_style.value

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_string(self) -> Callable[[str], str]:
        """Format a string value as a quoted literal."""
        return _format_string

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_sequence_entry(self) -> Callable[[Value, str], str]:
        """Return the ordinary sequence-entry formatter."""
        return passthrough_sequence_entry

    def format_sequence_entry_with_context(
        self,
        original: Value,
        formatted: str,
        /,
        *,
        empty_container_overrides: Mapping[int, str | RenderedEmptySequence],
    ) -> str:
        """Use retained empty types when an entry needs an explicit
        rank.
        """
        if self.heterogeneous_strategy.name == "ERROR":
            return _format_v_empty_array_entry(
                original,
                formatted,
                empty_container_overrides=empty_container_overrides,
            )
        return self.format_sequence_entry(original, formatted)

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_set_entry(self) -> Callable[[Value, str], str]:
        """Format a set entry."""
        return passthrough_sequence_entry

    assignment_declares_binding = requires_declared_binding
    reference_assignment_declares_binding = assignment_declares_binding
    call_assignment_declares_binding = False

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_variable_assignment(self) -> Callable[[str, str, Value], str]:
        """Format an assignment to an existing variable."""
        return variable_formatter(template="{name} = {value}")

    def _v_epoch_normalized(self, value: Value, /) -> Value:
        """Return *value* with every ``datetime.datetime`` replaced by
        its epoch-second integer when the active datetime format renders
        epochs (``EPOCH``), descending through lists and ordered maps so a
        datetime
        element is typed like the integer literal the value formatter
        emits for it rather than as the ``string`` the generic resolver
        would map ``datetime.datetime`` to.

        A plain ``datetime.date`` / ``datetime.time`` (which always
        renders as a string) and every non-datetime value pass through
        unchanged; the list walk runs for every list field, so the
        branch is exercised independently of the datetime format.
        """
        match value:
            case dt.datetime() if (
                self.datetime_format.value.type_produced is int
            ):
                return datetime_epoch_seconds(value=value)
            case list():
                return [self._v_epoch_normalized(item) for item in value]
            case OrderedMap():
                return OrderedMap(
                    {
                        key: self._v_epoch_normalized(item)
                        for key, item in value.items()
                    }
                )
            case _:
                return value

    def _v_type_for_value(self, value: Value, /) -> str:
        """Return the V type the rendered literal for *value* compiles
        to.

        A scalar maps to its V type, with an integer sized by its own
        magnitude to match the rendered literal (``int`` / the
        ``i64(...)``-wrapped ``i64`` / the ``u64(...)``-wrapped ``u64``)
        and an ``EPOCH`` datetime rendered as -- and sized like -- its
        epoch integer (a list of ``EPOCH`` datetimes likewise compiles
        to ``[]int`` / ``[]i64``), while every other
        date/datetime/time/bytes format renders a string and ``None``
        renders ``unsafe { nil }`` (a ``voidptr``).  A list compiles to
        ``[]`` of its element type (an empty list to ``[]IVal``,
        matching the ``[]IVal{}`` empty literal).

        An ordered map compiles to ``map[string]`` of its value type,
        inferred independently of other record fields. A plain nested
        map excluded from record rendering by the shared
        sibling-map fallback is instead typed as ``map[string]IVal`` by
        :meth:`_v_record_field_type`.
        """
        value = self._v_epoch_normalized(value)
        match value:
            case bool():
                return "bool"
            case int():
                return _v_int_field_type(value)
            case list():
                inner = _v_ordered_map_field_inner_type(
                    value,
                    record_name_for_value=self._record_strategy.record_name_for_value,
                    normalize_value=self._v_epoch_normalized,
                )
                return f"[]{inner}"
            case OrderedMap():
                inner = _v_ordered_map_field_inner_type(
                    list(value.values()),
                    record_name_for_value=self._record_strategy.record_name_for_value,
                    normalize_value=self._v_epoch_normalized,
                )
                return f"map[string]{inner}"
            case _:
                scalar_type = _V_SCALAR_FIELD_TYPE.get(type(value))
                if scalar_type is not None and scalar_type != "":
                    return scalar_type
                return _V_IFACE_NAME

    def _v_record_field_type(self, request: RecordFieldType, /) -> str:
        """Return the V ``struct`` field type for a record field.

        A field whose value is itself a nested record-shaped dict uses
        that record's generated name; a field whose value is a
        non-empty list of record-shaped dicts of one shared shape is
        typed ``[]RecordN`` (the element struct name the shared strategy
        resolves, which V infers from the ``[RecordN{...}, ...]``
        literal).  Every other value is typed structurally by
        :meth:`_v_type_for_value`.
        """
        if request.record_name is not None:
            return request.record_name
        if request.element_record_name is not None:
            return f"[]{request.element_record_name}"
        if (
            isinstance(request.value, dict)
            and not isinstance(request.value, OrderedMap)
            and record_shape_for_dict(value=request.value) is not None
        ):
            return f"map[string]{_V_IFACE_NAME}"
        return self._v_type_for_value(request.value)

    def _v_render_record_declaration(
        self,
        name: str,
        fields: Sequence[RecordDeclarationField],
        /,
    ) -> str:
        """Render a V ``struct Name { ... }`` with one
        newline-separated ``field Type`` per line.

        V struct fields are newline-separated (no terminator), matching
        the file-scope ``struct`` declarations
        :func:`_v_call_preamble_stub` already emits.  The block is
        emitted at file scope by the data-dependent preamble (each V
        fixture is compiled on its own, so file-scope ``struct``
        declarations never collide across cases).
        """
        lines = [f"struct {name} {{"]
        lines += [
            f"{self.indent}{field.identifier} {field.type_name}"
            for field in fields
        ]
        lines.append("}")
        return "\n".join(lines)

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def _record_renderer(self) -> RecordRenderer:
        """V syntax hooks for the ``RECORD`` strategy."""
        return RecordRenderer(
            name_prefix=self.record_struct_name_prefix,
            record_shape_names=_V_NO_RECORD_SHAPE_NAMES,
            field_identifier=_v_record_field_identifier,
            field_identifier_key=identity_field_identifier_key,
            field_type=self._v_record_field_type,
            render_declaration=self._v_render_record_declaration,
            render_literal=_v_record_literal,
            field_type_names_nested_records=True,
            suppressed_custom_names=frozenset(),
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def _record_strategy(self) -> ActiveRecordStrategy:
        """Behavior + ``struct``-declaration preamble for ``RECORD``."""
        strategy = build_record_strategy(
            renderer=self._record_renderer,
            widen_unrecordizable_nested_sibling_maps=True,
            derecordized_map_open=None,
        )
        interface_behavior = _build_v_interface_behavior()
        return dataclasses.replace(
            strategy,
            behavior=dataclasses.replace(
                strategy.behavior,
                wrap_scalar=interface_behavior.wrap_scalar,
                wrap_non_scalar=interface_behavior.wrap_non_scalar,
                widens_nested_maps_by_wrapping_scalars=True,
            ),
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def data_dependent_preamble(self) -> Callable[[Value], tuple[str, ...]]:
        """Return data-dependent preamble lines for the chosen strategy.

        ``RECORD`` emits the ``interface IVal {}`` line (when an empty
        container references it) followed by one ``struct`` declaration
        per record shape; ``INTERFACE`` emits the interface when any
        container needs wrapping; ``ERROR`` emits the interface only
        for an empty-collection literal.
        """
        match self.heterogeneous_strategy.name:
            case "RECORD":
                return _build_v_record_preamble(
                    record_preamble=self._record_strategy.preamble,
                    interface_preamble=_build_v_interface_preamble(
                        compute_wrap_ids=(
                            self._record_strategy.behavior.compute_wrap_ids
                        ),
                    ),
                )
            case "INTERFACE":
                return _build_v_interface_preamble(
                    compute_wrap_ids=_v_collect_ids_needing_wrap,
                )
            case _:
                return _build_v_empty_container_preamble()

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def heterogeneous_behavior(self) -> HeterogeneousBehavior:
        """Return the heterogeneous-behavior config for the chosen
        strategy.

        ``RECORD`` resolves to the shared record behavior (its value
        needs the per-instance renderer, so it cannot be stored on the
        enum member); ``INTERFACE`` wraps scalars in ``IVal(...)``;
        ``ERROR`` raises on unwrapped heterogeneous collections.
        """
        match self.heterogeneous_strategy.name:
            case "RECORD":
                return self._record_strategy.behavior
            case "INTERFACE":
                return _build_v_interface_behavior()
            case _:
                return NO_HETEROGENEOUS_BEHAVIOR

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def call_data_dependent_preamble(
        self,
    ) -> Callable[[Value], tuple[str, ...]]:
        """Infer record declarations from the complete composition
        input.
        """
        preamble = self.data_dependent_preamble
        compute_shapes = self.heterogeneous_behavior.compute_record_shapes

        @beartype
        def _preamble(data: Value, /) -> tuple[str, ...]:
            """Keep declaration-only records alongside generic
            interfaces.
            """
            if compute_shapes is not None:
                _ = compute_shapes(data)
            return preamble(data)

        return _preamble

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
        return _v_call_stub

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_call_preamble_stub(
        self,
    ) -> Callable[
        [Sequence[str], Sequence[str], StubReturn, Sequence[Value]],
        tuple[str, ...],
    ]:
        """Return file-scope stubs for a call expression."""
        return partial(_v_call_preamble_stub, indent=self.indent)

    format_call_target = default_format_call_target

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_call_ref_identifier(
        self,
    ) -> Callable[[str, Value | None], str]:
        """Append ``.clone()`` to collection refs, except for native
        records.

        V's container types (arrays, maps) are not copied by direct
        assignment, so a ``$ref`` marker appearing on the right-hand
        side of an emitted assignment must be cloned to satisfy the
        V compiler.  V's primitive scalars (``int``, ``bool``,
        ``f64``, …) have no ``.clone()`` method - ``int.clone()`` is a
        hard error - so we emit the bare identifier and let V's
        automatic primitive copy do the right thing. Datetime epochs
        follow their rendered integer type. When the caller
        did not supply ``ref_values`` we cannot tell which case applies
        and use a generic helper to preserve array/map ownership while
        copying primitive values.
        """

        @beartype
        def _clone(name: str, value: Value | None, /) -> str:
            """Return *name* with ``.clone()`` appended unless *value*
            is a scalar or native record that V auto-copies.
            """
            if value is None:
                return f"literalizer_ref_value({name})"
            scalar_copy = isinstance(value, bool | int | float)
            if isinstance(value, dt.datetime):
                scalar_copy = self.datetime_format.value.type_produced is int
            if scalar_copy or (
                isinstance(value, dict)
                and self.heterogeneous_strategy.name == "RECORD"
                and self._record_strategy.record_name_for_value(value)
                is not None
            ):
                return name
            return f"{name}.clone()"

        return _clone

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_known_null_ref_identifier(self) -> Callable[[str], str]:
        """Copy a known null pointer without invoking collection
        methods.
        """
        return identity_known_null_ref_identifier

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_call_arg_ref_identifier(
        self,
    ) -> Callable[[str, Value | None], str]:
        """Return the ref identifier unchanged in a call-argument context.

        When a ``$ref`` is passed as a function argument (directly or
        nested inside a container argument via
        :func:`~literalizer.literalize_call`), V does not require
        ``.clone()``; V passes the value automatically without copying.
        """
        return identity_call_ref_identifier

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
        if (
            self.heterogeneous_strategy
            is not self.heterogeneous_strategies.RECORD
        ):
            return self.sequence_format.value

        @beartype
        def _narrow(
            siblings: Sequence[list[Value]], /
        ) -> RenderedEmptySequence:
            """Borrow the nominal record type from populated siblings."""
            record_type = nested_record_sequence_type(
                value=[item for sibling in siblings for item in sibling],
                record_name_for_value=self._record_strategy.record_name_for_value,
            )
            if record_type is not None:
                depth = record_type.depth
                name = record_type.record_name
                inner = "[]" * (depth - 1) + name
                return RenderedEmptySequence(
                    code=f"[]{inner}{{}}",
                    uses_fallback_element_type=False,
                )
            return _v_narrowed_empty_form(siblings)

        return dataclasses.replace(
            self.sequence_format.value, narrowed_empty_form=_narrow
        )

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
    def _narrowed_empty_dict_form(
        self,
    ) -> Callable[[Sequence[dict[Scalar, Value]]], str]:
        """Borrow actual sibling map types, including nested
        containers.
        """

        @beartype
        def _narrow(siblings: Sequence[dict[Scalar, Value]], /) -> str:
            """Pool map entries before resolving their rendered types."""
            values = [
                value for sibling in siblings for value in sibling.values()
            ]
            inner = _v_ordered_map_field_inner_type(
                values,
                record_name_for_value=self._record_strategy.record_name_for_value,
                normalize_value=self._v_epoch_normalized,
            )
            return f"map[string]{inner}{{}}"

        return _narrow

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def dict_format_config(self) -> DictFormatConfig:
        """Configuration for dict formatting."""
        return DictFormatConfig(
            dict_open=fixed_open(open_str="{"),
            close="}",
            format_entry=dict_entry_with_separator(
                separator=": ",
                format_value=passthrough_sequence_entry,
            ),
            empty_dict=f"map[string]{_V_IFACE_NAME}{{}}",
            preamble_lines=(),
            narrowed_open=None,
            supports_trailing_comma=True,
            narrowed_empty_form=self._narrowed_empty_dict_form,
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
        """Callable that formats a datetime as a string literal.

        ``EPOCH`` seconds are routed through :attr:`format_integer` so
        a post-2038 value carries the ``i64(...)`` cast V requires for
        an integer literal outside signed 32-bit range (a bare
        ``4085195400`` is otherwise an out-of-range ``int`` literal),
        matching the ``i64`` field type the ``RECORD`` strategy derives
        for it.  In-range epoch seconds format identically to the plain
        integer, so every checked-in golden file stays byte-identical.
        """
        base_formatter: Callable[[dt.datetime], str] = self.datetime_format
        if self.datetime_format is type(self.datetime_format).EPOCH:
            return datetime_epoch_formatter(
                format_integer=self.format_integer,
            )
        return base_formatter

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
        """Callable that formats an int value as a literal.

        Values in 32-bit signed range are formatted with the chosen
        integer format.  Values outside that range but within 64-bit
        signed range use ``i64(...)``.  Values outside 64-bit signed
        range use ``u64(...)`` (or raise for negative overflow).
        """
        base = self.integer_format.get_formatter(
            numeric_separator=self.numeric_separator,
        )
        i64_or_u64_fallback = make_overflow_fallback_formatter(
            base=_make_v_i64_formatter(base=base),
            fallback=make_unsigned_overflow_fallback(
                format_positive=_format_v_u64_positive,
                language_name="V",
            ),
            min_value=I64_MIN,
            max_value=I64_MAX,
        )
        return make_overflow_fallback_formatter(
            base=base,
            fallback=i64_or_u64_fallback,
            min_value=_V_I32_MIN,
            max_value=_V_I32_MAX,
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_integer_widened(self) -> Callable[[int], str]:
        """Always-``i64(...)``-cast integer formatter for widened
        collections (mixed-magnitude int sets/lists).
        """
        base = self.integer_format.get_formatter(
            numeric_separator=self.numeric_separator,
        )
        return make_overflow_fallback_formatter(
            base=_make_v_i64_formatter(base=base),
            fallback=make_unsigned_overflow_fallback(
                format_positive=_format_v_u64_positive,
                language_name="V",
            ),
            min_value=I64_MIN,
            max_value=I64_MAX,
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_integer_beyond_i64(self) -> Callable[[int], str]:
        """Always-``u64(...)``-cast formatter for collections that
        exceed signed 64-bit range.
        """
        return make_unsigned_overflow_fallback(
            format_positive=_format_v_u64_positive,
            language_name="V",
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
        return OrderedMapFormatConfig(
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
        return self.declaration_style.value.formatter

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def scalar_preamble(self) -> dict[type[object], tuple[str, ...]]:
        """Per-instance scalar preamble (V needs none)."""
        return {}

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def scalar_body_preamble(self) -> dict[type[object], tuple[str, ...]]:
        """Per-instance scalar body preamble (V needs none)."""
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
