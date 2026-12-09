"""Rust language specification."""

import dataclasses
import datetime as dt
import enum
import re
from collections import Counter
from collections.abc import Callable, Hashable, Iterable, Mapping, Sequence
from functools import cached_property
from types import MappingProxyType
from typing import TYPE_CHECKING, ClassVar, Final, assert_never

from beartype import beartype
from typing_extensions import TypeIs

from literalizer._checks import (
    reject_aware_datetimes,
    reject_ragged_nested_sequences,
)
from literalizer._comments import NestingCommentSuffix
from literalizer._formatters.collection_openers import fixed_open
from literalizer._formatters.fallbacks import nonempty_or_default
from literalizer._formatters.format_dates import (
    datetime_epoch_seconds,
    format_date_iso,
    format_datetime_epoch,
    format_datetime_iso,
    format_time_iso,
)
from literalizer._formatters.format_entries import (
    dict_entry_with_separator,
    format_bytes_base64,
    format_bytes_hex,
    passthrough_sequence_entry,
    passthrough_set_entry,
    tuple_dict_entry,
    variable_declaration_formatter,
    variable_formatter,
)
from literalizer._formatters.format_factories import (
    dict_format_factory,
    sequence_format_factory,
    set_format_factory,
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
    format_string_backslash,
    has_bidi_formatting_character,
    make_backslash_string_formatter,
)
from literalizer._formatters.tuple_strategy import collect_tuple_list_ids
from literalizer._formatters.type_inference import (
    BeyondI64,
    RecordShape,
    collect_record_shapes,
    drop_unrecordizable_nested_sibling_maps,
    int_widening_tier,
    unify_record_shapes,
)
from literalizer._heterogeneous import (
    WidenedMapNarrowing,
    collect_heterogeneous_container_ids,
    collect_sibling_map_wrap_ids,
    iter_wrapped_scalars,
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
    DictFormatBuilder,
    DictFormatConfig,
    FileWrapperContext,
    FloatSpecialsMixin,
    FormatValueMixin,
    HeterogeneousBehavior,
    IdentifierCase,
    JsonType,
    LanguageCls,
    LeadingPreamble,
    ModifierCombination,
    NewVariableNameSyntax,
    OrderedMapFormatConfig,
    PositionalCallStyle,
    RecordMapValueTypings,
    RenderedRecordLiteral,
    RenderedTupleLiteral,
    RoundTripCapability,
    SequenceFormatConfig,
    SetFormatConfig,
    StubReturn,
    TrailingCommaConfig,
    VariantMetadata,
    body_preamble_from_scalars,
    date_scalar_preamble,
    default_call_data_dependent_preamble,
    default_consumable_ref_value_inhibits_consuming_form,
    default_format_call_ref_identifier,
    default_format_call_statement,
    default_format_call_stub,
    default_format_call_target,
    default_sequence_binding_declarations,
    default_type_hint_collection_preamble_lines,
    default_wrap_calls_with_declarations,
    empty_record_shape_names,
    identity_call_arg,
    line_comment_call_variable_assignment,
    line_comment_call_variable_declaration,
    no_call_binding_body_preamble,
    no_call_binding_file_pragmas,
    no_compute_call_slot_wrap_ids,
    no_data_preamble,
    no_empty_container_literal_overrides,
    no_format_integer_widened,
    prepend_body_preamble,
    requires_declared_binding,
)
from literalizer._statements import (
    CallLiteralSyntax,
    CharacterAndHashRawLiterals,
)
from literalizer._types import CallPreambleData, OrderedMap, Scalar, Value
from literalizer.exceptions import (
    IncompatibleFormatsError,
    InvalidRecordNameError,
    UnrepresentableInputError,
    UnrepresentableIntegerError,
)

_RUST_RAW_STRING_OPEN = re.compile(pattern=r'(?<![A-Za-z0-9_])r(#{1,255})"')
_TRAILING_LINE_WHITESPACE = re.compile(pattern=r"[ \t]+(?=\n)")
_format_string_backslash_nul = make_backslash_string_formatter(
    quote_char='"',
    extra_replacements=[
        ("\0", r"\0"),
        *bidi_escape_replacements(template="\\u{{{:04X}}}").items(),
    ],
)


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class _NativeRustList:
    """Distinct Rust list shapes in their original order."""

    items: tuple[Hashable, ...]


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class _NativeRustMap:
    """Distinct native shapes of Rust mapping keys and values."""

    keys: tuple[Hashable, ...]
    values: tuple[Hashable, ...]


@beartype
def _rust_native_type_shape(value: Value, /) -> Hashable:
    """Return the concrete Rust collection-type shape of *value*."""
    if isinstance(value, list):
        return _NativeRustList(
            items=tuple(
                dict.fromkeys(_rust_native_type_shape(item) for item in value)
            ),
        )
    if isinstance(value, dict):
        return _NativeRustMap(
            keys=tuple(
                dict.fromkeys(_rust_native_type_shape(key) for key in value)
            ),
            values=tuple(
                dict.fromkeys(
                    _rust_native_type_shape(item) for item in value.values()
                )
            ),
        )
    return type(value).__name__


@beartype
def _reject_heterogeneous_ordered_map_values(data: Value, /) -> None:
    """Reject ordered maps whose values require distinct Rust types."""
    if isinstance(data, OrderedMap):
        shapes = {_rust_native_type_shape(value) for value in data.values()}
        if len(shapes) > 1:
            msg = (
                "Rust ordered maps require one concrete value type; "
                "these values have incompatible collection types"
            )
            raise UnrepresentableInputError(msg)
    if isinstance(data, dict):
        for child in data.values():
            _reject_heterogeneous_ordered_map_values(child)
        return
    if isinstance(data, (list, set)):
        for child in data:
            _reject_heterogeneous_ordered_map_values(child)


@beartype
def _reject_incompatible_nested_sibling_lists(data: Value, /) -> None:
    """Reject sibling lists whose concrete Rust element types differ."""
    if isinstance(data, list):
        sibling_lists = [item for item in data if isinstance(item, list)]
        all_are_record_lists = all(
            len(item) > 0
            and all(isinstance(element, dict) for element in item)
            for item in sibling_lists
        )
        if (
            len(sibling_lists) == len(data)
            and len(sibling_lists) > 1
            and all_are_record_lists
        ):
            shapes = {_rust_native_type_shape(item) for item in sibling_lists}
            if len(shapes) > 1:
                msg = (
                    "Rust nested sibling lists require one concrete "
                    "element type; these siblings are incompatible"
                )
                raise UnrepresentableInputError(msg)
        for child in data:
            _reject_incompatible_nested_sibling_lists(child)
    elif isinstance(data, dict):
        for child in data.values():
            _reject_incompatible_nested_sibling_lists(child)


@beartype
def _rust_narrowed_empty_vec(_siblings: Sequence[list[Value]], /) -> str:
    """Let Rust infer an empty vector from populated siblings or
    cousins.
    """
    return "Vec::new()"


@beartype
def _reject_float_collection_keys(*, data: Value) -> None:
    """Reject floats requiring unavailable Rust
    equality, hashing, and ordering traits.
    """
    match data:
        case dict():
            if any(isinstance(key, float) for key in data):
                msg = "Rust map formats cannot use float keys"
                raise UnrepresentableInputError(msg)
            for value in data.values():
                _reject_float_collection_keys(data=value)
        case set():
            if any(isinstance(value, float) for value in data):
                msg = "Rust set formats cannot use float members"
                raise UnrepresentableInputError(msg)
        case list():
            for value in data:
                _reject_float_collection_keys(data=value)
        case _:
            return


@beartype
def _indent_code_preserving_raw_strings(*, text: str, prefix: str) -> str:
    """Indent Rust code lines without changing multiline raw contents."""
    raw_hashes: str | None = None
    result: list[str] = []
    split_lines = text.split(sep="\n")
    for index, line_without_lf in enumerate(iterable=split_lines):
        effective_line = ""
        if index < len(split_lines) - 1:
            effective_line = "\n"
        line = line_without_lf + (effective_line)
        should_indent = raw_hashes is None and bool(line.strip())
        effective_prefix = line
        if should_indent:
            effective_prefix = prefix + line
        result.append(effective_prefix)
        position = 0
        while True:
            if raw_hashes is None:
                match = _RUST_RAW_STRING_OPEN.search(
                    string=line,
                    pos=position,
                )
                if match is None:
                    break
                raw_hashes = line[match.start(1) : match.end(1)]
                position = match.end()
            else:
                closer = f'"{raw_hashes}'
                close_position = line.find(closer, position)
                if close_position < 0:
                    break
                position = close_position + len(closer)
                raw_hashes = None
    return "".join(result)


@beartype
def _format_string_raw(value: str, /) -> str:
    r"""Format a string as a Rust raw string literal.

    Uses the ``r#"…"#`` syntax. If the value contains the closing
    sequence ``"#``, extra ``#`` characters are added to disambiguate.

    Falls back to an escaped string for multiline content, since
    indentation applied by wrapping code would corrupt the value.
    """
    if (
        "\n" in value
        or "\r" in value
        or "\0" in value
        or has_bidi_formatting_character(value=value)
    ):
        return _format_string_backslash_nul(value)
    hashes = "#"
    while f'"{hashes}' in value:
        hashes += "#"
    return f'r{hashes}"{value}"{hashes}'


@beartype
def _format_string_multiline(value: str, /) -> str:
    r"""Format *value* as a collision-free multiline Rust raw string."""
    if (
        "\0" in value
        or "\r" in value
        or has_bidi_formatting_character(value=value)
        or _TRAILING_LINE_WHITESPACE.search(string=value) is not None
    ):
        return _format_string_backslash_nul(value)
    for hash_count in range(1, 256):
        hashes = "#" * hash_count
        if f'"{hashes}' not in value:
            return f'r{hashes}"{value}"{hashes}'
    # Rust reserves raw strings with more than 255 hashes. Reaching this
    # requires a value containing every legal raw-string closing delimiter.
    return format_string_backslash(value)


class _RustModifiers(enum.Enum):
    """Declaration modifiers supported by Rust.

    Rust has no C++/Java/C#-style storage or qualifier keywords, but a
    ``let`` binding is immutable by default and a mutate-after-bind
    sequence needs ``let mut``.  ``MUT`` requests that mutable binding
    (issue #2537); the member's value is the ``mut`` keyword it renders
    to.  It applies to the default ``LET`` declaration style only.

    Exposed as :attr:`Rust.Modifiers` / :attr:`Rust.modifiers`.
    """

    MUT = "mut"
    """Mutability: the binding may be mutated through its name, so a
    subsequent ``&mut self`` method call on the bound value compiles.
    """


_PASCAL_CASE_IDENTIFIER = re.compile(pattern=r"^[A-Z][A-Za-z0-9_]*$")

# Rust keywords (strict, reserved, weak) that are syntactically valid
# PascalCase identifiers; lowercase keywords cannot collide with a name
# that must start with an uppercase letter.
_RUST_EMITTED_TYPE_NAMES: Final[frozenset[str]] = frozenset(
    {
        # Brought in by the ``use`` lines this back end emits.
        "BTreeMap",
        "BTreeSet",
        "HashMap",
        "HashSet",
        "LazyLock",
        "NaiveDate",
        "NaiveDateTime",
        "NaiveTime",
        # Named by rendered types without an import: the prelude
        # supplies these, and ``serde_json`` supplies ``Value``.
        "Box",
        "Option",
        "String",
        "Value",
        "Vec",
    }
)
"""Type names rendered Rust can reference.

A struct named after one of these either shadows the type the same file
uses or clashes with its ``use`` line, so rustc rejects the output
(issue #4536).
"""


_RUST_PASCAL_KEYWORDS: frozenset[str] = frozenset({"Self"})

# Rust keywords (strict and reserved, editions 2015 through 2024) that
# are legal in raw-identifier form, so a dict key that collides with
# one can still name a struct field as ``r#keyword`` (issue #2880).
# ``crate``/``self``/``super``/``Self`` are excluded because ``rustc``
# rejects them as raw identifiers.  Weak keywords (``union``, ``raw``,
# ...) are valid field names verbatim and need no escaping.
_RUST_RAW_ESCAPABLE_KEYWORDS: frozenset[str] = frozenset(
    {
        "abstract",
        "as",
        "async",
        "await",
        "become",
        "box",
        "break",
        "const",
        "continue",
        "do",
        "dyn",
        "else",
        "enum",
        "extern",
        "false",
        "final",
        "fn",
        "for",
        "gen",
        "if",
        "impl",
        "in",
        "let",
        "loop",
        "macro",
        "match",
        "mod",
        "move",
        "mut",
        "override",
        "priv",
        "pub",
        "ref",
        "return",
        "static",
        "struct",
        "trait",
        "true",
        "try",
        "type",
        "typeof",
        "unsafe",
        "unsized",
        "use",
        "virtual",
        "where",
        "while",
        "yield",
    }
)

# Dict keys that are identifier-shaped text but can never name a Rust
# struct field: the keywords ``rustc`` rejects even in raw-identifier
# form, plus the reserved wildcard identifier ``_`` (``r#_`` is
# likewise rejected).
_RUST_UNUSABLE_FIELD_KEYS: frozenset[str] = frozenset(
    {"crate", "self", "super", "Self", "_"}
)

_RUST_IDENTIFIER = re.compile(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")

_I32_MIN = -(2**31)
_I32_MAX = 2**31 - 1
_I64_MIN = -(2**63)
_I64_MAX = 2**63 - 1
_U64_MAX = 2**64 - 1
_I128_MIN = -(2**127)
_I128_MAX = 2**127 - 1
_SERDE_JSON_MACRO = "serde_json::json!"

# A location in parsed input: list indexes are integers and mapping keys are
# strings.  ``()`` identifies the document root.
type EmptyContainerPath = tuple[str | int, ...]


@beartype
def _rust_integer_type(*, value: int) -> str:
    """Return the narrowest Rust integer type for *value*."""
    if _I32_MIN <= value <= _I32_MAX:
        return "i32"
    if _I64_MIN <= value <= _I64_MAX:
        return "i64"
    return "i128"


@beartype
def _apply_rust_integer_suffix(
    *, value: int, base: Callable[[int], str]
) -> str:
    """Format with a Rust type suffix when *value* overflows i32."""
    formatted = base(value)
    if _I32_MIN <= value <= _I32_MAX:
        return formatted
    return f"{formatted}{_rust_integer_type(value=value)}"


@beartype
def _make_rust_integer_suffix_formatter(
    *,
    base: Callable[[int], str],
) -> Callable[[int], str]:
    """Wrap a formatter to append a Rust type suffix when the value
    overflows i32.

    A Rust integer literal with no suffix defaults to ``i32``.
    Values that don't fit in ``i32`` must carry a type suffix or a
    type-annotated context, otherwise ``rustc`` rejects them with
    ``literal out of range for i32``.  The suffix chosen matches the
    narrowest type that holds *value*.
    """

    @beartype
    def _format(value: int, /) -> str:
        """Delegate to module-level implementation."""
        return _apply_rust_integer_suffix(value=value, base=base)

    return _format


@beartype
def _make_rust_i128_formatter(
    *,
    base: Callable[[int], str],
) -> Callable[[int], str]:
    """Wrap a formatter to always append the ``i128`` type suffix.

    Used for homogeneous collections whose least upper bound is
    ``i128`` (mixed signed-64-bit / beyond-i64 magnitudes) so every
    element agrees with the container type rustc infers.
    """

    @beartype
    def _format(value: int, /) -> str:
        """Format *value* as ``<base>i128``."""
        return f"{base(value)}i128"

    return _format


@beartype
def _format_constructor_target(class_name: str, /) -> str:
    """Return a Rust ``ClassName::new`` constructor call target."""
    return f"{class_name}::new"


_constructor_target: Callable[[str], str] = _format_constructor_target


_RUST_INTEGER_WIDTHS = ("i32", "i64", "i128")


@beartype
def _unify_rust_types(*, types: Sequence[str]) -> str:
    """Return a single Rust type that covers *types*.

    All-integer type lists widen to the largest integer; otherwise,
    returns the single type present.  A declaration style that needs an
    annotation can still reach a collection whose element types differ
    in shape rather than in width -- a list beside a map -- which no
    single Rust type covers, so that is refused (issue #3939).

    Callers must pass a non-empty sequence.
    """
    unique = list(dict.fromkeys(types))
    match unique:
        case [only]:
            return only
        case _ if all(name in _RUST_INTEGER_WIDTHS for name in unique):
            return max(unique, key=_RUST_INTEGER_WIDTHS.index)
        case _:
            msg = (
                "Rust cannot annotate a collection whose element types "
                f"differ: {', '.join(sorted(unique))}."
            )
            raise UnrepresentableInputError(msg)


@beartype
def _rust_scalar_type(
    *,
    data: Scalar,
    date_type: str,
    datetime_type: str,
) -> str:
    """Return the Rust type annotation for a scalar value."""
    match data:
        case bool():
            result = "bool"
        case int():
            result = _rust_integer_type(value=data)
        case float():
            result = "f64"
        case str() | bytes():
            result = "&str"
        case dt.date():
            result = date_type
            if isinstance(data, dt.datetime):
                result = datetime_type
        case dt.time():
            result = "&str"
        case None:
            result = "Option<()>"
        case _ as unreachable:
            assert_never(unreachable)
    return result


@beartype
def _rust_homogeneous_element_type(
    *,
    elements: Sequence[Value],
    infer: Callable[[Value], str],
    default_type: str,
    sequence_encodes_length: bool,
) -> str:
    """Return the element type for a homogeneous Rust collection.

    An empty nested collection infers the language's default element
    type, which is a placeholder rather than a statement about the
    data, so a non-empty sibling decides for it (issue #3939).

    An empty *sequence* is only a placeholder where the sequence
    annotation leaves length out.  ``[T; 0]`` is a different type from
    ``[T; 2]`` and no sibling can speak for it, so under a
    length-bearing format the empty sequence keeps its own type and
    unification reports the mismatch.
    """
    if len(elements) == 0:
        return default_type
    informative = [
        element
        for element in elements
        if bool(element)
        or not isinstance(element, (list, dict, set))
        or (sequence_encodes_length and isinstance(element, list))
    ]
    effective_informative = nonempty_or_default(
        value=informative, default=elements
    )
    types = [infer(element) for element in effective_informative]
    return _unify_rust_types(types=types)


@beartype
def _rust_sequence_encodes_length(
    *,
    sequence_format_type_annotation: Callable[[str, int], str],
) -> bool:
    """Return whether a sequence annotation spells its length.

    ``ARRAY`` renders ``[T; N]`` and ``VEC`` renders ``Vec<T>``, so the
    formatter itself answers this rather than a declared flag.
    """
    return sequence_format_type_annotation(
        "T", 0
    ) != sequence_format_type_annotation("T", 1)


@beartype
def _rust_type_annotation(
    *,
    data: Value,
    date_type: str,
    datetime_type: str,
    sequence_format_type_annotation: Callable[[str, int], str],
    sequence_supports_heterogeneity: bool,
    set_format_type_annotation: Callable[[str], str],
    dict_format_type_annotation: Callable[[str, str], str],
    default_sequence_element_type: str,
    default_set_element_type: str,
    default_dict_key_type: str,
    default_dict_value_type: str,
) -> str:
    """Derive a Rust type annotation string from a ``Value``.

    ``dict_format_type_annotation`` emits ``HashMap<K, V>`` or
    ``BTreeMap<K, V>`` for ``LAZY_STATIC``; for ``CONST`` / ``STATIC``
    it is a callable that raises :exc:`IncompatibleFormatsError`,
    since Rust has no const-expression dict format.
    """

    @beartype
    def recurse(element: Value, /) -> str:
        """Delegate to module-level implementation."""
        return _rust_type_annotation(
            data=element,
            date_type=date_type,
            datetime_type=datetime_type,
            sequence_format_type_annotation=sequence_format_type_annotation,
            sequence_supports_heterogeneity=sequence_supports_heterogeneity,
            set_format_type_annotation=set_format_type_annotation,
            dict_format_type_annotation=dict_format_type_annotation,
            default_sequence_element_type=default_sequence_element_type,
            default_set_element_type=default_set_element_type,
            default_dict_key_type=default_dict_key_type,
            default_dict_value_type=default_dict_value_type,
        )

    # A heterogeneous format annotates each element in place, so its
    # arity already carries the length and the probe below must not run
    # -- ``format_type_annotation`` raises for those formats.
    sequence_encodes_length = (
        sequence_supports_heterogeneity
        or _rust_sequence_encodes_length(
            sequence_format_type_annotation=sequence_format_type_annotation,
        )
    )

    match data:
        case set():
            element_type = _rust_homogeneous_element_type(
                elements=list(data),
                infer=recurse,
                default_type=default_set_element_type,
                sequence_encodes_length=sequence_encodes_length,
            )
            return set_format_type_annotation(element_type)
        case list():
            if sequence_supports_heterogeneity:
                element_types = [recurse(e) for e in data]
                inner = ", ".join(element_types)
                if len(element_types) == 1:
                    inner += ","
                return f"({inner})"
            element_type = _rust_homogeneous_element_type(
                elements=data,
                infer=recurse,
                default_type=default_sequence_element_type,
                sequence_encodes_length=sequence_encodes_length,
            )
            return sequence_format_type_annotation(element_type, len(data))
        case dict():
            keys: list[Value] = list(data)
            key_type = _rust_homogeneous_element_type(
                elements=keys,
                infer=recurse,
                default_type=default_dict_key_type,
                sequence_encodes_length=sequence_encodes_length,
            )
            value_type = _rust_homogeneous_element_type(
                elements=list(data.values()),
                infer=recurse,
                default_type=default_dict_value_type,
                sequence_encodes_length=sequence_encodes_length,
            )
            return dict_format_type_annotation(key_type, value_type)
        case _:
            return _rust_scalar_type(
                data=data,
                date_type=date_type,
                datetime_type=datetime_type,
            )


@beartype
def _format_typed_declaration(
    *,
    name: str,
    value: str,
    data: Value,
    _modifiers: frozenset[enum.Enum],
    keyword: str,
    date_type: str,
    datetime_type: str,
    sequence_format_type_annotation: Callable[[str, int], str],
    sequence_supports_heterogeneity: bool,
    default_sequence_element_type: str,
    default_set_element_type: str,
) -> str:
    """Format a ``const`` or ``static`` declaration with a type
    annotation.
    """

    @beartype
    def _reject_dict(_key_type: str, _value_type: str, /) -> str:
        """Reject dict data for ``CONST`` / ``STATIC``.

        Rust's ``HashMap::from`` and ``BTreeMap::from`` are runtime
        calls, so neither produces a constant-expression initializer.
        """
        msg = (
            f"Rust {keyword.upper()} requires a constant-expression "
            f"initializer, but the dict format produces a runtime "
            f"::from([…]) call which is not a constant expression."
        )
        raise IncompatibleFormatsError(msg)

    @beartype
    def _reject_set(_element_type: str, /) -> str:
        """Reject set data for ``CONST`` / ``STATIC``.

        Rust's ``HashSet::from`` and ``BTreeSet::from`` are runtime
        calls, so neither produces a constant-expression initializer.
        """
        msg = (
            f"Rust {keyword.upper()} requires a constant-expression "
            f"initializer, but the set format produces a runtime "
            f"::from([…]) call which is not a constant expression."
        )
        raise IncompatibleFormatsError(msg)

    type_annotation = _rust_type_annotation(
        data=data,
        date_type=date_type,
        datetime_type=datetime_type,
        sequence_format_type_annotation=(sequence_format_type_annotation),
        sequence_supports_heterogeneity=(sequence_supports_heterogeneity),
        set_format_type_annotation=_reject_set,
        dict_format_type_annotation=_reject_dict,
        default_sequence_element_type=default_sequence_element_type,
        default_set_element_type=default_set_element_type,
        default_dict_key_type="",
        default_dict_value_type="",
    )
    return f"{keyword} {name}: {type_annotation} = {value};"


@beartype
def _format_lazy_static_declaration(
    *,
    name: str,
    value: str,
    data: Value,
    _modifiers: frozenset[enum.Enum],
    date_type: str,
    datetime_type: str,
    sequence_format_type_annotation: Callable[[str, int], str],
    sequence_supports_heterogeneity: bool,
    set_format_type_annotation: Callable[[str], str],
    dict_format_type_annotation: Callable[[str, str], str],
    default_sequence_element_type: str,
    default_set_element_type: str,
    default_dict_key_type: str,
    default_dict_value_type: str,
) -> str:
    """Format a ``LazyLock``-wrapped ``static`` declaration."""
    type_annotation = _rust_type_annotation(
        data=data,
        date_type=date_type,
        datetime_type=datetime_type,
        sequence_format_type_annotation=sequence_format_type_annotation,
        sequence_supports_heterogeneity=sequence_supports_heterogeneity,
        set_format_type_annotation=set_format_type_annotation,
        dict_format_type_annotation=dict_format_type_annotation,
        default_sequence_element_type=default_sequence_element_type,
        default_set_element_type=default_set_element_type,
        default_dict_key_type=default_dict_key_type,
        default_dict_value_type=default_dict_value_type,
    )
    return (
        f"static {name}: LazyLock<{type_annotation}> = "
        f"LazyLock::new(|| {value});"
    )


@beartype
def _lazy_static_placeholder_formatter(
    _name: str, _value: str, _data: Value, _modifiers: frozenset[enum.Enum], /
) -> str:
    """Unreachable placeholder for ``LAZY_STATIC``'s config formatter.

    ``LAZY_STATIC`` needs the inferred Rust type to render
    ``LazyLock<T>``, which the template-based config formatter cannot
    provide.  :meth:`DeclarationStyles.build_formatter` routes
    ``LAZY_STATIC`` to :func:`_format_lazy_static_declaration`
    instead; this function exists only so the enum value is distinct
    from ``STATIC`` (``ruff`` ``PIE796``).
    """
    msg = (
        "Rust LAZY_STATIC requires the type-aware formatter built by "
        "build_formatter; the DeclarationStyleConfig formatter is a "
        "placeholder and must not be called directly."
    )
    raise NotImplementedError(msg)


@beartype
def _format_let_declaration(
    name: str, value: str, _data: Value, modifiers: frozenset[enum.Enum], /
) -> str:
    """Format a Rust ``let`` binding for the ``LET`` declaration style.

    ``LET`` is immutable by default.  When the caller requests
    :attr:`Rust.Modifiers.MUT` via ``NewVariable(modifiers=…)`` the
    rendered binding gains a ``mut`` keyword after ``let`` so the bound
    value can be mutated through the name (issue #2537).  Modifier
    members of other languages' enums are silently ignored.
    """
    keyword = "let"
    if _RustModifiers.MUT in modifiers:
        keyword = "let mut"
    return f"{keyword} {name} = {value};"


@beartype
def _rust_json_value_expression(raw_value: Value, value: str, /) -> str:
    """Wrap a scalar *value* in ``serde_json::json!``.

    Collection formatters already produce JSON macro expressions.
    """
    if isinstance(raw_value, (dict, list, set)):
        return value
    return f"{_SERDE_JSON_MACRO}({value})"


@beartype
def _format_rust_json_call_arg(raw_value: Value, formatted: str, /) -> str:
    """Format a direct Rust call argument as ``serde_json::Value``."""
    return _rust_json_value_expression(raw_value, formatted)


@beartype
def _format_rust_json_assignment(name: str, value: str, data: Value, /) -> str:
    """Assign a rendered literal to a Rust JSON value binding."""
    return f"{name} = {_rust_json_value_expression(data, value)};"


@beartype
def _format_date_rust(value: dt.date, /) -> str:
    """Format a date as a Rust ``NaiveDate::from_ymd_opt(...)`` call."""
    return (
        f"NaiveDate::from_ymd_opt({value.year}, {value.month}, {value.day})"
        ".unwrap()"
    )


@beartype
def _format_datetime_rust(value: dt.datetime, /) -> str:
    """Format a datetime as a Rust ``NaiveDateTime::new(...)`` call."""
    date = _format_date_rust(value)
    if value.microsecond != 0:
        time_call = (
            f"NaiveTime::from_hms_micro_opt("
            f"{value.hour}, {value.minute}, {value.second}, "
            f"{value.microsecond}).unwrap()"
        )
    else:
        time_call = (
            f"NaiveTime::from_hms_opt("
            f"{value.hour}, {value.minute}, {value.second}).unwrap()"
        )
    return f"NaiveDateTime::new({date}, {time_call})"


@beartype
@dataclasses.dataclass(frozen=True)
class _VariantSignature:
    """Name and optional inner-type string for one tagged-enum variant.

    ``inner_type`` is ``None`` for unit variants (e.g. ``Null``); for
    payload-carrying variants it's the Rust type rendered between the
    parentheses, e.g. ``"i32"`` for ``I32(i32)``.
    """

    name: str
    inner_type: str | None


@beartype
def _temporal_variant_signature(
    *,
    value: dt.date | dt.time,
    date_type: str,
    datetime_type: str,
) -> _VariantSignature:
    """Return the tagged-enum signature for one temporal value."""
    match value:
        case dt.datetime():
            effective_name = "DateTime"
            if datetime_type in {"i32", "i64", "i128"}:
                effective_name = datetime_type.upper()
            return _VariantSignature(
                name=effective_name,
                inner_type=datetime_type,
            )
        case dt.date():
            return _VariantSignature(name="Date", inner_type=date_type)
        case _:
            return _VariantSignature(
                name="Time",
                inner_type="&'static str",
            )


@beartype
def _heterogeneous_variant_for_scalar(
    *,
    value: Scalar,
    date_type: str,
    datetime_type: str,
) -> _VariantSignature:
    """Return the tagged-enum variant signature for *value*.

    Integer values use narrowest-width variants
    (``I32``/``I64``/``I128``) to match Rust's default integer-type
    inference.
    """
    match value:
        case bool():
            signature = _VariantSignature(name="Bool", inner_type="bool")
        case int():
            int_type = _rust_integer_type(value=value)
            signature = _VariantSignature(
                name=int_type.upper(),
                inner_type=int_type,
            )
        case float():
            signature = _VariantSignature(name="F64", inner_type="f64")
        case str():
            signature = _VariantSignature(
                name="Str",
                inner_type="&'static str",
            )
        case bytes():
            signature = _VariantSignature(
                name="Bytes",
                inner_type="&'static str",
            )
        case dt.datetime() | dt.date() | dt.time():
            signature = _temporal_variant_signature(
                value=value,
                date_type=date_type,
                datetime_type=datetime_type,
            )
        case None:
            signature = _VariantSignature(name="Null", inner_type=None)
        case _ as unreachable:
            assert_never(unreachable)
    return signature


@beartype
@dataclasses.dataclass(frozen=True)
class _StrategyParams:
    """Bundle of Rust spec knobs handed to a heterogeneous-strategy
    builder.

    Bundling these into one object keeps the builder signatures stable
    as new RECORD-only knobs (e.g. shape-unification) are added.
    """

    enum_name: str
    date_type: str
    datetime_type: str
    record_prefix: str
    record_shape_names: Mapping[frozenset[str], str]
    unify_optional_fields: bool
    map_value_typing: RecordMapValueTypings
    empty_container_type_hints: Mapping[EmptyContainerPath, str]
    sequence_format_type_annotation: Callable[[str, int], str]
    sequence_supports_heterogeneity: bool


@beartype
@dataclasses.dataclass(frozen=True)
class _HeterogeneousStrategyConfig:
    """Configuration for one Rust heterogeneous-values strategy.

    ``build_behavior`` produces the
    :class:`~literalizer._language.HeterogeneousBehavior` exposed on a
    Rust instance.  ``build_preamble`` produces the data-dependent
    preamble callable (e.g. the tagged-enum declaration lines).  Both
    receive a :class:`_StrategyParams` carrying the Rust instance's
    configurable enum name, scalar type names and RECORD-strategy
    knobs.
    """

    build_behavior: Callable[[_StrategyParams], HeterogeneousBehavior]
    build_preamble: Callable[
        [_StrategyParams],
        Callable[[Value], tuple[str, ...]],
    ]


@beartype
def _build_error_behavior(
    _params: _StrategyParams,
    /,
) -> HeterogeneousBehavior:
    """ERROR strategy: no wrapping, no skipping of checks."""
    return NO_HETEROGENEOUS_BEHAVIOR


@beartype
def _build_error_preamble(
    _params: _StrategyParams,
    /,
) -> Callable[[Value], tuple[str, ...]]:
    """ERROR strategy: no data-dependent preamble."""
    return no_data_preamble


@beartype
def _rust_value_scalar_wrapper(
    params: _StrategyParams,
    /,
) -> Callable[[Scalar, str], str]:
    """Return a callable wrapping a scalar in the value enum.

    Shared by the ``TAGGED_ENUM`` behavior and the ``RECORD`` behavior's
    sibling-map widening (issue #2910): both render a scalar leaf as
    ``{enum_name}::{Variant}(formatted)`` (or the payload-free
    ``{enum_name}::{Variant}`` for a unit variant such as ``Null``).
    """

    @beartype
    def _wrap(raw_value: Scalar, formatted: str, /) -> str:
        """Wrap a scalar in ``{enum_name}::{Variant}(formatted)``."""
        signature = _heterogeneous_variant_for_scalar(
            value=raw_value,
            date_type=params.date_type,
            datetime_type=params.datetime_type,
        )
        if signature.inner_type is None:
            return f"{params.enum_name}::{signature.name}"
        return f"{params.enum_name}::{signature.name}({formatted})"

    return _wrap


@beartype
def _rust_is_empty_container(*, value: Value) -> bool:
    """Return whether *value* is an empty list or empty map."""
    return isinstance(value, (list, dict)) and len(value) == 0


@beartype
def _rust_is_scalar(value: object, /) -> TypeIs[Scalar]:
    """Return whether *value* is a scalar rather than a ref/container."""
    return value is None or isinstance(
        value,
        (str, int, float, dt.date, dt.time, bytes),
    )


@beartype
def _rust_mark_container_subtree(*, item: Value, ids: set[int]) -> None:
    """Mark each list/map whose children must become enum values."""
    if not isinstance(item, (list, dict)):
        return
    ids.add(id(item))
    children = list(item)
    if isinstance(item, dict):
        children = list(item.values())
    for child in children:
        _rust_mark_container_subtree(item=child, ids=ids)


@beartype
def _rust_visit_container_wrap_ids(*, item: Value, ids: set[int]) -> None:
    """Find scalar-plus-container lists and mark nested contents."""
    if not isinstance(item, (list, dict)):
        return
    if isinstance(item, dict):
        effective_children = list(item.values())
    else:
        effective_children = list(item)
    children: list[Value] = list(effective_children)
    for child in children:
        _rust_visit_container_wrap_ids(item=child, ids=ids)
    if not isinstance(item, list):
        return
    has_scalar = any(_rust_is_scalar(child) for child in children)
    has_container = any(isinstance(child, (list, dict)) for child in children)
    has_set = any(isinstance(child, set) for child in children)
    if has_scalar and has_container and not has_set:
        _rust_mark_container_subtree(item=item, ids=ids)


@beartype
def _rust_container_wrap_ids(data: Value, /) -> frozenset[int]:
    """Return ids needed to wrap scalar-plus-container lists."""
    ids: set[int] = set()
    _rust_visit_container_wrap_ids(item=data, ids=ids)
    return frozenset(ids)


@beartype
def _tagged_enum_wrap_ids(data: Value, /) -> frozenset[int]:
    """Return every container id the ``TAGGED_ENUM`` strategy wraps.

    Unions the shared heterogeneous-scalar and sibling-map collectors
    with the Rust-specific scalar-plus-container collector so the
    behavior and preamble agree on which children are wrapped.
    """
    return (
        collect_heterogeneous_container_ids(data=data)
        | collect_sibling_map_wrap_ids(data=data)
        | _rust_container_wrap_ids(data)
    )


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class _WrappedContainerKinds:
    """List and map branches, with flags for nonempty instances."""

    has_list: bool
    has_map: bool
    has_populated_list: bool
    has_populated_map: bool


@beartype
def _rust_wrapped_container_kinds(
    *,
    data: Value,
    wrap_ids: frozenset[int],
) -> _WrappedContainerKinds:
    """Return wrapped and populated list/map-kind flags.

    Mirrors :func:`iter_wrapped_scalars`: a list/map whose immediate
    container id appears in *wrap_ids* renders as a ``List`` /
    ``Map`` variant of the value enum, so the enum declaration must
    carry that variant.
    """
    has_list = False
    has_map = False
    has_populated_list = False
    has_populated_map = False

    @beartype
    def _visit(*, item: Value) -> None:
        """Record which empty-container kinds *item* wraps."""
        nonlocal has_list, has_map, has_populated_list, has_populated_map
        match item:
            case dict():
                children: list[Value] = list(item.values())
            case list():
                children = list(item)
            case _:
                return
        parent_wrapped = id(item) in wrap_ids
        for child in children:
            if parent_wrapped and isinstance(child, (list, dict)):
                match child:
                    case list():
                        has_list = True
                        has_populated_list = has_populated_list or bool(child)
                    case _:
                        has_map = True
                        has_populated_map = has_populated_map or bool(child)
            _visit(item=child)

    _visit(item=data)
    return _WrappedContainerKinds(
        has_list=has_list,
        has_map=has_map,
        has_populated_list=has_populated_list,
        has_populated_map=has_populated_map,
    )


@beartype
def _rust_container_wrapper(
    params: _StrategyParams,
    /,
) -> Callable[[Value, str], str]:
    """Return a callable wrapping a container in the value enum.

    For an empty collection, the formatted literal carries its own
    element type (e.g.
    ``Vec::<String>::new()``), which the enum variant's type would
    reject, so a bare ``vec![]`` / ``HashMap::new()`` is emitted instead
    and inferred against the variant's ``Vec<Value>`` /
    ``HashMap<&'static str, Value>``.
    """

    @beartype
    def _wrap(raw_value: Value, formatted_value: str, /) -> str:
        """Wrap a container as ``{enum_name}::{List,Map}(...)``."""
        match raw_value:
            case list():
                payload = formatted_value
                if len(raw_value) == 0:
                    payload = "vec![]"
                return f"{params.enum_name}::List({payload})"
            case _:
                payload = formatted_value
                if not bool(raw_value):
                    payload = "HashMap::new()"
                return f"{params.enum_name}::Map({payload})"

    return _wrap


@beartype
def _rust_values_by_path(*, data: Value) -> dict[EmptyContainerPath, Value]:
    """Return *data* and its descendants indexed by input path."""
    by_path: dict[EmptyContainerPath, Value] = {}

    @beartype
    def _visit(*, value: Value, path: EmptyContainerPath) -> None:
        """Index *value* and its descendants by their input paths."""
        by_path[path] = value
        if isinstance(value, list):
            for index, child in enumerate(iterable=value):
                _visit(value=child, path=(*path, index))
        elif isinstance(value, dict):
            for key, child in value.items():
                if isinstance(key, str):
                    _visit(value=child, path=(*path, key))

    _visit(value=data, path=())
    return by_path


@beartype
def _rust_empty_container_literal_overrides(
    *,
    data: Value,
    hints: Mapping[EmptyContainerPath, str],
) -> Mapping[int, str]:
    """Resolve configured empty-container paths to typed Rust literals."""
    by_path = _rust_values_by_path(data=data)
    overrides: dict[int, str] = {}
    for path, type_name in hints.items():
        value = by_path.get(path)
        if value is None:
            continue
        if type_name == "":
            msg = (
                f"empty-container type hint at {path!r} must be a "
                "non-empty string"
            )
            raise ValueError(msg)
        if not _rust_is_empty_container(value=value):
            msg = (
                f"empty-container type hint at {path!r} does not target "
                "an empty list or map"
            )
            raise ValueError(msg)
        overrides[id(value)] = f"<{type_name}>::new()"
    return overrides


@beartype
def _rust_empty_container_literal_override_hook(
    params: _StrategyParams,
    /,
) -> Callable[[Value], Mapping[int, str]]:
    """Return an empty-container override hook with this strategy
    configuration.
    """

    @beartype
    def _overrides(data: Value, /) -> Mapping[int, str]:
        """Resolve typed empty-container literals in *data*."""
        return _rust_empty_container_literal_overrides(
            data=data,
            hints=params.empty_container_type_hints,
        )

    return _overrides


@beartype
def _rust_empty_vec_value_groups(
    *,
    data: Value,
    sequences: Sequence[list[Value]],
    tuple_ids: frozenset[int],
) -> list[list[Value]]:
    """Group values by tuple position or shared vector element type."""
    value_groups = [
        [sequence[position] for sequence in sequences]
        for position in range(len(sequences[0]))
    ]
    if (
        isinstance(data, list)
        and id(data) not in tuple_ids
        and all(id(sequence) not in tuple_ids for sequence in sequences)
    ):
        # Vector rows share an element type across every position.
        value_groups.append([value for row in sequences for value in row])
    return value_groups


@beartype
def _rust_infer_tuple_empty_vecs(
    *,
    data: Value,
    params: _StrategyParams,
    overrides: dict[int, str],
    tuple_ids: frozenset[int],
) -> None:
    """Infer empty vector types from tuple positions and uniform rows."""
    children: list[Value]
    match data:
        case dict():
            children = list(data.values())
        case list():
            children = data
        case _:
            return
    sequences = [child for child in children if isinstance(child, list)]
    if len(sequences) > 1 and len({len(item) for item in sequences}) == 1:
        for values in _rust_empty_vec_value_groups(
            data=data,
            sequences=sequences,
            tuple_ids=tuple_ids,
        ):
            empty = [value for value in values if value == []]
            non_empty = [value for value in values if value != []]
            populated = [
                value
                for value in values
                if isinstance(value, list) and bool(value)
            ]
            if len(populated) != len(non_empty) or any(
                not all(_rust_is_scalar(item) for item in value)
                for value in populated
            ):
                continue
            scalar_types = {
                _rust_scalar_type(
                    data=item,
                    date_type=params.date_type,
                    datetime_type=params.datetime_type,
                )
                for value in populated
                for item in value
                if _rust_is_scalar(item)
            }
            if (
                len(empty) > 0
                and len(populated) > 0
                and (len(scalar_types) == 1)
            ):
                element_type = next(iter(scalar_types))
                for value in empty:
                    _ = overrides.setdefault(
                        id(value), f"Vec::<{element_type}>::new()"
                    )
    for child in children:
        _rust_infer_tuple_empty_vecs(
            data=child,
            params=params,
            overrides=overrides,
            tuple_ids=tuple_ids,
        )


@beartype
def _rust_tuple_nested_vec_empty_override_hook(
    params: _StrategyParams,
    /,
) -> Callable[[Value], Mapping[int, str]]:
    """Build the nested-tuple empty-``Vec`` inference hook."""

    @beartype
    def _overrides(data: Value, /) -> Mapping[int, str]:
        """Combine configured and sibling-inferred empty types."""
        overrides = dict(
            _rust_empty_container_literal_overrides(
                data=data,
                hints=params.empty_container_type_hints,
            )
        )
        _rust_infer_tuple_empty_vecs(
            data=data,
            params=params,
            overrides=overrides,
            tuple_ids=_rust_tuple_list_ids(data),
        )
        return overrides

    return _overrides


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class _EmptyContainerHintTypes:
    """Distinct user-supplied types for empty lists and maps."""

    list_types: set[str]
    map_types: set[str]


@beartype
def _rust_empty_container_hint_types(
    *, data: Value, hints: Mapping[EmptyContainerPath, str]
) -> _EmptyContainerHintTypes:
    """Return the configured list and map types for *data*."""
    by_path = _rust_values_by_path(data=data)
    list_types: set[str] = set()
    map_types: set[str] = set()
    for path, type_name in hints.items():
        value = by_path.get(path)
        if isinstance(value, list):
            list_types.add(type_name)
        elif isinstance(value, dict):
            map_types.add(type_name)
    return _EmptyContainerHintTypes(list_types=list_types, map_types=map_types)


@beartype
def _build_tagged_enum_behavior(
    params: _StrategyParams,
    /,
) -> HeterogeneousBehavior:
    """TAGGED_ENUM strategy: wrap scalars and skip scalar checks."""

    @beartype
    def _compute(data: Value, /) -> frozenset[int]:
        """Return container ids whose children should wrap."""
        return _tagged_enum_wrap_ids(data)

    return HeterogeneousBehavior(
        skip_scalar_checks=True,
        compute_wrap_ids=_compute,
        wrap_scalar=_rust_value_scalar_wrapper(params),
        wrap_non_scalar=None,
        wrap_empty_container=_rust_container_wrapper(params),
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
def _rust_value_enum_lines(
    *,
    scalars: Sequence[Scalar],
    enum_name: str,
    date_type: str,
    datetime_type: str,
    include_list_variant: bool,
    include_map_variant: bool,
    list_inner_type: str | None,
    map_inner_type: str | None,
) -> list[str]:
    """Return the value-enum declaration lines for *scalars*.

    One variant per distinct scalar family present, in first-seen order,
    followed by a ``List(Vec<{enum}>)`` and/or
    ``Map(HashMap<&'static str, {enum}>)`` variant when a list/map is
    wrapped alongside the scalars. Returns an empty
    list when no variant is needed.  Shared by the ``TAGGED_ENUM``
    preamble and the ``RECORD`` preamble's sibling-map widening (issue
    #2910), which wraps scalar leaves in the same enum and never wraps
    empty containers (so it passes ``include_*_variant=False``).
    """
    variants: list[_VariantSignature] = []
    seen: set[str] = set()
    for scalar in scalars:
        signature = _heterogeneous_variant_for_scalar(
            value=scalar,
            date_type=date_type,
            datetime_type=datetime_type,
        )
        if signature.name in seen:
            continue
        seen.add(signature.name)
        variants.append(signature)
    if include_list_variant:
        effective_inner_type = nonempty_or_default(
            value=list_inner_type, default=f"Vec<{enum_name}>"
        )
        variants.append(
            _VariantSignature(
                name="List",
                inner_type=(effective_inner_type),
            )
        )
    if include_map_variant:
        effective_inner_type_2 = map_inner_type
        if not (
            effective_inner_type_2 is not None and effective_inner_type_2 != ""
        ):
            effective_inner_type_2 = f"HashMap<&'static str, {enum_name}>"
        variants.append(
            _VariantSignature(
                name="Map",
                inner_type=(effective_inner_type_2),
            )
        )
    if len(variants) == 0:
        return []
    # Export the carrier so callers can inspect its variant payloads.
    lines: list[str] = [
        "#[derive(Clone)]",
        f"pub enum {enum_name} {{",
    ]
    for variant in variants:
        if variant.inner_type is None:
            body = variant.name
        else:
            body = f"{variant.name}({variant.inner_type})"
        lines.append(f"    {body},")
    lines.append("}")
    return lines


@beartype
def _build_tagged_enum_preamble(
    params: _StrategyParams,
    /,
) -> Callable[[Value], tuple[str, ...]]:
    """TAGGED_ENUM strategy: emit a minimal ``enum`` declaration."""

    @beartype
    def _preamble(data: Value, /) -> tuple[str, ...]:
        """Build the tagged-enum declaration for *data*."""
        values: tuple[Value, ...]
        if isinstance(data, CallPreambleData):
            values = data.argument_values
            # Argument slots are artificial lists used only to infer
            # cross-call scalar/map widening. A scalar and a container in
            # the same parameter slot are never siblings in one rendered
            # Rust collection, so apply scalar-plus-container wrapping only
            # inside the real argument values.
            slot_wrap_ids = frozenset(
                wrap_id
                for slot in data.argument_slots
                for wrap_id in (
                    collect_heterogeneous_container_ids(data=slot)
                    | collect_sibling_map_wrap_ids(data=slot)
                )
            )
            value_wrap_ids = frozenset(
                wrap_id
                for value in values
                for wrap_id in _tagged_enum_wrap_ids(value)
            )
            # Rendering also widens collections across the arguments in
            # each call row. Keep those ids while discovering variants
            # only inside real arguments, never the synthetic row itself.
            row_wrap_ids = frozenset(
                wrap_id
                for row in data
                for wrap_id in (
                    collect_heterogeneous_container_ids(data=row)
                    | collect_sibling_map_wrap_ids(data=row)
                )
            )
            wrap_ids = slot_wrap_ids | value_wrap_ids | row_wrap_ids
        else:
            values = (data,)
            wrap_ids = _tagged_enum_wrap_ids(data)
        if len(wrap_ids) == 0:
            return ()
        scalars = tuple(
            scalar
            for value in values
            for scalar in iter_wrapped_scalars(
                data=value,
                wrap_ids=wrap_ids,
            )
        )
        has_list = False
        has_map = False
        has_populated_list = False
        has_populated_map = False
        for value in values:
            kinds = _rust_wrapped_container_kinds(
                data=value, wrap_ids=wrap_ids
            )
            has_list = has_list or kinds.has_list
            has_map = has_map or kinds.has_map
            has_populated_list = has_populated_list or kinds.has_populated_list
            has_populated_map = has_populated_map or kinds.has_populated_map
        hinted_types = [
            _rust_empty_container_hint_types(
                data=value,
                hints=params.empty_container_type_hints,
            )
            for value in values
        ]
        list_hint_types: set[str] = set()
        map_hint_types: set[str] = set()
        for hints in hinted_types:
            list_hint_types.update(hints.list_types)
            map_hint_types.update(hints.map_types)
        if has_populated_list:
            list_hint_types.clear()
        if has_populated_map:
            map_hint_types.clear()
        if len(list_hint_types) > 1:
            msg = (
                "TAGGED_ENUM can use only one concrete empty-list type per "
                "literal; supply the same type for each hinted empty list."
            )
            raise ValueError(msg)
        if len(map_hint_types) > 1:
            msg = (
                "TAGGED_ENUM can use only one concrete empty-map type per "
                "literal; supply the same type for each hinted empty map."
            )
            raise ValueError(msg)
        return tuple(
            _rust_value_enum_lines(
                scalars=scalars,
                enum_name=params.enum_name,
                date_type=params.date_type,
                datetime_type=params.datetime_type,
                include_list_variant=has_list,
                include_map_variant=has_map,
                list_inner_type=next(iter(list_hint_types), None),
                map_inner_type=next(iter(map_hint_types), None),
            )
        )

    return _preamble


@beartype
def _rust_derecordized_map_ids(
    *,
    data: Value,
    unify_optional_fields: bool,
) -> frozenset[int]:
    """Return the ids of every dict widened to a plain map (issue #2910).

    Recomputes the record-shape mapping the same way
    ``compute_record_shapes`` does (collect, optionally unify, then drop
    the nested sibling-map families that cannot share one record shape)
    and returns the ids that the drop removed: exactly the maps whose
    scalar leaves are wrapped in the value enum and whose declared field
    type is the widened ``HashMap``.
    """
    raw_shapes_by_id = collect_record_shapes(data=data)
    unified_shapes_by_id = raw_shapes_by_id
    if unify_optional_fields:
        unified_shapes_by_id = unify_record_shapes(
            data=data, shapes_by_id=raw_shapes_by_id
        )
    widened_shapes_by_id = drop_unrecordizable_nested_sibling_maps(
        data=data,
        shapes_by_id=unified_shapes_by_id,
    )
    return frozenset(set(unified_shapes_by_id) - set(widened_shapes_by_id))


@beartype
def _rust_is_derecordized_map(*, value: dict[Scalar, Value]) -> bool:
    """Return whether *value* is a record-eligible dict that was widened
    to a plain map (issue #2910).

    A record-eligible dict (non-empty, string-keyed, not an ordered map)
    absent from the shape mapping was dropped by
    :func:`~literalizer._formatters.type_inference.drop_unrecordizable_nested_sibling_maps`,
    so it renders as a widened ``HashMap`` rather than a struct; an empty,
    non-string-keyed, or ordered-map dict is a genuine non-record field
    the ``RECORD`` strategy rejects instead.
    """
    return (
        not isinstance(value, OrderedMap)
        and bool(value)
        and all(isinstance(key, str) for key in value)
    )


@beartype
def _raise_for_derecordized_map_container_values(
    *, data: Value, widened_ids: frozenset[int]
) -> None:
    """Reject widened maps whose scalar enum cannot hold a value."""
    match data:
        case dict():
            if id(data) in widened_ids and any(
                isinstance(value, (dict, list, set)) for value in data.values()
            ):
                msg = (
                    "Rust cannot widen divergent record maps whose values "
                    "contain containers"
                )
                raise UnrepresentableInputError(msg)
            for value in data.values():
                _raise_for_derecordized_map_container_values(
                    data=value, widened_ids=widened_ids
                )
        case list() | set():
            for value in data:
                _raise_for_derecordized_map_container_values(
                    data=value, widened_ids=widened_ids
                )
        case _:
            return


@beartype
def _rust_narrow_derecordized_map_value_type(
    *,
    data: Value,
    wrap_ids: frozenset[int],
    date_type: str,
    datetime_type: str,
    map_value_typing: RecordMapValueTypings,
) -> str | None:
    """Return the single Rust type every widened-map scalar shares.

    Returns ``None`` when the widened maps genuinely mix scalar types
    (the value enum is then required), when there is nothing to widen,
    when any widened scalar is ``None`` (the payload-free ``Null``
    variant has no inner type a plain ``HashMap`` value could take), or
    when *map_value_typing* asks for the value enum whatever the data
    holds.
    """
    if map_value_typing is RecordMapValueTypings.WIDE:
        return None
    scalars = iter_wrapped_scalars(data=data, wrap_ids=wrap_ids)
    if len(scalars) == 0:
        return None
    inner_types = {
        _heterogeneous_variant_for_scalar(
            value=scalar,
            date_type=date_type,
            datetime_type=datetime_type,
        ).inner_type
        for scalar in scalars
    }
    if len(inner_types) != 1:
        return None
    (inner_type,) = inner_types
    return inner_type


@beartype
def _rust_record_wrap_ids_hook(
    *,
    params: _StrategyParams,
    narrowing: WidenedMapNarrowing,
) -> Callable[[Value], frozenset[int]]:
    """Return the ``RECORD`` strategy's ``compute_wrap_ids`` hook.

    The hook returns the widened-map ids whose scalars wrap in the
    value enum (issue #2910) and refreshes *narrowing*, the per-pass
    narrow-type cache the scalar wrapper reads (issue #3608).
    """

    @beartype
    def _compute_wrap_ids(data: Value, /) -> frozenset[int]:
        """Return the widened-map ids, refreshing the narrow-type
        cache.
        """
        wrap_ids = _rust_derecordized_map_ids(
            data=data,
            unify_optional_fields=params.unify_optional_fields,
        )
        narrowing.value_type = _rust_narrow_derecordized_map_value_type(
            data=data,
            wrap_ids=wrap_ids,
            date_type=params.date_type,
            datetime_type=params.datetime_type,
            map_value_typing=params.map_value_typing,
        )
        return wrap_ids

    return _compute_wrap_ids


@beartype
def _rust_narrowing_scalar_wrapper(
    *,
    params: _StrategyParams,
    narrowing: WidenedMapNarrowing,
) -> Callable[[Scalar, str], str]:
    """Return the ``RECORD`` strategy's widened-map scalar wrapper.

    When every widened scalar shares one concrete Rust type the plain
    ``HashMap`` already holds the bare literal, so no enum construction
    is needed (issue #3608); otherwise the scalar wraps in the value
    enum exactly as under ``TAGGED_ENUM``.
    """
    base_wrap_scalar = _rust_value_scalar_wrapper(params)

    @beartype
    def _wrap_scalar(raw_value: Scalar, formatted: str, /) -> str:
        """Construct the value-enum variant for a widened map."""
        if narrowing.value_type is not None:
            return formatted
        return base_wrap_scalar(raw_value, formatted)

    return _wrap_scalar


@beartype
def _rust_scalar_record_field_type(
    *, value: Scalar, date_type: str, datetime_type: str
) -> str:
    """Return the Rust field type for a scalar value."""
    signature = _heterogeneous_variant_for_scalar(
        value=value,
        date_type=date_type,
        datetime_type=datetime_type,
    )
    if signature.inner_type is None:
        return "Option<()>"
    return signature.inner_type


@beartype
def _rust_widen_tuple_integer_types(
    *, values: list[Value], element_types: list[str]
) -> list[str]:
    """Match tuple fields to the integer suffixes emitted for the
    values.
    """
    if int_widening_tier(items=values) is BeyondI64:
        return ["i128"] * len(values)
    return element_types


@beartype
def _rust_record_field_type(
    *,
    value: Value,
    date_type: str,
    datetime_type: str,
    derecordized_map_value_type: str,
    record_names: "dict[RecordShape, str]",
    shapes_by_id: "Mapping[int, RecordShape]",
    tuple_list_ids: frozenset[int],
    sequence_format_type_annotation: Callable[[str, int], str],
    sequence_supports_heterogeneity: bool,
) -> str:
    """Return the Rust struct field type for *value*.

    Scalar fields reuse :func:`_heterogeneous_variant_for_scalar`'s
    ``inner_type``.  A list field whose ``id`` is in *tuple_list_ids*
    is a tuple-eligible heterogeneous scalar array and is typed as a
    fixed-size tuple ``(T0, T1, ...)`` with one type per element
    (composing the ``TUPLE`` and ``RECORD`` strategies); any other list
    field uses ``Vec<T>`` over the inferred inner type.  Nested record
    fields use the corresponding generated struct name, looked up via
    *shapes_by_id* so unification-rewritten shapes match.  A
    record-eligible dict absent from *shapes_by_id* was widened to a
    plain map (issue #2910): its sibling maps could not share one record
    shape, so it renders as the widened ``HashMap<&'static str,
    {derecordized_map_value_type}>``.  That value type names the value
    enum whose variants wrap the widened scalar leaves, or -- when
    every widened scalar shares one concrete Rust type -- that bare
    type (issue #3608).
    """
    # An empty-list field has no element type to infer, so it falls
    # back to ``Vec<String>`` (the ``record_sequence`` fixture exercises
    # this).  A set-valued field, and a dict-valued field whose dict is
    # not record-eligible (empty, non-string-keyed, or an ordered map),
    # have no struct field type that matches the set or map literal
    # rendered for the value, so the ``case set()`` and the non-record
    # ``case dict()`` paths reject the input instead of emitting a
    # struct that fails to compile.
    match value:
        case [] if not sequence_supports_heterogeneity:
            return sequence_format_type_annotation("String", 0)
        case list() if (
            id(value) in tuple_list_ids or sequence_supports_heterogeneity
        ):
            element_types = [
                _rust_record_field_type(
                    value=item,
                    date_type=date_type,
                    datetime_type=datetime_type,
                    derecordized_map_value_type=derecordized_map_value_type,
                    record_names=record_names,
                    shapes_by_id=shapes_by_id,
                    tuple_list_ids=tuple_list_ids,
                    sequence_format_type_annotation=(
                        sequence_format_type_annotation
                    ),
                    sequence_supports_heterogeneity=(
                        sequence_supports_heterogeneity
                    ),
                )
                for item in value
            ]
            element_types = _rust_widen_tuple_integer_types(
                values=value, element_types=element_types
            )
            trailing_comma = ""
            if len(element_types) == 1:
                trailing_comma = ","
            return f"({', '.join(element_types)}{trailing_comma})"
        case list():
            inner_types = [
                _rust_record_field_type(
                    value=item,
                    date_type=date_type,
                    datetime_type=datetime_type,
                    derecordized_map_value_type=derecordized_map_value_type,
                    record_names=record_names,
                    shapes_by_id=shapes_by_id,
                    tuple_list_ids=tuple_list_ids,
                    sequence_format_type_annotation=(
                        sequence_format_type_annotation
                    ),
                    sequence_supports_heterogeneity=(
                        sequence_supports_heterogeneity
                    ),
                )
                for item in value
            ]
            return sequence_format_type_annotation(
                _unify_rust_types(types=inner_types), len(value)
            )
        case dict():
            shape = shapes_by_id.get(id(value))
            if shape is not None and shape in record_names:
                return record_names[shape]
            if _rust_is_derecordized_map(value=value):
                return f"HashMap<&'static str, {derecordized_map_value_type}>"
            msg = (
                "Rust cannot represent a non-record dict (empty, "
                "non-string-keyed, or an ordered map) as a field "
                "under the RECORD heterogeneous strategy"
            )
            raise UnrepresentableInputError(msg)
        case set():
            msg = (
                "Rust cannot represent a set-valued field under the "
                "RECORD heterogeneous strategy"
            )
            raise UnrepresentableInputError(msg)
        case _:
            return _rust_scalar_record_field_type(
                value=value, date_type=date_type, datetime_type=datetime_type
            )


@beartype
def _rust_record_field_identifier(key: str, /) -> str:
    """Return the Rust struct field name for dict *key*.

    A key that collides with a Rust keyword is escaped as a raw
    identifier (``r#type``) so the struct declaration and its literals
    compile (issue #2880).  Keys that no escape can rescue are rejected
    by :func:`_validate_rust_record_field_key` before rendering, so
    they never reach this helper.
    """
    if key in _RUST_RAW_ESCAPABLE_KEYWORDS:
        return f"r#{key}"
    return key


@beartype
def _validate_rust_record_field_key(*, key: str) -> None:
    """Raise for a dict key that cannot name a Rust struct field.

    ``crate``/``self``/``super``/``Self`` are keywords ``rustc``
    rejects even in raw-identifier form, ``_`` is the reserved
    wildcard identifier, and a key that is not identifier-shaped text
    (e.g. it contains ``-`` or a space) is beyond what raw-identifier
    escaping can express.
    """
    if (
        key in _RUST_UNUSABLE_FIELD_KEYS
        or _RUST_IDENTIFIER.match(string=key) is None
    ):
        msg = (
            f"Rust cannot represent the dict key {key!r} as a struct "
            f"field name under the RECORD heterogeneous strategy: it "
            f"is not usable as a Rust identifier and raw-identifier "
            f"escaping (r#...) cannot express it"
        )
        raise UnrepresentableInputError(msg)


@beartype
@dataclasses.dataclass(frozen=True, kw_only=True)
class _FieldVariantRecordShape(RecordShape):
    """A record shape split off from same-key-set dicts whose field
    types conflict.

    Two dicts with equal key tuples share one :class:`RecordShape`,
    but when a field's value type differs between them (e.g. the
    nested record under a key has different fields) they cannot share
    one generated struct: the declaration would take the field types
    of the first dict, and the literal for the other dict would not
    compile (issue #2881).  :func:`_refine_record_shapes` gives each
    conflicting group its own instance of this subclass; ``variant``
    tells the groups apart, numbered in document order of each
    group's first dict.  The subclass never compares equal to a plain
    :class:`RecordShape`, so every shape-keyed lookup treats each
    group as a distinct record shape.
    """

    variant: int


# Signature slot for a key a dict lacks (possible only for a
# unification-added optional key).  Dicts that differ solely in which
# optional keys they carry stay in one group (see
# :func:`_present_signatures_agree`), so this slot value only tells
# dicts apart once some key's present values already conflict.
_ABSENT_FIELD: str = "<absent field>"


@beartype
def _unify_signatures(*, signatures: Sequence[Hashable]) -> Hashable:
    """Mirror :func:`_unify_rust_types` at the signature level.

    A repeated signature collapses; all-integer signatures widen to
    the largest width, matching the ``Vec`` element type
    :func:`_rust_record_field_type` declares.  Any other mix keeps the
    distinct tuple; that fallback is only reached for element mixes
    :func:`~literalizer._checks.check_data` rejects right after shape
    computation, so it never influences emitted code and only has to
    be deterministic.
    """
    unique = list(dict.fromkeys(signatures))
    integer_signatures = [
        signature
        for signature in unique
        if isinstance(signature, str) and signature in {"i32", "i64", "i128"}
    ]
    match unique:
        case [only]:
            return only
        case _ if len(integer_signatures) == len(unique):
            return _unify_rust_types(types=integer_signatures)
        case _:
            return tuple(unique)


@beartype
def _scalar_field_type_signature(
    *, value: Scalar, date_type: str, datetime_type: str
) -> Hashable:
    """Return the field signature for a scalar value."""
    signature = _heterogeneous_variant_for_scalar(
        value=value,
        date_type=date_type,
        datetime_type=datetime_type,
    )
    if signature.inner_type is None:
        return "Option<()>"
    return signature.inner_type


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class _TupleFieldSignature:
    """The Rust type signature of each tuple element."""

    elements: tuple[Hashable, ...]


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class _SequenceFieldSignature:
    """A Rust sequence constructor and its element signature."""

    constructor: str
    element: Hashable


@beartype
def _record_field_type_signature(
    *,
    value: Value,
    group_of: Mapping[int, Hashable],
    tuple_list_ids: frozenset[int],
    date_type: str,
    datetime_type: str,
    sequence_format_type_annotation: Callable[[str, int], str],
    sequence_supports_heterogeneity: bool,
) -> Hashable:
    """Return a structural stand-in for the Rust type
    :func:`_rust_record_field_type` would declare for *value*.

    Mirrors that function branch for branch, except that a nested
    record dict is represented by its current refinement group token
    (struct names are not assigned during refinement) and values that
    :func:`_rust_record_field_type` rejects (sets, non-record dicts)
    map to fixed tokens: such values are rejected later either way, so
    the signature only has to avoid splitting on them.  Two field
    values with different signatures would be declared with different
    Rust types, so their parent dicts cannot share one generated
    struct.
    """

    @beartype
    def recurse(*, item: Value) -> Hashable:
        """Return the signature of one nested element of *value*."""
        return _record_field_type_signature(
            value=item,
            group_of=group_of,
            tuple_list_ids=tuple_list_ids,
            date_type=date_type,
            datetime_type=datetime_type,
            sequence_format_type_annotation=sequence_format_type_annotation,
            sequence_supports_heterogeneity=(sequence_supports_heterogeneity),
        )

    match value:
        case [] if not sequence_supports_heterogeneity:
            return sequence_format_type_annotation("String", 0)
        case list() if (
            id(value) in tuple_list_ids or sequence_supports_heterogeneity
        ):
            return _TupleFieldSignature(
                elements=tuple(recurse(item=item) for item in value)
            )
        case list():
            element_signatures = [recurse(item=item) for item in value]
            return _SequenceFieldSignature(
                constructor=sequence_format_type_annotation("T", len(value)),
                element=_unify_signatures(signatures=element_signatures),
            )
        case dict() if id(value) in group_of:
            return group_of[id(value)]
        case dict():
            fallback_signature = "<non-record dict>"
        case set():
            fallback_signature = "<set>"
        case _:
            return _scalar_field_type_signature(
                value=value, date_type=date_type, datetime_type=datetime_type
            )
    return fallback_signature


@beartype
def _record_dicts_in_document_order(
    *,
    data: Value,
    shapes_by_id: Mapping[int, RecordShape],
) -> list[dict[Scalar, Value]]:
    """Return every record-shaped dict in *data*, in document order.

    A dict aliased into the tree more than once (e.g. via a YAML
    anchor) appears once.
    """
    ordered: list[dict[Scalar, Value]] = []
    seen: set[int] = set()

    @beartype
    def walk(*, node: Value) -> None:
        """Append record dicts under *node* in document order."""
        match node:
            case dict():
                if id(node) in shapes_by_id and id(node) not in seen:
                    seen.add(id(node))
                    ordered.append(node)
                for child in node.values():
                    walk(node=child)
            case list():
                for item in node:
                    walk(node=item)
            case _:
                return

    walk(node=data)
    return ordered


@beartype
def _instance_signature(
    *,
    instance: dict[Scalar, Value],
    shape: RecordShape,
    group_of: Mapping[int, Hashable],
    tuple_list_ids: frozenset[int],
    date_type: str,
    datetime_type: str,
    sequence_format_type_annotation: Callable[[str, int], str],
    sequence_supports_heterogeneity: bool,
) -> tuple[Hashable, ...]:
    """Return the per-key field-type signatures of *instance*, in
    shape-key order, with :data:`_ABSENT_FIELD` for a key it lacks.
    """
    collected_entries: list[Hashable] = []
    field_signature: Hashable
    for entry_key in shape.keys:
        field_signature = _ABSENT_FIELD
        if entry_key in instance:
            field_signature = _record_field_type_signature(
                value=instance[entry_key],
                group_of=group_of,
                tuple_list_ids=tuple_list_ids,
                date_type=date_type,
                datetime_type=datetime_type,
                sequence_format_type_annotation=sequence_format_type_annotation,
                sequence_supports_heterogeneity=sequence_supports_heterogeneity,
            )
        collected_entries.append(field_signature)
    return tuple(collected_entries)


@beartype
def _present_signatures_agree(
    *,
    member_signatures: Sequence[tuple[Hashable, ...]],
) -> bool:
    """Return ``True`` when, for every key slot, the present
    (non-absent) signatures across *member_signatures* are all equal,
    i.e. the group's dicts can share one struct declaration.
    """
    key_count = len(member_signatures[0])
    for slot in range(key_count):
        present = {
            signatures[slot]
            for signatures in member_signatures
            if signatures[slot] != _ABSENT_FIELD
        }
        if len(present) > 1:
            return False
    return True


@beartype
def _regroup_by_field_signatures(
    *,
    instances: Sequence[dict[Scalar, Value]],
    shapes_by_id: Mapping[int, RecordShape],
    group_of: Mapping[int, Hashable],
    tuple_list_ids: frozenset[int],
    date_type: str,
    datetime_type: str,
    sequence_format_type_annotation: Callable[[str, int], str],
    sequence_supports_heterogeneity: bool,
) -> dict[int, Hashable]:
    """Run one refinement round: split each group of *group_of* whose
    members' field signatures conflict, keeping agreeing groups whole.
    """
    members_by_group: dict[Hashable, list[dict[Scalar, Value]]] = {}
    for instance in instances:
        members_by_group.setdefault(group_of[id(instance)], []).append(
            instance
        )
    new_group_of: dict[int, Hashable] = {}
    for token, members in members_by_group.items():
        member_signatures = [
            _instance_signature(
                instance=member,
                shape=shapes_by_id[id(member)],
                group_of=group_of,
                tuple_list_ids=tuple_list_ids,
                date_type=date_type,
                datetime_type=datetime_type,
                sequence_format_type_annotation=(
                    sequence_format_type_annotation
                ),
                sequence_supports_heterogeneity=(
                    sequence_supports_heterogeneity
                ),
            )
            for member in members
        ]
        if _present_signatures_agree(member_signatures=member_signatures):
            for member in members:
                new_group_of[id(member)] = token
        else:
            for member, signatures in zip(
                members, member_signatures, strict=True
            ):
                new_group_of[id(member)] = (token, signatures)
    return new_group_of


@beartype
def _partition(
    *,
    instances: Sequence[dict[Scalar, Value]],
    group_of: Mapping[int, Hashable],
) -> frozenset[tuple[int, ...]]:
    """Return the grouping of *instances* induced by *group_of* in a
    form comparable across refinement rounds (group tokens change
    representation between rounds even when the grouping does not).
    """
    ids_by_group: dict[Hashable, list[int]] = {}
    for instance in instances:
        ids_by_group.setdefault(group_of[id(instance)], []).append(
            id(instance)
        )
    return frozenset(tuple(ids) for ids in ids_by_group.values())


@beartype
def _materialize_refined_shapes(
    *,
    instances: Sequence[dict[Scalar, Value]],
    shapes_by_id: Mapping[int, RecordShape],
    group_of: Mapping[int, Hashable],
) -> dict[int, RecordShape]:
    """Map each dict to its refined shape.

    A shape whose dicts all landed in one group keeps its original
    :class:`RecordShape` object, so unaffected inputs render exactly
    as before; a split shape's groups become
    :class:`_FieldVariantRecordShape` instances numbered in document
    order of each group's first dict.
    """
    tokens_by_shape: dict[RecordShape, set[Hashable]] = {}
    for instance in instances:
        tokens_by_shape.setdefault(shapes_by_id[id(instance)], set()).add(
            group_of[id(instance)]
        )
    shape_for_token: dict[Hashable, RecordShape] = {}
    variant_counter: Counter[RecordShape] = Counter()
    refined: dict[int, RecordShape] = {}
    for instance in instances:
        token = group_of[id(instance)]
        base = shapes_by_id[id(instance)]
        if token not in shape_for_token:
            if len(tokens_by_shape[base]) == 1:
                shape_for_token[token] = base
            else:
                shape_for_token[token] = _FieldVariantRecordShape(
                    keys=base.keys,
                    optional_keys=base.optional_keys,
                    variant=variant_counter[base],
                )
                variant_counter[base] += 1
        refined[id(instance)] = shape_for_token[token]
    return refined


@beartype
def _refine_record_shapes(
    *,
    data: Value,
    shapes_by_id: Mapping[int, RecordShape],
    tuple_list_ids: frozenset[int],
    date_type: str,
    datetime_type: str,
    sequence_format_type_annotation: Callable[[str, int], str],
    sequence_supports_heterogeneity: bool,
) -> dict[int, RecordShape]:
    """Split record shapes whose dicts disagree on a field's Rust type.

    *shapes_by_id* keys shapes by key tuple (plus optional-field
    unification), so two dicts with the same keys share a shape even
    when a field's value type differs between them; declaring the
    field with the type from the first dict then makes the literal
    for the other dict fail to compile (issue #2881).  This pass
    splits each shape's dicts into groups by per-field type signature
    so each group gets its own generated struct.  Sibling lists
    spanning split groups then fail
    :func:`~literalizer._checks.check_data`'s mixed-record-shape gate
    (the honest heterogeneous-siblings outcome) instead of silently
    emitting mismatched field types, while groups that never share a
    list each render as a genuinely distinct struct that compiles.

    Signatures reference nested records by group, so the grouping is
    computed to a fixed point: splitting a nested shape can in turn
    split the shape of the dicts embedding it.  Dicts that differ only
    in which unification-added optional keys they carry stay in one
    group (see :func:`_present_signatures_agree`).
    """
    instances = _record_dicts_in_document_order(
        data=data,
        shapes_by_id=shapes_by_id,
    )
    group_of: dict[int, Hashable] = {
        id(instance): shapes_by_id[id(instance)] for instance in instances
    }
    while True:
        regrouped = _regroup_by_field_signatures(
            instances=instances,
            shapes_by_id=shapes_by_id,
            group_of=group_of,
            tuple_list_ids=tuple_list_ids,
            date_type=date_type,
            datetime_type=datetime_type,
            sequence_format_type_annotation=sequence_format_type_annotation,
            sequence_supports_heterogeneity=(sequence_supports_heterogeneity),
        )
        old_partition = _partition(instances=instances, group_of=group_of)
        new_partition = _partition(instances=instances, group_of=regrouped)
        if new_partition == old_partition:
            break
        group_of = regrouped
    return _materialize_refined_shapes(
        instances=instances,
        shapes_by_id=shapes_by_id,
        group_of=group_of,
    )


@beartype
def _assign_record_struct_names(
    *,
    ordered_shapes: Sequence[RecordShape],
    record_prefix: str,
    record_shape_names: Mapping[frozenset[str], str],
) -> dict[RecordShape, str]:
    """Assign a struct name to each shape, in document order.

    A shape whose key set is mapped in *record_shape_names* takes the
    custom name; the auto ``{prefix}{index}`` counter advances only
    for the unmapped shapes.  When more than one distinct shape
    carries a custom-named key set (same keys but conflicting field
    types or key order -- see :func:`_refine_record_shapes`), the
    custom name cannot identify one struct, so the input is rejected
    rather than emitting duplicate ``struct`` declarations under that
    name.
    """
    key_set_counts = Counter(frozenset(shape.keys) for shape in ordered_shapes)
    names: dict[RecordShape, str] = {}
    prefix_index = 0
    for shape in ordered_shapes:
        key_set = frozenset(shape.keys)
        custom = record_shape_names.get(key_set)
        if custom is None:
            names[shape] = f"{record_prefix}{prefix_index}"
            prefix_index += 1
        elif key_set_counts[key_set] > 1:
            sorted_keys = ", ".join(sorted(key_set))
            msg = (
                f"record_shape_names maps the key set {{{sorted_keys}}} "
                f"to {custom!r}, but the data contains multiple distinct "
                f"record shapes with that key set (their field types or "
                f"key order differ), so one custom name cannot identify "
                f"one generated struct"
            )
            raise UnrepresentableInputError(msg)
        else:
            names[shape] = custom
    return names


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class _RecordShapes:
    """Refined record shapes and the lists rendered as native tuples."""

    by_id: Mapping[int, RecordShape]
    tuple_list_ids: frozenset[int]


@beartype
def _collect_rust_record_shapes(
    *,
    data: Value,
    params: _StrategyParams,
    enable_tuples: bool,
    raw_shapes_by_id: dict[int, RecordShape],
) -> _RecordShapes:
    """Collect, widen and refine the Rust record shapes."""
    unified_shapes_by_id = raw_shapes_by_id
    if params.unify_optional_fields:
        unified_shapes_by_id = unify_record_shapes(
            data=data, shapes_by_id=raw_shapes_by_id
        )
    widened_shapes_by_id = drop_unrecordizable_nested_sibling_maps(
        data=data,
        shapes_by_id=unified_shapes_by_id,
    )
    if enable_tuples:
        effective_tuple_list_ids = collect_tuple_list_ids(data=data)
    else:
        effective_tuple_list_ids = frozenset[int]()
    shapes_by_id = _refine_record_shapes(
        data=data,
        shapes_by_id=widened_shapes_by_id,
        tuple_list_ids=(effective_tuple_list_ids),
        date_type=params.date_type,
        datetime_type=params.datetime_type,
        sequence_format_type_annotation=(
            params.sequence_format_type_annotation
        ),
        sequence_supports_heterogeneity=(
            params.sequence_supports_heterogeneity
        ),
    )

    return _RecordShapes(
        by_id=shapes_by_id, tuple_list_ids=effective_tuple_list_ids
    )


@beartype
def _record_behavior_impl(
    params: _StrategyParams,
    /,
    *,
    enable_tuples: bool,
) -> HeterogeneousBehavior:
    """RECORD strategy: render record-shaped dicts as struct literals."""
    # ``name_cache`` and ``id_to_shape`` are rebuilt on every
    # ``compute_record_shapes`` call so concurrent ``literalize``
    # invocations on the same cached Rust spec (e.g. variant golden
    # tests reuse one instance) cannot leak shape -> name assignments
    # from a previous call.
    name_cache: dict[RecordShape, str] = {}
    id_to_shape: dict[int, RecordShape] = {}

    @beartype
    def _alias_ids(id_map: Mapping[int, int], /) -> None:
        """Reuse resolved record shapes for their source containers."""
        id_to_shape.update(
            {
                source_id: id_to_shape[inferred_id]
                for inferred_id, source_id in id_map.items()
                if inferred_id in id_to_shape
            }
        )

    @beartype
    def _compute_shapes(data: Value, /) -> Mapping[int, RecordShape]:
        """Walk *data* and return ``id(dict)`` -> :class:`RecordShape`.

        With ``unify_optional_fields`` on, multiple ids collapse to a
        shared unified shape (see :func:`unify_record_shapes`); shapes
        whose dicts disagree on a field's Rust type are then split so
        each field-type group gets its own struct (see
        :func:`_refine_record_shapes`).  Re-populates the shared
        caches in document order so the preamble's struct names match
        the rendered literals.
        """
        record_shapes = _collect_rust_record_shapes(
            data=data,
            params=params,
            enable_tuples=enable_tuples,
            raw_shapes_by_id=collect_record_shapes(data=data),
        )
        shapes_by_id = record_shapes.by_id
        name_cache.clear()
        id_to_shape.clear()
        id_to_shape.update(shapes_by_id)
        ordered = _ordered_record_shapes(
            data=data,
            shapes_by_id=shapes_by_id,
        )
        for shape in ordered:
            for key in shape.keys:
                _validate_rust_record_field_key(key=key)
        name_cache.update(
            _assign_record_struct_names(
                ordered_shapes=ordered,
                record_prefix=params.record_prefix,
                record_shape_names=params.record_shape_names,
            )
        )
        return shapes_by_id

    @beartype
    def _render_literal(
        value: "dict[Scalar, Value]", fields: Mapping[str, str], /
    ) -> RenderedRecordLiteral | None:
        """Render a record-shape dict as a Rust struct literal.

        Looks up *value*'s (possibly unified) shape from the
        ``compute_record_shapes`` mapping populated during
        ``check_data``.  A record-eligible dict absent from that mapping
        was widened to a plain map (issue #2910) -- its sibling maps
        could not share one record shape -- so ``None`` is returned and
        the shared formatter renders it as the widened ``HashMap``
        instead.
        Iterates the unified shape's keys: keys missing from this
        instance render as ``None``; keys marked optional render as
        ``Some(value)``; required keys render bare.  Returns the
        structured pieces (``Name {``, one entry per field, ``}``,
        single-space compact padding) the shared record-layout code
        assembles into compact or multiline form.
        """
        if id(value) not in id_to_shape:
            return None
        shape = id_to_shape[id(value)]
        parts: list[str] = []
        for key in shape.keys:
            field_name = _rust_record_field_identifier(key)
            if key in fields:
                formatted = fields[key]
                if key in shape.optional_keys:
                    parts.append(f"{field_name}: Some({formatted})")
                else:
                    parts.append(f"{field_name}: {formatted}")
            else:
                parts.append(f"{field_name}: None")
        return RenderedRecordLiteral(
            head=f"{name_cache[shape]} {{",
            entries=tuple(parts),
            closer="}",
            compact_pad=" ",
        )

    narrowing = WidenedMapNarrowing()

    return HeterogeneousBehavior(
        skip_scalar_checks=False,
        compute_wrap_ids=_rust_record_wrap_ids_hook(
            params=params,
            narrowing=narrowing,
        ),
        wrap_scalar=_rust_narrowing_scalar_wrapper(
            params=params,
            narrowing=narrowing,
        ),
        wrap_non_scalar=None,
        wrap_empty_container=None,
        empty_container_literal_overrides=no_empty_container_literal_overrides,
        compute_call_slot_wrap_ids=no_compute_call_slot_wrap_ids,
        dict_open_for_wrap_ids=None,
        widens_nested_maps_by_wrapping_scalars=False,
        widens_unrecordizable_nested_sibling_maps=True,
        render_record_literal=_render_literal,
        compute_record_shapes=_compute_shapes,
        render_tuple_literal=None,
        compute_tuple_list_ids=None,
        alias_record_ids=_alias_ids,
    )


@beartype
def _build_record_behavior(
    params: _StrategyParams,
    /,
) -> HeterogeneousBehavior:
    """RECORD strategy: render record-shaped dicts as struct literals."""
    return _record_behavior_impl(params, enable_tuples=False)


@beartype
def _render_rust_tuple(
    value: list[Value], elements: Sequence[str], /
) -> RenderedTupleLiteral:
    """Render a heterogeneous scalar array as a Rust tuple literal.

    ``collect_tuple_list_ids`` only marks arrays spanning at least two
    distinct scalar buckets, so a Rust tuple here always has at least
    two elements and never needs the 1-tuple ``(e0,)`` trailing comma.
    The shared record-layout assembler joins *elements* into the
    compact ``(a, b)`` or one-per-line multiline form; *value* is
    unused because every element is already formatted.
    """
    del value
    return RenderedTupleLiteral(
        head="(",
        entries=tuple(elements),
        closer=")",
        compact_pad="",
        # ``(a,\n    b,\n)`` is valid Rust, so keep the language-wide
        # trailing-comma policy (``True``) for the multiline form.
        multiline_trailing_comma=True,
    )


@beartype
def _rust_tuple_nested_vec_format(
    default_type: str, /
) -> SequenceFormatConfig:
    """Build the ``TUPLE_NESTED_VEC`` sequence syntax configuration."""
    return sequence_format_factory(
        open_template="vec![",
        close="]",
        supports_heterogeneity=False,
        single_element_trailing_comma=False,
        single_element_template=None,
        supports_trailing_comma=True,
        empty_template="Vec::<{type}>::new()",
        preamble_lines=(),
        format_entry=passthrough_sequence_entry,
        typed_opener_fallback_template=None,
    )(default_type)


# These compatibility helpers are reached only through the runtime-checked
# _rust_tuple_list_ids boundary. Leaving them without runtime decorators
# preserves the traversal cost of the former nested functions.
def _rust_tuple_eligible(value: list[Value], /) -> bool:
    """Return whether one list needs a tuple around mixed shapes."""
    return len({type(item) for item in value}) > 1 and any(
        isinstance(item, (dict, list, set)) for item in value
    )


def _rust_vec_values_compatible(left: Value, right: Value, /) -> bool:
    """Return whether two values can occupy one Vec slot."""
    if not isinstance(left, list) or not isinstance(right, list):
        return type(left) is type(right)
    if len(left) == 0:
        return not _rust_tuple_eligible(right)
    if len(right) == 0:
        return not _rust_tuple_eligible(left)
    left_tuple = _rust_tuple_eligible(left)
    right_tuple = _rust_tuple_eligible(right)
    if left_tuple != right_tuple:
        return False
    if left_tuple:
        return len(left) == len(right) and all(
            _rust_vec_values_compatible(left_item, right_item)
            for left_item, right_item in zip(left, right, strict=True)
        )
    return _rust_vec_values_compatible(left[0], right[0])


def _rust_vec_siblings_uniform(value: list[Value], /) -> bool:
    """Return whether every item has one compatible Rust type."""
    return all(
        _rust_vec_values_compatible(left, right)
        for index, left in enumerate(iterable=value)
        for right in value[index + 1 :]
    )


@beartype
def _rust_tuple_list_ids(data: Value, /) -> frozenset[int]:
    """Return scalar and mixed-shape lists rendered as Rust tuples.

    The shared collector handles heterogeneous scalar lists. Rust can
    additionally use a tuple for a list mixing scalar and collection
    elements, leaving homogeneous nested lists to the configured ``Vec``
    renderer (issue #4776).
    """
    found = set(collect_tuple_list_ids(data=data))

    @beartype
    def _walk(value: Value, /, *, inside_uniform_list: bool) -> None:
        """Collect mixed scalar/collection lists recursively."""
        match value:
            case dict():
                children: Iterable[Value] = value.values()
                children_inside_uniform_list = True
            case list():
                eligible = _rust_tuple_eligible(value)
                if inside_uniform_list and eligible:
                    found.add(id(value))
                children = value
                children_inside_uniform_list = eligible or (
                    inside_uniform_list and _rust_vec_siblings_uniform(value)
                )
            case _:
                return
        for item in children:
            _walk(
                item,
                inside_uniform_list=children_inside_uniform_list,
            )

    _walk(data, inside_uniform_list=True)
    return frozenset(found)


@beartype
def _build_tuple_behavior(
    params: _StrategyParams,
    /,
) -> HeterogeneousBehavior:
    """TUPLE strategy: render heterogeneous scalar arrays as fixed-size
    tuples.

    Composes the ``RECORD`` behavior (so a record field whose value is
    such an array becomes a tuple-typed struct field) and adds the
    tuple render hook plus the list-id collector that
    :func:`~literalizer._checks.check_data` uses to carve those arrays
    out of the heterogeneous-scalar checks.
    """
    record_behavior = _record_behavior_impl(params, enable_tuples=True)
    return dataclasses.replace(
        record_behavior,
        render_tuple_literal=_render_rust_tuple,
        compute_tuple_list_ids=_rust_tuple_list_ids,
    )


@beartype
def _ordered_record_shapes(
    *,
    data: Value,
    shapes_by_id: Mapping[int, RecordShape],
) -> list[RecordShape]:
    """Return record shapes in document order, one entry per distinct
    shape.
    """
    ordered: list[RecordShape] = []
    seen: set[RecordShape] = set()
    _accumulate_ordered_shapes(
        data=data,
        shapes_by_id=shapes_by_id,
        ordered=ordered,
        seen=seen,
    )
    return ordered


@beartype
def _accumulate_ordered_shapes(
    *,
    data: Value,
    shapes_by_id: Mapping[int, RecordShape],
    ordered: list[RecordShape],
    seen: set[RecordShape],
) -> None:
    """Walk *data* and append each newly-seen record shape to
    *ordered*.
    """
    match data:
        case dict():
            if id(data) in shapes_by_id:
                shape = shapes_by_id[id(data)]
                if shape not in seen:
                    seen.add(shape)
                    ordered.append(shape)
            for value in data.values():
                _accumulate_ordered_shapes(
                    data=value,
                    shapes_by_id=shapes_by_id,
                    ordered=ordered,
                    seen=seen,
                )
        case list():
            for item in data:
                _accumulate_ordered_shapes(
                    data=item,
                    shapes_by_id=shapes_by_id,
                    ordered=ordered,
                    seen=seen,
                )
        case _:
            return


@beartype
def _record_preamble_impl(
    params: _StrategyParams,
    /,
    *,
    enable_tuples: bool,
) -> Callable[[Value], tuple[str, ...]]:
    """Emit ``struct`` declarations for each record shape in the data.

    When *enable_tuples* is ``True`` (the ``TUPLE`` strategy, which
    composes ``RECORD``) a record field whose value is a tuple-eligible
    heterogeneous scalar array is typed as a fixed-size tuple rather
    than ``Vec<T>``; tuples themselves need no declaration so the
    struct blocks are the entire preamble either way.
    """

    @beartype
    def _preamble(data: Value, /) -> tuple[str, ...]:
        """Build struct declarations for every record shape in *data*."""
        raw_shapes_by_id = collect_record_shapes(data=data)
        if len(raw_shapes_by_id) == 0:
            return ()
        record_shapes = _collect_rust_record_shapes(
            data=data,
            params=params,
            enable_tuples=enable_tuples,
            raw_shapes_by_id=raw_shapes_by_id,
        )
        shapes_by_id = record_shapes.by_id
        tuple_list_ids = record_shapes.tuple_list_ids
        ordered_shapes: list[RecordShape] = []
        seen: set[RecordShape] = set()
        field_values: dict[RecordShape, dict[str, Value]] = {}
        _gather_record_field_values(
            data=data,
            shapes_by_id=shapes_by_id,
            ordered_shapes=ordered_shapes,
            seen=seen,
            field_values=field_values,
        )
        record_names = _assign_record_struct_names(
            ordered_shapes=ordered_shapes,
            record_prefix=params.record_prefix,
            record_shape_names=params.record_shape_names,
        )
        emit_order: list[RecordShape] = []
        emit_seen: set[RecordShape] = set()
        _accumulate_emit_order(
            data=data,
            shapes_by_id=shapes_by_id,
            emit_ordered=emit_order,
            emit_seen=emit_seen,
        )
        # A widened nested sibling map (issue #2910) renders as a
        # ``HashMap`` whose scalar leaves wrap in the value enum -- or,
        # when every widened scalar shares one concrete Rust type, as a
        # plain ``HashMap`` of that bare type with no enum at all
        # (issue #3608).
        wrap_ids = _rust_derecordized_map_ids(
            data=data,
            unify_optional_fields=params.unify_optional_fields,
        )
        narrow_value_type = _rust_narrow_derecordized_map_value_type(
            data=data,
            wrap_ids=wrap_ids,
            date_type=params.date_type,
            datetime_type=params.datetime_type,
            map_value_typing=params.map_value_typing,
        )
        struct_blocks: list[str] = []
        for shape in emit_order:
            block: list[str] = [
                "#[derive(Clone)]",
                f"pub struct {record_names[shape]} {{",
            ]
            for key in shape.keys:
                example = field_values[shape].get(key)
                effective_derecordized_map_value_type = narrow_value_type
                if effective_derecordized_map_value_type is None:
                    effective_derecordized_map_value_type = params.enum_name
                field_type = _rust_record_field_type(
                    value=example,
                    date_type=params.date_type,
                    datetime_type=params.datetime_type,
                    derecordized_map_value_type=(
                        effective_derecordized_map_value_type
                    ),
                    record_names=record_names,
                    shapes_by_id=shapes_by_id,
                    tuple_list_ids=tuple_list_ids,
                    sequence_format_type_annotation=(
                        params.sequence_format_type_annotation
                    ),
                    sequence_supports_heterogeneity=(
                        params.sequence_supports_heterogeneity
                    ),
                )
                if key in shape.optional_keys:
                    field_type = f"Option<{field_type}>"
                field_name = _rust_record_field_identifier(key)
                block.append(f"    pub {field_name}: {field_type},")
            block.append("}")
            struct_blocks.append("\n".join(block))
        enum_lines: Sequence[str]
        if narrow_value_type is not None:
            enum_lines = ()
        else:
            enum_lines = _rust_value_enum_lines(
                scalars=iter_wrapped_scalars(data=data, wrap_ids=wrap_ids),
                enum_name=params.enum_name,
                date_type=params.date_type,
                datetime_type=params.datetime_type,
                include_list_variant=False,
                include_map_variant=False,
                list_inner_type=None,
                map_inner_type=None,
            )
        enum_block: tuple[str, ...] = ()
        if len(enum_lines) > 0:
            enum_block = ("\n".join(enum_lines),)
        return enum_block + tuple(struct_blocks)

    return _preamble


@beartype
def _build_record_preamble(
    params: _StrategyParams,
    /,
) -> Callable[[Value], tuple[str, ...]]:
    """RECORD strategy: emit ``struct`` declarations for each shape."""
    return _record_preamble_impl(params, enable_tuples=False)


@beartype
def _build_tuple_preamble(
    params: _StrategyParams,
    /,
) -> Callable[[Value], tuple[str, ...]]:
    """TUPLE strategy: emit ``struct`` declarations (tuples themselves
    need no preamble), typing tuple-eligible record fields as fixed-size
    tuples.
    """
    return _record_preamble_impl(params, enable_tuples=True)


@beartype
def _accumulate_emit_order(
    *,
    data: Value,
    shapes_by_id: Mapping[int, RecordShape],
    emit_ordered: list[RecordShape],
    emit_seen: set[RecordShape],
) -> None:
    """Walk *data* post-order to emit each shape after its
    dependencies.
    """
    match data:
        case dict():
            for value in data.values():
                _accumulate_emit_order(
                    data=value,
                    shapes_by_id=shapes_by_id,
                    emit_ordered=emit_ordered,
                    emit_seen=emit_seen,
                )
            shape = shapes_by_id.get(id(data))
            if shape is not None and shape not in emit_seen:
                emit_seen.add(shape)
                emit_ordered.append(shape)
        case list():
            for item in data:
                _accumulate_emit_order(
                    data=item,
                    shapes_by_id=shapes_by_id,
                    emit_ordered=emit_ordered,
                    emit_seen=emit_seen,
                )
        case _:
            return


@beartype
def _gather_record_field_values(
    *,
    data: Value,
    shapes_by_id: Mapping[int, RecordShape],
    ordered_shapes: list["RecordShape"],
    seen: set["RecordShape"],
    field_values: dict["RecordShape", dict[str, Value]],
) -> None:
    """Walk *data* recording the first observed value for each
    (shape, key) pair, in document order.
    """
    children: Iterable[Value]
    match data:
        case dict():
            shape = shapes_by_id.get(id(data))
            if shape is not None:
                if shape not in seen:
                    seen.add(shape)
                    ordered_shapes.append(shape)
                    field_values[shape] = {}
                # Iterate ``shape.keys`` (guaranteed strings) rather than
                # ``data.items()`` so ``stored`` keeps its ``dict[str, ...]``
                # type without per-key type narrowing.  First occurrence
                # wins, so later same-shape siblings don't overwrite the
                # example values used for type inference.
                stored = field_values[shape]
                for key in shape.keys:
                    if key not in stored and key in data:
                        stored[key] = data[key]
            # Non-record dicts (empty, non-string-keyed, or an ordered
            # map) sitting next to record dicts have no precise Rust
            # component type under the RECORD strategy (#2317).  Keep
            # walking its values so a record dict nested deeper inside
            # one is still found, even though
            # :func:`_rust_record_field_type` later rejects such a dict
            # when it is itself a record field.
            children = list(data.values())
        case list():
            children = data
        case _:
            return
    for child in children:
        _gather_record_field_values(
            data=child,
            shapes_by_id=shapes_by_id,
            ordered_shapes=ordered_shapes,
            seen=seen,
            field_values=field_values,
        )


@beartype
def _rust_type_var(*, index: int) -> str:
    """Return a unique uppercase identifier for a type parameter.

    Indices ``0``..``25`` map to ``A``..``Z``; higher indices append a
    numeric suffix (``A1``..``Z1``, ``A2``..``Z2``, ...) so that
    27-or-more parameter stubs do not overflow the alphabet into
    non-letter ASCII like ``[``.
    """
    letter = chr(ord("A") + index % 26)
    group = index // 26
    if group == 0:
        return letter
    return f"{letter}{group}"


@beartype
def _rust_call_stub(
    parts: Sequence[str],
    params: Sequence[str],
    _stub_return: StubReturn,
    _args: Sequence[Value],
    /,
) -> tuple[str, ...]:
    """Return Rust stub declarations for a call name."""
    # Use generic type parameters so any argument type is accepted.
    type_vars = [_rust_type_var(index=i) for i in range(len(params))]
    generic_decl = ", ".join(type_vars)
    generic_clause = ""
    if generic_decl != "":
        generic_clause = f"<{generic_decl}>"
    if len(parts) == 1 and parts[0].endswith("::new"):
        class_name = parts[0].removesuffix("::new")
        param_list = ", ".join(
            f"_{p}: {t}" for p, t in zip(params, type_vars, strict=True)
        )
        return (
            f"struct {class_name};",
            (
                f"impl {class_name} {{ fn new{generic_clause}({param_list})"
                " -> Self { Self } }"
            ),
        )
    if len(parts) == 1:
        param_list = ", ".join(
            f"_{p}: {t}" for p, t in zip(params, type_vars, strict=True)
        )
        return (f"fn {parts[0]}{generic_clause}({param_list}) {{}}",)
    root = parts[0]
    method = parts[-1]
    param_list = ", ".join(
        f"_{p}: {t}" for p, t in zip(params, type_vars, strict=True)
    )
    method_param_list = "&self"
    if param_list != "":
        method_param_list = f"&self, {param_list}"
    fields = parts[1:-1]
    if len(fields) == 0:
        type_name = f"{IdentifierCase.PASCAL.convert(name=root)}Type"
        return (
            f"struct {type_name};",
            (
                f"impl {type_name} {{"
                f" fn {method}{generic_clause}"
                f"({method_param_list}) {{}} }}"
            ),
            f"let {root} = {type_name};",
        )
    lines: list[str] = []
    inner_type = f"{IdentifierCase.PASCAL.convert(name=fields[-1])}Type"
    lines.append(f"struct {inner_type};")
    lines.append(
        f"impl {inner_type} {{"
        f" fn {method}{generic_clause}"
        f"({method_param_list}) {{}} }}"
    )
    prev_type = inner_type
    for i in range(len(fields) - 2, -1, -1):
        curr_type = f"{IdentifierCase.PASCAL.convert(name=fields[i])}Type"
        lines.append(f"struct {curr_type} {{ {fields[i + 1]}: {prev_type} }}")
        prev_type = curr_type
    root_type = f"{IdentifierCase.PASCAL.convert(name=root)}Type"
    lines.append(f"struct {root_type} {{ {fields[0]}: {prev_type} }}")
    construction = inner_type
    for i in range(len(fields) - 2, -1, -1):
        curr_type = f"{IdentifierCase.PASCAL.convert(name=fields[i])}Type"
        construction = f"{curr_type} {{ {fields[i + 1]}: {construction} }}"
    construction = f"{root_type} {{ {fields[0]}: {construction} }}"
    lines.append(f"let {root} = {construction};")
    return tuple(lines)


# Work around https://github.com/astral-sh/ty/issues/4573.
if TYPE_CHECKING:
    _BytesEnumMember = enum.member[Callable[[bytes], str]]
    _SequenceEnumMember = enum.member[Callable[[str], SequenceFormatConfig]]
    _StringEnumMember = enum.member[Callable[[str], str]]
else:
    _BytesEnumMember = enum.member
    _SequenceEnumMember = enum.member
    _StringEnumMember = enum.member


@beartype
def _empty_container_type_hints() -> MappingProxyType[EmptyContainerPath, str]:
    """Create the immutable default for empty-container type overrides."""
    return MappingProxyType[EmptyContainerPath, str](mapping={})


_CALL_LITERAL_SYNTAX = CallLiteralSyntax(
    prefix="//",
    regex_literals=False,
    raw_string_prefixes=(),
    verbatim_strings=False,
    interpolation_syntax=None,
    quotes='"',
    literal_span_end=CharacterAndHashRawLiterals(
        character_quote="'",
        raw_string_prefixes=("r", "br", "cr"),
        hash_marker="#",
    ),
    backtick_strings=False,
)


@beartype
@dataclasses.dataclass(frozen=True, kw_only=True)
class Rust(metaclass=LanguageCls):
    """Rust language specification.

    Args:
        date_format: How to format :class:`datetime.date` values.

            * ``date_formats.RUST`` —
              ``NaiveDate::from_ymd_opt(...)`` call,
              e.g. ``NaiveDate::from_ymd_opt(2024, 1, 15).unwrap()``.
              Requires the ``chrono`` crate.
            * ``date_formats.ISO`` — ISO 8601 quoted string,
              e.g. ``"2024-01-15"``.

        datetime_format: How to format :class:`datetime.datetime` values.

            * ``datetime_formats.RUST`` —
              ``NaiveDateTime::new(...)`` call, e.g.
              ``NaiveDateTime::new(NaiveDate::from_ymd_opt(2024, 1, 15)
              .unwrap(), NaiveTime::from_hms_opt(12, 30, 0).unwrap())``.
              Requires the ``chrono`` crate.
            * ``datetime_formats.ISO`` — ISO 8601 quoted string,
              e.g. ``"2024-01-15T12:30:00"``.

        sequence_format: Which Rust sequence type to use.

            * ``sequence_formats.VEC`` — ``vec![]`` macro,
              e.g. ``vec![1, 2, 3]``.  Because ``Vec`` is
              homogeneous, heterogeneous-scalar inputs raise.
            * ``sequence_formats.ARRAY`` — fixed-size array literal,
              e.g. ``[1, 2, 3]``.  Because Rust arrays are
              homogeneous, heterogeneous-scalar inputs raise.
            * ``sequence_formats.TUPLE`` — tuple literal,
              e.g. ``(1, 2, 3)``.
            * ``sequence_formats.TUPLE_NESTED_VEC`` — heterogeneous
              sequences become tuples while their homogeneous nested
              sequences remain ``Vec`` values.

        default_sequence_element_type: Type name used for empty
            ``Vec`` literals, e.g. ``Vec::<String>::new()``.
            Defaults to ``"String"``.

        json_type: When set to ``json_types.SERDE_JSON_VALUE``, render
            values through ``serde_json::json!`` instead of Rust's narrow
            collection types.

        record_map_value_typing: Value type for a ``RECORD`` strategy
            field whose dict has no record shape of its own and so
            renders as a plain ``HashMap``.

            * ``record_map_value_typings.NARROW`` — the concrete type
              every widened scalar in this input shares, e.g.
              ``HashMap<&'static str, &'static str>``, falling back to
              the generated value ``enum`` when they span more than one
              type.  This is the default.
            * ``record_map_value_typings.WIDE`` — always the generated
              value ``enum``, e.g. ``HashMap<&'static str, Value>``,
              with each leaf wrapped in its variant.  Two inputs
              sharing one record shape then declare the field
              identically, so one input's literals compile against the
              other's ``struct``.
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
    call_parameter_shadowing = CallParameterShadowing.ALLOWED
    reserved_call_target_keywords_case_sensitive = True
    module_name_must_start_uppercase = False
    new_variable_name_syntax = NewVariableNameSyntax.ASCII
    max_variable_identifier_length: ClassVar[int | None] = None
    call_stub_result: ClassVar[CallStubResult | None] = None
    call_literal_syntax: ClassVar[CallLiteralSyntax | None] = (
        _CALL_LITERAL_SYNTAX
    )
    call_target_name_syntax: ClassVar[NewVariableNameSyntax | None] = None
    supports_multiline_dict_layout = True
    pools_map_integer_width = True

    format_integer_widened = no_format_integer_widened
    format_call_variable_declaration: ClassVar[property] = (
        line_comment_call_variable_declaration(syntax=_CALL_LITERAL_SYNTAX)
    )
    format_call_variable_assignment: ClassVar[property] = (
        line_comment_call_variable_assignment(syntax=_CALL_LITERAL_SYNTAX)
    )
    format_constructor_target: ClassVar["staticmethod[[str], str]"] = (
        staticmethod(_constructor_target)
    )
    sequence_binding_declarations = default_sequence_binding_declarations
    format_call_binding_body_preamble = no_call_binding_body_preamble
    format_call_binding_file_pragmas = no_call_binding_file_pragmas

    extension = ".rs"
    pygments_name = "rust"
    stringifies_nested_collections = False
    supports_special_floats = True
    supports_variable_names = True
    uses_resolved_ref_declaration_data = True
    supports_no_variable_wrap_in_file = False
    wraps_data_dependent_preamble_in_body = False
    dict_supports_heterogeneous_values = False
    supports_local_binding_documents = False
    supports_stateful_free_call_consumers = True
    supports_stateful_receiver_result_checks = True
    supports_native_invocations = False
    supports_dotted_calls = True
    has_free_function_calls = True
    reserved_identifiers: ClassVar[frozenset[str]] = frozenset()
    declares_call_parameter_names = True
    reserved_variable_identifiers_case_sensitive: bool = True
    contextual_call_target_identifiers: ClassVar[frozenset[str]] = frozenset(
        {"self"}
    )
    reserved_variable_identifiers: frozenset[str] = frozenset(
        {
            "Self",
            # ``_`` is a pattern that discards its value rather than a
            # binding, so the generated file cannot read it back
            # (issue #4510).
            "_",
            "abstract",
            "as",
            "async",
            "await",
            "become",
            "box",
            "break",
            "const",
            "continue",
            "crate",
            "do",
            "dyn",
            "else",
            "enum",
            "extern",
            "false",
            "final",
            "fn",
            "for",
            "if",
            "impl",
            "in",
            "let",
            "loop",
            "macro",
            "main",
            "match",
            "mod",
            "move",
            "mut",
            "override",
            "priv",
            "pub",
            "ref",
            "return",
            "self",
            "static",
            "struct",
            "super",
            "trait",
            "true",
            "try",
            "type",
            "typeof",
            "union",
            "unsafe",
            "unsized",
            "use",
            "virtual",
            "where",
            "while",
            "yield",
        }
    )
    allows_empty_call_parens = True
    supports_dotted_call_stub = True
    dotted_call_stub_indexes_colliding_helpers = False
    dotted_call_stub_requires_unique_parts = True
    dotted_call_stub_normalizes_part_case = True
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
    supports_default_dict_key_type = True
    supports_default_dict_value_type = True
    supports_nullable_object_fallbacks = False
    supports_default_sequence_element_type = True
    supports_key_value_assignment_documents = False
    supports_default_set_element_type = True
    supports_default_ordered_map_value_type = False
    json_type_variant_name_suffix: ClassVar[str | None] = None
    supports_non_ascii_string_literals = True
    supports_multiline_string_literals = True
    supports_empty_sibling_sequence_type_hints = True
    supports_typed_dict_open = False
    language_id: ClassVar[str] = "rust"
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
    supports_record_shape_names = True
    record_shape_names_emit_declarations = True
    supports_non_string_dict_keys = True
    checks_raw_control_dict_keys_separately = False

    class DateFormats(DateFormatEnum):
        """Date format options for Rust."""

        RUST = DateFormatConfig(
            formatter=_format_date_rust,
            preamble_lines=("use chrono::NaiveDate;",),
            type_produced=dt.date,
        )
        ISO = DateFormatConfig(
            formatter=format_date_iso, type_produced=str, preamble_lines=()
        )

    class DatetimeFormats(DatetimeFormatEnum):
        """Datetime format options for Rust."""

        RUST = DatetimeFormatConfig(
            formatter=_format_datetime_rust,
            preamble_lines=(
                "use chrono::NaiveDate;",
                "use chrono::NaiveDateTime;",
                "use chrono::NaiveTime;",
            ),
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

    class SequenceFormats(
        FormatValueMixin[Callable[[str], SequenceFormatConfig]], enum.Enum
    ):
        """Sequence type options for Rust."""

        VEC = _SequenceEnumMember(
            value=sequence_format_factory(
                open_template="vec![",
                close="]",
                supports_heterogeneity=False,
                single_element_trailing_comma=False,
                single_element_template=None,
                supports_trailing_comma=True,
                empty_template="Vec::<{type}>::new()",
                preamble_lines=(),
                format_entry=passthrough_sequence_entry,
                typed_opener_fallback_template=None,
            )
        )
        ARRAY = _SequenceEnumMember(
            value=sequence_format_factory(
                open_template="[",
                close="]",
                supports_heterogeneity=False,
                single_element_trailing_comma=False,
                single_element_template=None,
                supports_trailing_comma=True,
                empty_template="[] as [{type}; 0]",
                preamble_lines=(),
                format_entry=passthrough_sequence_entry,
                typed_opener_fallback_template=None,
            )
        )
        TUPLE = _SequenceEnumMember(
            value=sequence_format_factory(
                open_template="(",
                close=")",
                supports_heterogeneity=True,
                # ``(x)`` is a parenthesized expression; a one-element
                # tuple needs the trailing comma (issue #3940).
                single_element_trailing_comma=True,
                single_element_template=None,
                supports_trailing_comma=True,
                empty_template=None,
                preamble_lines=(),
                format_entry=passthrough_sequence_entry,
                typed_opener_fallback_template=None,
            )
        )
        TUPLE_NESTED_VEC = _SequenceEnumMember(
            value=_rust_tuple_nested_vec_format
        )

        def __call__(self, *, default_type: str) -> SequenceFormatConfig:
            """Create a sequence format config for the given type."""
            config: SequenceFormatConfig = self.value(default_type)
            return config

        def format_type_annotation(
            self, element_type: str, length: int, /
        ) -> str:
            """Return the Rust type annotation for this format."""
            cls = type(self)
            if self is cls.TUPLE:
                msg = "Use per-element types for tuples"
                raise IncompatibleFormatsError(msg)
            if self in {cls.VEC, cls.TUPLE_NESTED_VEC}:
                return f"Vec<{element_type}>"
            return f"[{element_type}; {length}]"

        @property
        def supports_heterogeneity(self) -> bool:
            """Whether this sequence format supports mixed-type
            elements.
            """
            return self(default_type="String").supports_heterogeneity

    class SetFormats(
        FormatValueMixin[Callable[[str], SetFormatConfig]], enum.Enum
    ):
        """Set type options for Rust."""

        HASH_SET = enum.member(
            value=set_format_factory(
                open_template="HashSet::from([",
                close="])",
                empty_template="HashSet::<{type}>::new()",
                preamble_lines=("use std::collections::HashSet;",),
                set_opener_template="",
                supports_heterogeneity=True,
                supports_trailing_comma=True,
            )
        )
        BTREE_SET = enum.member(
            value=set_format_factory(
                open_template="BTreeSet::from([",
                close="])",
                empty_template="BTreeSet::<{type}>::new()",
                preamble_lines=("use std::collections::BTreeSet;",),
                set_opener_template="",
                supports_heterogeneity=True,
                supports_trailing_comma=True,
            )
        )

        def __call__(self, *, default_type: str) -> SetFormatConfig:
            """Create a set format config for the given type."""
            return self.value(default_type)

        def format_type_annotation(self, element_type: str, /) -> str:
            """Return the Rust type annotation for this set format."""
            cls = type(self)
            if self is cls.HASH_SET:
                return f"HashSet<{element_type}>"
            return f"BTreeSet<{element_type}>"

    class CommentFormats(enum.Enum):
        """Comment style options."""

        DOUBLE_SLASH = CommentConfig(
            prefix="//",
            suffix="",
        )
        BLOCK = CommentConfig(
            prefix="/*",
            suffix=NestingCommentSuffix(object=" */"),
        )

    class DeclarationStyles(enum.Enum):
        """Declaration style options."""

        LET = DeclarationStyleConfig(
            formatter=_format_let_declaration,
            supports_redefinition=False,
        )
        LET_MUT = DeclarationStyleConfig(
            formatter=variable_declaration_formatter(
                template="let mut {name} = {value};"
            ),
            supports_redefinition=True,
        )
        CONST = DeclarationStyleConfig(
            formatter=variable_declaration_formatter(
                template="const {name} = {value};"
            ),
            supports_redefinition=False,
        )
        STATIC = DeclarationStyleConfig(
            formatter=variable_declaration_formatter(
                template="static {name} = {value};"
            ),
            supports_redefinition=False,
        )
        LAZY_STATIC = DeclarationStyleConfig(
            formatter=_lazy_static_placeholder_formatter,
            supports_redefinition=False,
        )

        def build_json_formatter(
            self,
            *,
            json_type: str,
        ) -> Callable[[str, str, Value, frozenset[enum.Enum]], str]:
            """Return a formatter for ``serde_json::Value`` output."""
            cls = type(self)
            if self is cls.LAZY_STATIC:

                @beartype
                def _lazy_formatter(
                    name: str,
                    value: str,
                    data: Value,
                    _modifiers: frozenset[enum.Enum],
                    /,
                ) -> str:
                    """Format a lazy static JSON-backed declaration."""
                    expr = _rust_json_value_expression(data, value)
                    return (
                        f"static {name}: LazyLock<{json_type}> = "
                        f"LazyLock::new(|| {expr});"
                    )

                return _lazy_formatter

            keyword = {
                cls.LET: "let",
                cls.LET_MUT: "let mut",
            }[self]

            @beartype
            def _local_formatter(
                name: str,
                value: str,
                data: Value,
                modifiers: frozenset[enum.Enum],
                /,
            ) -> str:
                """Format a local JSON-backed declaration."""
                expr = _rust_json_value_expression(data, value)
                effective_keyword = keyword
                if _RustModifiers.MUT in modifiers:
                    effective_keyword = "let mut"
                return f"{effective_keyword} {name}: {json_type} = {expr};"

            return _local_formatter

        def build_formatter(
            self,
            *,
            date_type: str,
            datetime_type: str,
            sequence_format_type_annotation: Callable[[str, int], str],
            sequence_supports_heterogeneity: bool,
            set_format_type_annotation: Callable[[str], str],
            dict_format_type_annotation: Callable[[str, str], str],
            default_sequence_element_type: str,
            default_set_element_type: str,
            default_dict_key_type: str,
            default_dict_value_type: str,
        ) -> Callable[[str, str, Value, frozenset[enum.Enum]], str]:
            """Return a formatter for this declaration style.

            For ``LET`` and ``LET_MUT`` the formatter is used
            directly.  For ``CONST`` and ``STATIC`` a
            type-annotated formatter is built from the language
            configuration.  ``LAZY_STATIC`` additionally wraps the
            inferred type in ``LazyLock<…>`` and the value in a
            ``LazyLock::new(|| …)`` call, enabling module-level
            declarations of runtime-initialized collections like
            ``HashMap`` and ``Vec``.
            """
            cls = type(self)
            if self is cls.LAZY_STATIC:

                @beartype
                def _lazy_formatter(
                    name: str,
                    value: str,
                    data: Value,
                    modifiers: frozenset[enum.Enum],
                    /,
                ) -> str:
                    """Adapt :func:`_format_lazy_static_declaration` to the
                    positional formatter interface.
                    """
                    return _format_lazy_static_declaration(
                        name=name,
                        value=value,
                        data=data,
                        _modifiers=modifiers,
                        date_type=date_type,
                        datetime_type=datetime_type,
                        sequence_format_type_annotation=(
                            sequence_format_type_annotation
                        ),
                        sequence_supports_heterogeneity=(
                            sequence_supports_heterogeneity
                        ),
                        set_format_type_annotation=set_format_type_annotation,
                        dict_format_type_annotation=(
                            dict_format_type_annotation
                        ),
                        default_sequence_element_type=(
                            default_sequence_element_type
                        ),
                        default_set_element_type=default_set_element_type,
                        default_dict_key_type=default_dict_key_type,
                        default_dict_value_type=default_dict_value_type,
                    )

                return _lazy_formatter
            if self not in {cls.CONST, cls.STATIC}:
                config: DeclarationStyleConfig = self.value
                return config.formatter
            keyword = self.name.lower()

            @beartype
            def _formatter(
                name: str,
                value: str,
                data: Value,
                modifiers: frozenset[enum.Enum],
                /,
            ) -> str:
                """Adapt :func:`_format_typed_declaration` to the
                positional formatter interface.
                """
                return _format_typed_declaration(
                    name=name,
                    value=value,
                    data=data,
                    _modifiers=modifiers,
                    keyword=keyword,
                    date_type=date_type,
                    datetime_type=datetime_type,
                    sequence_format_type_annotation=(
                        sequence_format_type_annotation
                    ),
                    sequence_supports_heterogeneity=(
                        sequence_supports_heterogeneity
                    ),
                    default_sequence_element_type=(
                        default_sequence_element_type
                    ),
                    default_set_element_type=default_set_element_type,
                )

            return _formatter

    class DictEntryStyles(enum.Enum):
        """Dict entry style options."""

        DEFAULT = enum.auto()

    class DictFormats(FormatValueMixin[DictFormatBuilder], enum.Enum):
        """Dict/map format options."""

        HASH_MAP = enum.member(
            value=dict_format_factory(
                open_template="HashMap::from([",
                close="])",
                format_entry=tuple_dict_entry(
                    format_value=passthrough_sequence_entry
                ),
                empty_template="HashMap::<{key_type}, {type}>::from([])",
                preamble_lines=("use std::collections::HashMap;",),
                narrowed_open=None,
                supports_trailing_comma=True,
            )
        )
        BTREE_MAP = enum.member(
            value=dict_format_factory(
                open_template="BTreeMap::from([",
                close="])",
                format_entry=tuple_dict_entry(
                    format_value=passthrough_sequence_entry
                ),
                empty_template="BTreeMap::<{key_type}, {type}>::from([])",
                preamble_lines=("use std::collections::BTreeMap;",),
                narrowed_open=None,
                supports_trailing_comma=True,
            )
        )

        def __call__(
            self,
            *,
            default_type: str,
            default_key_type: str = "&str",
        ) -> DictFormatConfig:
            """Create a dict format config for the given type."""
            return self.value(
                default_type=default_type,
                default_key_type=default_key_type,
            )

        def format_type_annotation(
            self, key_type: str, value_type: str, /
        ) -> str:
            """Return the Rust type annotation for this dict format."""
            cls = type(self)
            if self is cls.HASH_MAP:
                return f"HashMap<{key_type}, {value_type}>"
            return f"BTreeMap<{key_type}, {value_type}>"

    class EmptyDictKey(enum.Enum):
        """Empty dict key options."""

        ALLOW = enum.auto()

    class FloatFormats(
        FloatSpecialsMixin,
        enum.Enum,
        positive_infinity="f64::INFINITY",
        negative_infinity="f64::NEG_INFINITY",
        nan="f64::NAN",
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

        DOUBLE = enum.member(value=_format_string_backslash_nul)
        RAW = _StringEnumMember(value=_format_string_raw)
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
        """JSON value type options for Rust."""

        SERDE_JSON_VALUE = "serde_json::Value"
        """Serde's dynamic JSON value type."""

    json_types = JsonTypes
    declaration_styles = DeclarationStyles
    dict_entry_styles = DictEntryStyles
    dict_formats = DictFormats
    empty_dict_keys = EmptyDictKey
    float_formats = FloatFormats
    integer_formats = IntegerFormats
    integer_width_strategies = BareIntegerWidthStrategies
    record_map_value_typings = RecordMapValueTypings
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
        """Rust call style options."""

        POSITIONAL = PositionalCallStyle(
            arg_separator=", ", parenthesize_each_arg=False
        )

    call_styles = CallStyles

    Modifiers = _RustModifiers

    modifiers = _RustModifiers

    class HeterogeneousStrategies(enum.Enum):
        """Strategy for representing dicts or lists whose scalar values
        span more than one Rust type.
        """

        ERROR = _HeterogeneousStrategyConfig(
            build_behavior=_build_error_behavior,
            build_preamble=_build_error_preamble,
        )
        """Raise
        :exc:`~literalizer.exceptions.HeterogeneousScalarCollectionError`
        (or :exc:`~literalizer.exceptions.HeterogeneousSiblingListsError`)
        when scalar values of mixed types appear in a container that
        cannot represent them.  This is the default, matching Rust's
        strict-typing convention.
        """

        TAGGED_ENUM = _HeterogeneousStrategyConfig(
            build_behavior=_build_tagged_enum_behavior,
            build_preamble=_build_tagged_enum_preamble,
        )
        """Generate a public tagged ``enum`` in the preamble.

        Include only the variants actually present in the data, and wrap each
        heterogeneous scalar value with ``{EnumName}::{Variant}(value)``.

        Integer variants use narrowest-width names (``I32``, ``I64``,
        ``I128``) matching Rust's default integer-type inference.  The
        enum name is configurable via
        :attr:`Rust.heterogeneous_value_enum_name`.
        """

        RECORD = _HeterogeneousStrategyConfig(
            build_behavior=_build_record_behavior,
            build_preamble=_build_record_preamble,
        )
        """Render record-shaped dicts (non-empty, string-keyed) as
        generated ``struct`` literals.

        Each distinct ordered-key tuple becomes a struct declared in
        the preamble with public fields
        (``pub struct Record0 { pub field: Type, ... }``) and
        each matching dict in the data renders as a struct literal
        (``Record0 { field: value, ... }``) rather than a
        ``HashMap::from([...])`` call.  Useful for inputs whose dict
        values span multiple Rust scalar types but always share the
        same field set.  The prefix is configurable via
        :attr:`Rust.record_struct_name_prefix`.

        A key that collides with a Rust keyword (e.g. ``type``,
        ``match``) renders as a raw identifier (``r#type``) in both
        the struct declaration and its literals.  A key with no
        compiling struct field name (``crate``, ``self``, ``super``,
        ``Self``, ``_``, or a key that is not identifier-shaped text)
        raises
        :class:`~literalizer.exceptions.UnrepresentableInputError`.
        """

        TUPLE = _HeterogeneousStrategyConfig(
            build_behavior=_build_tuple_behavior,
            build_preamble=_build_tuple_preamble,
        )
        """Render a fixed-length heterogeneous **scalar** array (a dict
        value, record field value, or the document root, all elements
        scalar and spanning at least two scalar buckets) as a native
        Rust tuple ``(e0, e1, ...)`` typed ``(T0, T1, ...)`` instead of
        rejecting it.

        Composes with ``RECORD``: a record field whose value is such an
        array becomes a tuple-typed struct field (e.g.
        ``struct Record0 { call: &'static str, args: (i32, &'static str,
        &'static str, i32) }``).  Heterogeneous arrays nested inside
        another list, or containing a non-scalar element, are out of
        scope and still raise.  Rust tuples have no length limit.
        """

    heterogeneous_strategies = HeterogeneousStrategies

    class BoolFormats(enum.Enum):
        """Empty: this language has no alternative boolean formats."""

    bool_formats = BoolFormats

    class VersionFormats(enum.Enum):
        """Version options for Rust."""

        EDITION_2021 = enum.auto()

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

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def leading_preamble(self) -> LeadingPreamble:
        """Raise the macro recursion limit before every other file
        item.
        """
        enabled = self._json_type_active

        @beartype
        def _recursion_limit(
            _data: Value, /, *, has_variable_declaration: bool
        ) -> tuple[str, ...]:
            """Return the crate attribute for JSON macro output."""
            del has_variable_declaration
            if enabled:
                return (
                    "// Permit serde_json::json! to expand wide values.",
                    '#![recursion_limit = "4096"]',
                )
            return ()

        return _recursion_limit

    def wrap_in_file(
        self,
        *,
        content: str,
        context: FileWrapperContext,
    ) -> str:
        """Wrap a Rust let binding in a main function."""
        variable_name = context.variable_name
        body_preamble = context.body_preamble
        content = prepend_body_preamble(
            content=content,
            body_preamble=body_preamble,
        )
        indented = _indent_code_preserving_raw_strings(
            text=content,
            prefix=self.indent,
        )
        use_line = ""
        if variable_name != "":
            borrow = (
                "&mut "
                if self.declaration_style is self.declaration_styles.LET_MUT
                or _RustModifiers.MUT in context.modifiers
                else "&"
            )
            use_line = f"\n{self.indent}let _ = {borrow}{variable_name};"
        return f"fn main() {{\n{indented}{use_line}\n}}"

    def wrap_combined_in_file(
        self,
        *,
        declaration: str,
        assignment: str,
        context: FileWrapperContext,
    ) -> str:
        """Read the original binding before exercising its
        reassignment.
        """
        return self.wrap_in_file(
            content=(
                f"{declaration}\nlet _ = &{context.variable_name};\n"
                + assignment
            ),
            context=context,
        )

    date_format: DateFormats = DateFormats.RUST
    datetime_format: DatetimeFormats = DatetimeFormats.RUST
    bytes_format: BytesFormats = BytesFormats.HEX
    sequence_format: SequenceFormats = SequenceFormats.VEC
    set_format: SetFormats = SetFormats.HASH_SET
    default_sequence_element_type: str = "String"
    default_set_element_type: str = "String"
    default_dict_key_type: str = "String"
    default_dict_value_type: str = "String"
    json_type: JsonTypes | None = None
    variable_type_hints: VariableTypeHints = VariableTypeHints.NEVER
    comment_format: CommentFormats = CommentFormats.DOUBLE_SLASH
    declaration_style: DeclarationStyles = DeclarationStyles.LET
    dict_entry_style: DictEntryStyles = DictEntryStyles.DEFAULT
    dict_format: DictFormats = DictFormats.HASH_MAP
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
    heterogeneous_value_enum_name: str = "Value"
    record_struct_name_prefix: str = "Record"
    record_shape_names: Mapping[frozenset[str], str] = dataclasses.field(
        default_factory=empty_record_shape_names,
        hash=False,
    )
    empty_container_type_hints: Mapping[EmptyContainerPath, str] = (
        dataclasses.field(
            default_factory=_empty_container_type_hints,
            hash=False,
        )
    )
    """Concrete Rust types for empty lists or maps at input paths.

    This opt-in escape hatch is useful with ``TAGGED_ENUM`` when schema
    knowledge is available but an empty container has no elements from which
    Rust can infer a type.  Paths use mapping keys and list indexes; for
    example, ``{(1,): "HashMap<String, String>"}`` targets the second item
    of ``[1, {}]``.  The supplied type is emitted as ``<TYPE>::new()``.
    """
    record_unify_optional_fields: bool = False
    record_map_value_typing: RecordMapValueTypings = (
        RecordMapValueTypings.NARROW
    )
    # Keep in sync with the ``--edition`` flag in
    # ``.github/workflows/lint.yml``.
    language_version: VersionFormats = VersionFormats.EDITION_2021
    indent: str = "    "

    _default_null_literal: ClassVar[str] = "None::<()>"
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
    def _json_type_active(self) -> bool:
        """Return whether Rust should render via ``serde_json::Value``."""
        return self.json_type is not None

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def null_literal(self) -> str:
        """Null literal for the active Rust representation."""
        if self._json_type_active:
            return "null"
        return self._default_null_literal

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def static_preamble(self) -> Sequence[str]:
        """Static preamble lines emitted once per file.

        ``LAZY_STATIC`` adds ``use std::sync::LazyLock;``; other
        declaration styles produce no static preamble.
        """
        cls = type(self.declaration_style)
        if self.declaration_style is cls.LAZY_STATIC:
            return ("use std::sync::LazyLock;",)
        return ()

    @beartype
    def call_static_preamble(
        self, *, binds_new_variable: bool
    ) -> tuple[str, ...]:
        """Retain static-binding helpers only for new call bindings."""
        if binds_new_variable:
            return tuple(self.static_preamble)
        return ()

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_call_arg(self) -> Callable[[Value, str], str]:
        """Callable that rewrites a formatted direct call argument."""
        if self._json_type_active:
            return _format_rust_json_call_arg
        return identity_call_arg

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

    assignment_declares_binding = requires_declared_binding
    reference_assignment_declares_binding = assignment_declares_binding
    call_assignment_declares_binding = False

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_variable_assignment(self) -> Callable[[str, str, Value], str]:
        """Format an assignment to an existing variable."""
        if self._json_type_active:
            return _format_rust_json_assignment
        return variable_formatter(template="{name} = {value};")

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def _heterogeneous_variant_date_type(self) -> str:
        """Rust type used for :class:`datetime.date` variant payloads."""
        if self.date_format.value.type_produced is str:
            return "&'static str"
        return "NaiveDate"

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def _heterogeneous_variant_datetime_type(self) -> str:
        """Rust type used for :class:`datetime.datetime` variant
        payloads.
        """
        produced = self.datetime_format.value.type_produced
        if produced is str:
            return "&'static str"
        if produced is int:
            return "i64"
        return "NaiveDateTime"

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def _strategy_params(self) -> _StrategyParams:
        """Bundle of arguments handed to the active strategy's
        builders.
        """
        return _StrategyParams(
            enum_name=self.heterogeneous_value_enum_name,
            date_type=self._heterogeneous_variant_date_type,
            datetime_type=self._heterogeneous_variant_datetime_type,
            record_prefix=self.record_struct_name_prefix,
            record_shape_names=self.record_shape_names,
            unify_optional_fields=self.record_unify_optional_fields,
            map_value_typing=self.record_map_value_typing,
            empty_container_type_hints=self.empty_container_type_hints,
            sequence_format_type_annotation=(
                self.sequence_format.format_type_annotation
            ),
            sequence_supports_heterogeneity=(
                self.sequence_format.supports_heterogeneity
            ),
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def heterogeneous_behavior(self) -> HeterogeneousBehavior:
        """Return the behavior for the chosen heterogeneous strategy."""
        if self._json_type_active:
            return dataclasses.replace(
                NO_HETEROGENEOUS_BEHAVIOR,
                skip_scalar_checks=True,
                wrap_non_scalar=passthrough_sequence_entry,
            )
        base = self.heterogeneous_strategy.value.build_behavior(
            self._strategy_params,
        )
        if self.sequence_format is type(self.sequence_format).TUPLE_NESTED_VEC:
            base = dataclasses.replace(
                base,
                render_tuple_literal=_render_rust_tuple,
                compute_tuple_list_ids=_rust_tuple_list_ids,
            )
        if (
            self.sequence_format is type(self.sequence_format).TUPLE_NESTED_VEC
            or self.heterogeneous_strategy
            is type(self.heterogeneous_strategy).TUPLE
        ):
            effective_empty_container_literal_overrides = (
                _rust_tuple_nested_vec_empty_override_hook(
                    self._strategy_params
                )
            )
        else:
            effective_empty_container_literal_overrides = (
                _rust_empty_container_literal_override_hook(
                    self._strategy_params
                )
            )
        return dataclasses.replace(
            base,
            empty_container_literal_overrides=(
                effective_empty_container_literal_overrides
            ),
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def data_dependent_preamble(self) -> Callable[[Value], tuple[str, ...]]:
        """Return data-dependent preamble lines.

        For ``HeterogeneousStrategies.TAGGED_ENUM`` emits a minimal
        ``enum`` declaration listing only the variants actually used in
        heterogeneous positions in the data.  For
        ``HeterogeneousStrategies.RECORD`` emits one ``struct``
        declaration per record shape present in the data.  Other
        strategies produce no preamble.
        """
        if self._json_type_active:
            return no_data_preamble
        return self.heterogeneous_strategy.value.build_preamble(
            self._strategy_params,
        )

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
        return _rust_call_stub

    format_call_preamble_stub = default_format_call_stub

    format_call_target = default_format_call_target

    @beartype
    def group_call_expression(self, expression: str, /) -> str:
        """Retain inner comments in a native block expression."""
        body = _indent_code_preserving_raw_strings(
            text=expression.strip(), prefix=self.indent
        )
        return f"{{\n{body}\n}}"

    format_call_ref_identifier = default_format_call_ref_identifier

    @staticmethod
    @beartype
    def format_unknown_reused_ref_identifier(identifier: str, /) -> str:
        """Clone bindings whose value type is unknown."""
        return f"{identifier}.clone()"

    def _reference_value_is_copy(self, value: Value | None, /) -> bool:
        """Classify the emitted binding, including its container
        format.
        """
        if self._json_type_active:
            return False
        if not isinstance(value, (list, dict, set)):
            return True
        if not isinstance(value, list):
            return False
        return self._reference_list_is_copy(value)

    def _reference_list_is_copy(self, value: list[Value], /) -> bool:
        """Arrays and tuples copy only when every rendered field
        copies.
        """
        sequence_cls = type(self.sequence_format)
        if len(value) == 0 and self.sequence_format is sequence_cls.ARRAY:
            return self.default_sequence_element_type in {
                "bool",
                "char",
                "i8",
                "i16",
                "i32",
                "i64",
                "i128",
                "isize",
                "u8",
                "u16",
                "u32",
                "u64",
                "u128",
                "usize",
                "f32",
                "f64",
                "&str",
                "&'static str",
                "()",
                "NaiveDate",
                "NaiveDateTime",
                "NaiveTime",
            }
        is_copy_container = self.sequence_format in {
            sequence_cls.ARRAY,
            sequence_cls.TUPLE,
        }
        if self.sequence_format is sequence_cls.TUPLE_NESTED_VEC:
            is_copy_container = id(value) in _rust_tuple_list_ids(value)
        if (
            self.heterogeneous_strategy
            is type(self.heterogeneous_strategy).TUPLE
        ):
            is_copy_container |= id(value) in collect_tuple_list_ids(
                data=value
            )
        if (
            self.heterogeneous_strategy
            is type(self.heterogeneous_strategy).TAGGED_ENUM
            and len(_tagged_enum_wrap_ids(value)) > 0
        ):
            return False
        return is_copy_container and all(
            self._reference_value_is_copy(item) for item in value
        )

    def prepare_bound_reference_declaration(
        self, declaration: str, variable_name: str, line_prefix: str, /
    ) -> str:
        """Exercise mutability before a later expression can move the
        value.
        """
        if self.declaration_style is self.declaration_styles.LET_MUT:
            return f"{declaration}\n{line_prefix}let _ = &mut {variable_name};"
        return declaration

    def format_bound_ref_identifier(
        self, identifier: str, value: Value | None, /
    ) -> str | None:
        """Read the value inside a generated LazyLock binding."""
        if self.declaration_style is not self.declaration_styles.LAZY_STATIC:
            return None
        if self._reference_value_is_copy(value):
            return f"*{identifier}"
        return f"(*{identifier}).clone()"

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_reused_literal_ref_identifier(
        self,
    ) -> Callable[[str, Value | None], str]:
        """Clone owned bindings while preserving direct Copy
        references.
        """

        @beartype
        def _format(name: str, value: Value | None, /) -> str:
            """Keep a reused binding available after this expression."""
            if self._reference_value_is_copy(value):
                return name
            return f"{name}.clone()"

        return _format

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_call_arg_ref_identifier(
        self,
    ) -> Callable[[str, Value | None], str]:
        """Preserve bindings passed to calls unless explicitly
        consumed.
        """
        return self.format_reused_literal_ref_identifier

    format_call_arg_ref_identifier_consumable = (
        default_format_call_ref_identifier
    )

    consumable_ref_value_inhibits_consuming_form = (
        default_consumable_ref_value_inhibits_consuming_form
    )

    scalar_body_preamble: ClassVar[dict[type[object], tuple[str, ...]]] = {}

    def __post_init__(self) -> None:
        """Validate that incompatible formats are not combined."""
        _decl_cls = type(self.declaration_style)
        _seq_cls = type(self.sequence_format)
        if self._json_type_active and self.declaration_style in {
            _decl_cls.CONST,
            _decl_cls.STATIC,
        }:
            msg = (
                "Rust json_type uses serde_json::json!(…), which is not "
                "a constant-expression initializer. Use LET, LET_MUT, or "
                "LAZY_STATIC instead."
            )
            raise IncompatibleFormatsError(msg)
        if self.declaration_style in {
            _decl_cls.CONST,
            _decl_cls.STATIC,
        } and self.sequence_format in {
            _seq_cls.VEC,
            _seq_cls.TUPLE_NESTED_VEC,
        }:
            msg = (
                f"Rust {self.declaration_style.name} requires a "
                f"constant-expression initializer, but the "
                f"{self.sequence_format.name} sequence format produces "
                f"vec![…] which "
                f"is not a constant expression. "
                f"Use ARRAY or TUPLE instead."
            )
            raise IncompatibleFormatsError(msg)
        self._validate_record_naming()

    def _validate_json_value(self, data: Value, /) -> None:
        """Reject keys and integers outside ``serde_json::Value``."""
        match data:
            case dict():
                for key, value in data.items():
                    if not isinstance(key, str):
                        msg = (
                            "Rust json_type can only represent dict keys "
                            f"as JSON object strings, not {type(key).__name__}"
                        )
                        raise UnrepresentableInputError(msg)
                    self._validate_json_value(value)
            case list():
                for item in data:
                    self._validate_json_value(item)
            case set():
                for item in data:
                    self._validate_json_value(item)
            case int() if not _I64_MIN <= data <= _U64_MAX:
                msg = (
                    "Rust json_type cannot represent integer "
                    f"{data}: serde_json::Value requires "
                    f"{_I64_MIN} <= value <= {_U64_MAX}"
                )
                raise UnrepresentableIntegerError(msg)
            case _:
                return

    def _validate_record_naming(self) -> None:
        """Validate ``record_struct_name_prefix`` and
        ``record_shape_names`` for PascalCase identifier shape,
        reserved-keyword collisions, collisions with
        ``heterogeneous_value_enum_name``, and duplicate target names.
        """
        prefix = self.record_struct_name_prefix
        auto_name_pattern = re.compile(
            pattern=rf"^{re.escape(pattern=prefix)}\d+$",
        )
        seen_names: set[str] = set()
        for keys, name in self.record_shape_names.items():
            if _PASCAL_CASE_IDENTIFIER.match(string=name) is None:
                msg = (
                    f"record_shape_names entry for keys {sorted(keys)!r} "
                    f"maps to {name!r}, which is not a PascalCase Rust "
                    f"identifier."
                )
                raise InvalidRecordNameError(msg)
            if name in _RUST_PASCAL_KEYWORDS:
                msg = (
                    f"record_shape_names entry for keys {sorted(keys)!r} "
                    f"maps to {name!r}, which is a Rust reserved keyword."
                )
                raise InvalidRecordNameError(msg)
            if name in _RUST_EMITTED_TYPE_NAMES:
                msg = (
                    f"record_shape_names entry for keys {sorted(keys)!r} "
                    f"maps to {name!r}, which names a type the generated "
                    f"code itself uses."
                )
                raise InvalidRecordNameError(msg)
            if name == self.heterogeneous_value_enum_name:
                msg = (
                    f"record_shape_names entry for keys {sorted(keys)!r} "
                    f"maps to {name!r}, which collides with "
                    f"heterogeneous_value_enum_name."
                )
                raise InvalidRecordNameError(msg)
            if auto_name_pattern.match(string=name) is not None:
                msg = (
                    f"record_shape_names entry for keys {sorted(keys)!r} "
                    f"maps to {name!r}, which collides with the "
                    f"auto-generated {prefix!r}-prefixed struct names."
                )
                raise InvalidRecordNameError(msg)
            if name in seen_names:
                msg = (
                    f"record_shape_names maps multiple key-sets to "
                    f"{name!r}; struct names must be unique."
                )
                raise InvalidRecordNameError(msg)
            seen_names.add(name)

    wrap_calls_with_declarations = default_wrap_calls_with_declarations

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def validate_call_arg(self) -> Callable[[Value], None]:
        """Return call-argument validation for this language.

        An argument is written by the same value formatting a declared
        value is, so it faces the same rules: a float collection key
        the map type cannot hash, a sequence the array format cannot
        give one type, and an offset the native datetime drops
        (issue #4492).
        """
        return self.validate_spec_for_data

    format_call_statement = default_format_call_statement

    def validate_spec_for_data(self, data: Value, /) -> None:
        """Validate Rust-specific data/format combinations."""
        _reject_float_collection_keys(data=data)
        if not self._json_type_active:
            _reject_heterogeneous_ordered_map_values(data)
        if (
            not self._json_type_active
            and self.heterogeneous_strategy
            is type(self.heterogeneous_strategy).ERROR
        ):
            _reject_incompatible_nested_sibling_lists(data)
        # The element types of a tuple stand apart, so siblings inside
        # a list written as one need no common type (issue #4663).
        renders_list_as_tuple = (
            self.sequence_format is type(self.sequence_format).TUPLE
        )
        if self.sequence_format in {
            type(self.sequence_format).ARRAY,
            type(self.sequence_format).TUPLE,
        }:
            reject_ragged_nested_sequences(
                data=data,
                language_name="Rust",
                record_fields_are_independent=(
                    self.heterogeneous_strategy
                    is type(self.heterogeneous_strategy).RECORD
                ),
                list_elements_are_independent=renders_list_as_tuple,
            )
        if self._json_type_active:
            self._validate_json_value(data)
        if (
            self.heterogeneous_strategy
            is type(self.heterogeneous_strategy).RECORD
        ):
            widened_ids = _rust_derecordized_map_ids(
                data=data,
                unify_optional_fields=self.record_unify_optional_fields,
            )
            _raise_for_derecordized_map_container_values(
                data=data, widened_ids=widened_ids
            )
        if (
            not self._json_type_active
            and self.datetime_format.value.type_produced is dt.datetime
        ):
            reject_aware_datetimes(
                data=data, language_name="Rust", allow_utc_offset=False
            )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def sequence_format_config(self) -> SequenceFormatConfig:
        """Configuration for the chosen sequence format."""
        if self.json_type is not None:
            effective_declared_type = self.json_type.value
            return SequenceFormatConfig(
                length_is_part_of_type=False,
                sequence_open=fixed_open(open_str=f"{_SERDE_JSON_MACRO}(["),
                close="])",
                supports_heterogeneity=True,
                single_element_trailing_comma=False,
                single_element_template=None,
                supports_trailing_comma=True,
                empty_sequence=f"{_SERDE_JSON_MACRO}([])",
                preamble_lines=(),
                format_entry=passthrough_sequence_entry,
                typed_opener_fallback=None,
                uses_typed_literal_for_scalars=False,
                requires_uniform_record_shapes=False,
                declared_type=(effective_declared_type),
                narrowed_empty_form=None,
            )
        config = self.sequence_format(
            default_type=self.default_sequence_element_type,
        )
        config = dataclasses.replace(
            config,
            length_is_part_of_type=self.sequence_format
            in {self.sequence_formats.ARRAY, self.sequence_formats.TUPLE},
        )
        if self.sequence_format is type(self.sequence_format).VEC:
            return dataclasses.replace(
                config, narrowed_empty_form=_rust_narrowed_empty_vec
            )
        return config

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def set_format_config(self) -> SetFormatConfig:
        """Configuration for the chosen set format."""
        if self._json_type_active:
            return SetFormatConfig(
                set_open=fixed_open(open_str=f"{_SERDE_JSON_MACRO}(["),
                close="])",
                empty_set=f"{_SERDE_JSON_MACRO}([])",
                preamble_lines=(),
                set_opener_template="",
                supports_heterogeneity=True,
                supports_trailing_comma=True,
            )
        return self.set_format(default_type=self.default_set_element_type)

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def sequence_open(self) -> Callable[[list[Value]], str]:
        """Callable that returns the opening delimiter for a sequence."""
        return self.sequence_format_config.sequence_open

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def dict_format_config(self) -> DictFormatConfig:
        """Configuration for dict formatting."""
        if self._json_type_active:
            return DictFormatConfig(
                dict_open=fixed_open(open_str=f"{_SERDE_JSON_MACRO}({{"),
                close="})",
                format_entry=dict_entry_with_separator(
                    separator=": ",
                    format_value=passthrough_sequence_entry,
                ),
                empty_dict=f"{_SERDE_JSON_MACRO}({{}})",
                preamble_lines=(),
                narrowed_open=None,
                supports_trailing_comma=True,
                narrowed_empty_form=None,
            )
        return dataclasses.replace(
            self.dict_format(
                default_type=self.default_dict_value_type,
                default_key_type=self.default_dict_key_type,
            ),
            narrowed_empty_form=self._narrowed_empty_dict_form,
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def _narrowed_empty_dict_form(
        self,
    ) -> Callable[[Sequence[dict[Scalar, Value]]], str]:
        """Render an empty map that borrows a non-empty sibling's type.

        ``[{}, {"x": 1}]`` renders the empty map as
        ``<HashMap<&str, i32>>::from([])`` so it shares the concrete
        key/value types Rust infers for the non-empty sibling
        ``HashMap::from([("x", 1)])``; without the annotation the empty
        map defaults to ``HashMap<String, String>`` and the list fails
        to type-check (issue #3013).
        """

        @beartype
        def recurse(element: Value, /) -> str:
            """Resolve a sibling element to its Rust type annotation."""
            return _rust_type_annotation(
                data=element,
                date_type=self._declaration_date_type,
                datetime_type=self._declaration_datetime_type,
                sequence_format_type_annotation=(
                    self.sequence_format.format_type_annotation
                ),
                sequence_supports_heterogeneity=(
                    self.sequence_format.supports_heterogeneity
                ),
                set_format_type_annotation=(
                    self.set_format.format_type_annotation
                ),
                dict_format_type_annotation=(
                    self.dict_format.format_type_annotation
                ),
                default_sequence_element_type=(
                    self.default_sequence_element_type
                ),
                default_set_element_type=self.default_set_element_type,
                default_dict_key_type=self.default_dict_key_type,
                default_dict_value_type=self.default_dict_value_type,
            )

        @beartype
        def _form(siblings: Sequence[dict[Scalar, Value]], /) -> str:
            """Type the empty map from its first non-empty sibling."""
            sibling = siblings[0]
            # As in ``_rust_type_annotation``, a heterogeneous format
            # annotates each element in place and its
            # ``format_type_annotation`` raises, so it must not be
            # probed.
            encodes_length = (
                self.sequence_format.supports_heterogeneity
                or _rust_sequence_encodes_length(
                    sequence_format_type_annotation=(
                        self.sequence_format.format_type_annotation
                    ),
                )
            )
            key_type = _rust_homogeneous_element_type(
                elements=list(sibling),
                infer=recurse,
                default_type=self.default_dict_key_type,
                sequence_encodes_length=encodes_length,
            )
            value_type = _rust_homogeneous_element_type(
                elements=list(sibling.values()),
                infer=recurse,
                default_type=self.default_dict_value_type,
                sequence_encodes_length=encodes_length,
            )
            annotation = self.dict_format.format_type_annotation(
                key_type,
                value_type,
            )
            return f"<{annotation}>::from([])"

        return _form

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
        """Callable that formats a datetime as a string literal."""
        if self.datetime_format.value.type_produced is int:

            @beartype
            def _format_epoch(value: dt.datetime, /) -> str:
                """Give wide epoch literals their required Rust suffix."""
                return _apply_rust_integer_suffix(
                    value=datetime_epoch_seconds(value=value), base=str
                )

            return _format_epoch
        if self._json_type_active:
            return format_datetime_iso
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

        Rust's widest built-in integer types are ``i128``/``u128``;
        values outside the signed ``i128`` range have no native literal
        form, so raise :class:`UnrepresentableIntegerError` rather than
        emit a literal ``rustc`` will reject.
        """
        return make_overflow_fallback_formatter(
            base=_make_rust_integer_suffix_formatter(
                base=self.integer_format.get_formatter(
                    numeric_separator=self.numeric_separator,
                ),
            ),
            min_value=_I128_MIN,
            max_value=_I128_MAX,
            fallback=raise_for_unrepresentable_int(language_name="Rust"),
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_integer_beyond_i64(self) -> Callable[[int], str]:
        """Always-``i128``-suffixed formatter for collections that
        exceed signed 64-bit range.
        """
        return make_overflow_fallback_formatter(
            base=_make_rust_i128_formatter(
                base=self.integer_format.get_formatter(
                    numeric_separator=self.numeric_separator,
                ),
            ),
            min_value=_I128_MIN,
            max_value=_I128_MAX,
            fallback=raise_for_unrepresentable_int(language_name="Rust"),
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
            return OrderedMapFormatConfig(
                ordered_map_open=fixed_open(
                    open_str=f"{_SERDE_JSON_MACRO}({{"
                ),
                close="})",
                preamble_lines=(),
            )
        return OrderedMapFormatConfig(
            ordered_map_open=fixed_open(open_str="HashMap::from(["),
            close="])",
            preamble_lines=("use std::collections::HashMap;",),
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_ordered_map_entry(self) -> Callable[[str, Value, str], str]:
        """Callable that formats one ordered-map entry."""
        if self._json_type_active:
            return dict_entry_with_separator(
                separator=": ",
                format_value=passthrough_sequence_entry,
            )
        return tuple_dict_entry(format_value=passthrough_sequence_entry)

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def _declaration_date_type(self) -> str:
        """Rust type used to annotate :class:`datetime.date` values."""
        if self.date_format.value.type_produced is str:
            return "&str"
        return "NaiveDate"

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def _declaration_datetime_type(self) -> str:
        """Rust type used to annotate :class:`datetime.datetime`
        values.
        """
        produced = self.datetime_format.value.type_produced
        if produced is int:
            return "i64"
        if produced is str:
            return "&str"
        return "NaiveDateTime"

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_variable_declaration(
        self,
    ) -> Callable[[str, str, Value, frozenset[enum.Enum]], str]:
        """Callable that formats a new variable declaration."""
        json_type = self.json_type
        if json_type is not None:
            return self.declaration_style.build_json_formatter(
                json_type=json_type.value,
            )
        return self.declaration_style.build_formatter(
            date_type=self._declaration_date_type,
            datetime_type=self._declaration_datetime_type,
            sequence_format_type_annotation=(
                self.sequence_format.format_type_annotation
            ),
            sequence_supports_heterogeneity=(
                self.sequence_format.supports_heterogeneity
            ),
            set_format_type_annotation=(
                self.set_format.format_type_annotation
            ),
            dict_format_type_annotation=(
                self.dict_format.format_type_annotation
            ),
            default_sequence_element_type=self.default_sequence_element_type,
            default_set_element_type=self.default_set_element_type,
            default_dict_key_type=self.default_dict_key_type,
            default_dict_value_type=self.default_dict_value_type,
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def scalar_preamble(self) -> dict[type[object], tuple[str, ...]]:
        """Per-instance scalar preamble computed from date/datetime format."""
        if self._json_type_active:
            return {}
        return date_scalar_preamble(
            date_format=self.date_format,
            datetime_format=self.datetime_format,
            extra=None,
        )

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


register_json_native_document_fast(language_cls=Rust)
