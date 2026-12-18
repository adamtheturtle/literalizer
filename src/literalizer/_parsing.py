"""Parse JSON, JSONC, JSON5, YAML, and TOML input into ``Value`` data."""

import dataclasses
import datetime as dt
import decimal
import enum
import json
import math
import re
import sys
import threading
from collections.abc import Iterable, Mapping
from typing import Protocol, TypeIs, assert_never, runtime_checkable

import json5_document
import jsonc_document
import tomlkit
from beartype import beartype
from beartype.door import die_if_unbearable
from beartype.roar import BeartypeDoorHintViolation
from ruamel.yaml import YAML
from ruamel.yaml.comments import (
    CommentedOrderedMap,
    CommentedSet,
    TaggedScalar,
)
from ruamel.yaml.constructor import RoundTripConstructor, SafeConstructor
from ruamel.yaml.error import YAMLError
from ruamel.yaml.events import (
    AliasEvent,
    CollectionEndEvent,
    CollectionStartEvent,
    ScalarEvent,
)
from tomlkit.exceptions import TOMLKitError
from tomlkit.items import Float as TomlFloat
from tomlkit.items import Integer as TomlInteger
from tomlkit.toml_document import TOMLDocument

from literalizer._json_comments import JsonComments, extract_json_comments
from literalizer._types import OrderedMap, Scalar, Value
from literalizer.exceptions import (
    ExcessiveIntegerDigitsError,
    JSON5ParseError,
    JSONCParseError,
    JSONParseError,
    ParseError,
    TOMLParseError,
    YAMLParseError,
)

type YamlCoercible = (
    Scalar
    | list[YamlCoercible]
    | tuple[Scalar | TaggedScalar, YamlCoercible]
    | dict[Scalar | TaggedScalar, YamlCoercible]
    | CommentedOrderedMap
    | CommentedSet
    | TaggedScalar
)

_HIGH_SURROGATE_START = 0xD800
_LOW_SURROGATE_END = 0xDFFF


@runtime_checkable
class _ParserMark(Protocol):
    """Line and column metadata exposed by parser exceptions."""

    line: int
    column: int


@beartype
def _parser_mark(*, exc: Exception) -> _ParserMark | None:
    """Return parser position metadata when an exception provides it."""
    mark = vars(exc).get("problem_mark")
    if isinstance(mark, _ParserMark):
        return mark
    return None


@runtime_checkable
class _YamlScalarToken(Protocol):
    """Plain scalar token data exposed by the ruamel scanner."""

    value: str
    style: str | None


@runtime_checkable
class _YamlScalarNode(Protocol):
    """Scalar node value exposed to a ruamel constructor."""

    value: str


@runtime_checkable
class _YamlConstructor(Protocol):
    """The integer dispatch table exposed by a YAML constructor class."""

    yaml_constructors: Mapping[str | None, object]


@runtime_checkable
class _YamlIntegerConstructor(Protocol):
    """The two-argument integer handler stored in a constructor table."""

    def __call__(
        self, constructor: object, node: _YamlScalarNode, /
    ) -> object:
        """Construct one integer scalar through the original ruamel
        handler.
        """
        raise NotImplementedError


@runtime_checkable
class _Yaml(Protocol):
    """The ruamel parsing operations used by Literalizer."""

    Constructor: type[SafeConstructor]

    def scan(self, *, stream: object) -> Iterable[object]:
        """Yield tokens from *stream*."""
        raise NotImplementedError

    def parse(self, *, stream: object) -> Iterable[object]:
        """Yield parser events from *stream*."""
        raise NotImplementedError

    def load(self, *, stream: object) -> object:
        """Load one document from *stream*."""
        raise NotImplementedError


@beartype
def require_yaml(*, yaml: object) -> _Yaml:
    """Validate the ruamel surface whose annotations currently return
    Any.
    """
    if isinstance(yaml, _Yaml):
        return yaml
    raise NotImplementedError


@runtime_checkable
class _AnchoredYamlEvent(Protocol):
    """Anchor metadata consumed from ruamel parser events."""

    anchor: str | None


@runtime_checkable
class _PositionedTomlError(Protocol):
    """A tomlkit exception carrying its parser cursor."""

    line: int
    col: int


class _DuplicateJSONKeyError(ValueError):
    """A JSON object contains the same member name more than once."""


@beartype
def _json_object_without_duplicate_keys(
    pairs: list[tuple[str, object]],
    /,
) -> dict[str, object]:
    """Build a JSON object while rejecting repeated member names."""
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            msg = f"duplicate key {key!r}"
            raise _DuplicateJSONKeyError(msg)
        result[key] = value
    return result


@beartype
class InputFormat(enum.Enum):
    """Supported input serialization formats.

    YAML, TOML, JSONC and JSON5 comments are preserved for rendering
    in the target language. JSON input does not accept comments.
    """

    JSON = enum.auto()
    JSONC = enum.auto()
    JSON5 = enum.auto()
    YAML = enum.auto()
    TOML = enum.auto()

    @property
    def supports_null(self) -> bool:
        """Whether the format can represent a null value."""
        match self:
            case (
                InputFormat.JSON
                | InputFormat.JSONC
                | InputFormat.JSON5
                | InputFormat.YAML
            ):
                return True
            case InputFormat.TOML:
                return False
            case _ as unreachable:
                assert_never(unreachable)


@beartype
@dataclasses.dataclass(frozen=True)
class ParsedPlain:
    """Result of parsing JSON, JSONC or JSON5 input as plain data."""

    data: Value
    comments: JsonComments | None


@beartype
@dataclasses.dataclass(frozen=True)
class ParsedYaml:
    """Result of parsing a YAML input string."""

    data: Value
    raw_data: object
    needs_comment_resolve: bool
    """Whether the YAML comment-resolution phase must run.

    False for the YAML fast path (no comment or tag markers in the
    source).  When False, ``raw_data`` carries no round-trip metadata
    and must not be passed to ``resolve_yaml_comments``.
    """


@beartype
@dataclasses.dataclass(frozen=True)
class ParsedToml:
    """Result of parsing a TOML input string."""

    data: Value
    toml_doc: TOMLDocument


ParsedInput = ParsedPlain | ParsedYaml | ParsedToml


@beartype
def _find_surrogate(*, data: Value) -> str | None:
    """Return the first UTF-16 surrogate code point in *data*, if any.

    Python strings can contain surrogate code points even though they
    are not Unicode scalar values and cannot be encoded as strict
    UTF-8.  Some of the input parsers accept them in values or mapping
    keys, so inspect the complete parsed tree before any target-language
    formatter sees it.
    """
    match data:
        case str():
            return next(
                (
                    character
                    for character in data
                    if (
                        _HIGH_SURROGATE_START
                        <= ord(character)
                        <= _LOW_SURROGATE_END
                    )
                ),
                None,
            )
        case dict():
            for key, value in data.items():
                for child in (key, value):
                    if (surrogate := _find_surrogate(data=child)) is not None:
                        return surrogate
            return None
        case list() | set():
            for item in data:
                if (surrogate := _find_surrogate(data=item)) is not None:
                    return surrogate
            return None
        case _:
            return None


@beartype
def _format_parse_error(
    *, input_format: InputFormat, detail: str
) -> ParseError:
    """Build a format-specific parse error with exhaustive dispatch."""
    match input_format:
        case InputFormat.JSON:
            return JSONParseError(f"Invalid JSON: {detail}")
        case InputFormat.JSONC:
            return JSONCParseError(f"Invalid JSONC: {detail}")
        case InputFormat.JSON5:
            return JSON5ParseError(f"Invalid JSON5: {detail}")
        case InputFormat.YAML:
            return YAMLParseError(f"Invalid YAML: {detail}")
        case InputFormat.TOML:
            return TOMLParseError(f"Invalid TOML: {detail}")
        case _ as unreachable:
            assert_never(unreachable)


@beartype
def _surrogate_parse_error(
    *,
    input_format: InputFormat,
    surrogate: str,
) -> ParseError:
    """Build the format-specific error for an invalid surrogate."""
    return _format_parse_error(
        input_format=input_format,
        detail=(
            f"input contains unpaired UTF-16 surrogate U+{ord(surrogate):04X}"
        ),
    )


@beartype
def recursion_parse_error(*, input_format: InputFormat) -> ParseError:
    """Build the format-specific error for excessively nested input."""
    return _format_parse_error(
        input_format=input_format,
        detail="input exceeds the supported nesting depth",
    )


@beartype
def unwrap_yaml_scalar(*, value: Scalar | TaggedScalar) -> Scalar:
    """Convert a *ruamel.yaml* scalar wrapper to its plain Python type.

    The round-trip loader returns subclasses (``ScalarInt``, ``HexInt``,
    ``ScalarFloat``, ``LiteralScalarString``, ``TimeStamp``, ...) that
    preserve source-style metadata.  The literalizer's type-inference
    paths compare ``type(value)`` against the plain Python classes,
    so these wrappers are demoted to
    ``int``/``float``/``str``/``datetime`` before they reach those code
    paths.  Built-in constructors short-circuit when given an
    already-plain instance, so this is essentially free for unwrapped
    values.  YAML dates parse as plain :class:`date` already, so they
    pass through unchanged.
    """
    # ``bool`` and ``datetime.datetime`` come before their bases (``int``
    # and ``date``) because match arms test class membership in order.
    # ``ruamel`` always returns its own ``TimeStamp`` subclass for
    # datetimes, so we always reconstruct.
    if isinstance(value, TaggedScalar):
        # ``TaggedScalar.__str__`` returns ``value`` but avoids its unknown
        # upstream type until https://sourceforge.net/p/ruamel-yaml/tickets/571/
        # is released.
        value = str(object=value)
    match value:
        case bool():
            return value
        case int():
            return value.real
        case float():
            return value.real
        case str():
            return str(object=value)
        case dt.datetime():
            return dt.datetime(
                year=value.year,
                month=value.month,
                day=value.day,
                hour=value.hour,
                minute=value.minute,
                second=value.second,
                microsecond=value.microsecond,
                tzinfo=value.tzinfo,
            )
        case dt.date() | dt.time() | bytes() | None:
            return value
        case _ as unreachable:
            assert_never(unreachable)


@beartype
def _is_object_dict(value: object, /) -> TypeIs[dict[object, object]]:
    """Return whether a value is a dictionary with object-typed
    contents.
    """
    return isinstance(value, dict)


@beartype
def _is_object_list(value: object, /) -> TypeIs[list[object]]:
    """Return whether a value is a list with object-typed contents."""
    return isinstance(value, list)


@beartype
def _is_object_sequence(
    value: object,
    /,
) -> TypeIs[list[object] | set[object]]:
    """Return whether a value is a list or set with object-typed
    contents.
    """
    return isinstance(value, (list, set))


@beartype
def _is_object_pair(
    value: object,
    /,
) -> TypeIs[tuple[object, object]]:
    """Return whether a value is a ``!!pairs`` entry."""
    return isinstance(value, tuple)


@beartype
def _is_object_commented_set(value: object, /) -> TypeIs[Iterable[object]]:
    """Return whether *value* is an object-typed ruamel YAML set."""
    return isinstance(value, CommentedSet)


@beartype
def _validate_yaml_mapping_key(*, key: object) -> None:
    """Reject one non-scalar YAML mapping or set key."""
    if _is_yaml_scalar(key):
        return
    msg = (
        "Invalid YAML: mapping keys must be scalar values; "
        f"got {type(key).__name__}"
    )
    raise YAMLParseError(msg)


@beartype
def _is_yaml_scalar(value: object, /) -> TypeIs[Scalar | TaggedScalar]:
    """Return whether *value* is a scalar produced by ruamel."""
    return isinstance(
        value,
        (
            str,
            int,
            float,
            bool,
            dt.date,
            dt.datetime,
            dt.time,
            bytes,
            TaggedScalar,
            type(None),
        ),
    )


@beartype
def _is_yaml_coercible(data: object, /) -> TypeIs[YamlCoercible]:
    """Validate and narrow one recursively loaded YAML value."""
    if _is_yaml_scalar(data):
        return True
    if _is_object_dict(data):
        for key, value in data.items():
            _validate_yaml_mapping_key(key=key)
            if not _is_yaml_coercible(value):
                raise NotImplementedError
        return True
    if _is_object_commented_set(data):
        for key in data:
            _validate_yaml_mapping_key(key=key)
        return True
    if _is_object_pair(data):
        pair_key, pair_value = data
        _validate_yaml_mapping_key(key=pair_key)
        return _is_yaml_coercible(pair_value)
    if _is_object_sequence(data):
        return all(_is_yaml_coercible(item) for item in data)
    raise NotImplementedError


@beartype
def _coerce_yaml_data(*, data: object) -> Value:
    """Validate and normalize parser data at the YAML boundary."""
    if _is_yaml_coercible(data):
        return _unwrap_yaml_data(data=data)
    raise NotImplementedError


@beartype
def _unwrap_yaml_data(*, data: YamlCoercible) -> Value:
    """Recursively unwrap ruamel YAML wrappers to plain Python types.

    The round-trip loader returns ``CommentedOrderedMap`` for YAML
    ``!!omap`` nodes; those are converted to literalizer's own
    :class:`OrderedMap` so ordered-map detection in :func:`_literalize`
    does not depend on the ruamel class hierarchy.  Other mappings come
    through as ``CommentedMap`` and are demoted to plain ``dict``.
    :class:`CommentedSet` does not subclass :class:`set`, so
    it is converted as well.  Scalar leaves (including dict keys) are
    unwrapped to plain Python types so type-based dispatch sees
    ``int`` rather than ``ScalarInt`` and friends.

    Non-string dict keys are preserved as their native scalar type;
    languages that cannot represent them are gated by
    :attr:`Language.supports_non_string_dict_keys` in
    :mod:`literalizer._literalize`.
    """
    if isinstance(
        data,
        (
            TaggedScalar,
            bool,
            int,
            float,
            str,
            dt.datetime,
            dt.date,
            dt.time,
            bytes,
            type(None),
        ),
    ):
        return unwrap_yaml_scalar(value=data)
    # ``CommentedOrderedMap`` is a ``dict`` subclass, but represents
    # ``!!omap`` and must become an ``OrderedMap`` rather than a plain dict.
    if isinstance(data, CommentedOrderedMap):
        omap_src: dict[Scalar | TaggedScalar, YamlCoercible] = dict(data)
        return OrderedMap(
            [
                (
                    unwrap_yaml_scalar(value=k),
                    _unwrap_yaml_data(data=v),
                )
                for k, v in omap_src.items()
            ]
        )
    # ``CommentedMap`` and ``CommentedSeq`` are subclasses of ``dict`` and
    # ``list`` respectively, so ordinary collection checks unwrap them too.
    if isinstance(data, dict):
        mapping: dict[Scalar | TaggedScalar, YamlCoercible] = data
        return {
            unwrap_yaml_scalar(value=k): _unwrap_yaml_data(data=v)
            for k, v in mapping.items()
        }
    if isinstance(data, list):
        items: list[YamlCoercible] = data
        return [_unwrap_yaml_data(data=item) for item in items]
    if isinstance(data, tuple):
        # A ``!!pairs`` node resolves to a list of two-tuples.  The tag is
        # defined as a sequence of single-key mappings, and unlike ``!!omap``
        # it admits a repeated key, so each pair becomes its own mapping
        # rather than one merged map (issue #3922).
        pair: tuple[Scalar | TaggedScalar, YamlCoercible] = data
        pair_key, pair_value = pair
        return {
            unwrap_yaml_scalar(value=pair_key): _unwrap_yaml_data(
                data=pair_value
            )
        }
    members: set[Scalar | TaggedScalar] = set(data)
    return {unwrap_yaml_scalar(value=item) for item in members}


class _InvalidJSONConstantError(ValueError):
    """Raised when strict JSON contains NaN or infinity."""


class _FiniteFloatRangeError(ValueError):
    """Raised when a finite token cannot survive binary64 conversion."""


@beartype
def _parse_finite_float(value: str, /) -> float:
    """Convert *value* without silent overflow or underflow."""
    normalized = value.replace("_", "")
    exact = decimal.Decimal(value=normalized)
    converted = float(normalized)
    if exact.is_finite() and (
        math.isinf(converted) or (converted == 0 and exact != 0)
    ):
        msg = f"finite numeric token {value!r} is outside binary64 range"
        raise _FiniteFloatRangeError(msg)
    return converted


_DECIMAL_BASE = 10

_BITS_PER_DECIMAL_DIGIT_FLOOR = 3
"""A conservative lower bound on the bits one decimal digit carries.

An integer of at most ``limit * 3`` bits is below ``10 ** limit``, so it
is always inside the interpreter's conversion limit and needs no check.
"""


@beartype
def reject_excessive_integer_digits(*, value: int) -> None:
    """Reject an integer the interpreter refuses to write out as text.

    CPython caps ``int``-to-``str`` conversion and raises a bare
    ``ValueError`` naming ``sys.set_int_max_str_digits``, which
    describes the interpreter rather than the input (issue #4558).
    """
    limit = sys.get_int_max_str_digits()
    if limit == 0:
        return
    if value.bit_length() <= limit * _BITS_PER_DECIMAL_DIGIT_FLOOR:
        return
    try:
        _ = str(object=value)
    except ValueError as exc:
        raise ExcessiveIntegerDigitsError(limit=limit) from exc


@beartype
def reject_excessive_decimal_token(*, token: str) -> None:
    """Reject a decimal integer token too wide to write back out.

    Checked on the spelling rather than on the value, because ``int``
    refuses a wide token with the same bare ``ValueError`` that writing
    one out raises, so there is no value to inspect (issue #4558).  A
    token that is not a plain run of decimal digits is left alone: a
    float or a non-decimal base carries its own magnitude.
    """
    limit = sys.get_int_max_str_digits()
    digits = token.lstrip("+-").replace("_", "").lstrip("0")
    if limit != 0 and len(digits) > limit and digits.isdigit():
        raise ExcessiveIntegerDigitsError(limit=limit)


@beartype
def _parse_integer_preserving_negative_zero(value: str, /) -> int | float:
    """Parse an integer token while retaining negative zero's sign."""
    if value == "-0":
        return -0.0
    reject_excessive_decimal_token(token=value)
    return int(value, base=_DECIMAL_BASE)


@beartype
def _validate_yaml_float_tokens(*, source: str) -> None:
    """Check plain YAML numeric tokens before their value is rounded."""
    if "e" not in source.lower():
        return
    tokens = get_yaml().scan(stream=source)
    for token in tokens:
        if not isinstance(token, _YamlScalarToken) or token.style is not None:
            continue
        value = token.value
        if (
            re.fullmatch(
                pattern=(
                    r"[-+]?(?:[0-9][0-9_]*)(?:\.[0-9_]*)?"
                    r"[eE][-+]?[0-9][0-9_]*"
                ),
                string=value,
            )
            is not None
        ):
            _ = _parse_finite_float(value)


@beartype
def _reject_json_constant(value: str, /) -> Value:
    """Reject Python's non-standard JSON numeric constants."""
    msg = f"Invalid JSON constant: {value}"
    raise _InvalidJSONConstantError(msg)


def _is_decoded_value(data: object, /) -> TypeIs[Value]:
    """Check decoded data against the shared value model."""
    try:
        die_if_unbearable(obj=data, hint=Value)
    except BeartypeDoorHintViolation:
        return False
    return True


def require_decoded_value(*, data: object) -> Value:
    """Check the standard JSON decoder's dynamically typed result."""
    if not _is_decoded_value(data):
        msg = "The JSON decoder returned an unsupported value"
        raise TypeError(msg)
    return data


@beartype
def _parse_json(*, source: str) -> ParsedInput:
    """Parse a JSON string into a ``ParsedInput``."""
    try:
        data: object = json.loads(
            s=source,
            object_pairs_hook=_json_object_without_duplicate_keys,
            parse_constant=_reject_json_constant,
            parse_float=_parse_finite_float,
            parse_int=_parse_integer_preserving_negative_zero,
        )
    except (
        _DuplicateJSONKeyError,
        _InvalidJSONConstantError,
        _FiniteFloatRangeError,
    ) as exc:
        raise _format_parse_error(
            input_format=InputFormat.JSON, detail=str(object=exc)
        ) from exc
    except json.JSONDecodeError as exc:
        message = (
            f"Invalid JSON: {exc.msg} at line {exc.lineno} column {exc.colno}"
        )
        raise JSONParseError(
            message,
            line=exc.lineno,
            column=exc.colno,
        ) from exc
    return ParsedPlain(data=require_decoded_value(data=data), comments=None)


@beartype
def _json_value(*, data: json5_document.Value | jsonc_document.Value) -> Value:
    """Widen string-keyed parser collections to the shared value model."""
    match data:
        case dict():
            return {
                key: _json_value(data=value) for key, value in data.items()
            }
        case list():
            return [_json_value(data=value) for value in data]
        case _:
            return data


@beartype
def _parse_json_document(
    *, source: str, input_format: InputFormat
) -> ParsedInput:
    """Parse JSONC or JSON5 values and adapt document-parser errors."""
    is_jsonc = input_format == InputFormat.JSONC
    parse = jsonc_document.parse if is_jsonc else json5_document.parse
    try:
        document = parse(source=source)
    except (
        jsonc_document.JSONCDecodeError,
        json5_document.JSON5DecodeError,
    ) as exc:
        if exc.reason in (
            jsonc_document.ErrorKind.INTEGER_DIGITS,
            json5_document.ErrorKind.INTEGER_DIGITS,
        ):
            raise ExcessiveIntegerDigitsError(
                limit=sys.get_int_max_str_digits()
            ) from exc
        message = (
            f"Invalid {input_format.name}: {exc.msg} "
            f"at line {exc.lineno} column {exc.colno}"
        )
        error_type = JSONCParseError if is_jsonc else JSON5ParseError
        raise error_type(message, line=exc.lineno, column=exc.colno) from exc
    return ParsedPlain(
        data=_json_value(data=document.value),
        comments=extract_json_comments(document=document),
    )


_YAML_INT_TAG = "tag:yaml.org,2002:int"


@beartype
def _signed_zero_yaml_constructors(
    *, constructor: object
) -> dict[str | None, object]:
    """Copy a constructor table, retaining signed integer zero."""
    if not isinstance(constructor, _YamlConstructor):
        raise NotImplementedError
    original = constructor.yaml_constructors[_YAML_INT_TAG]
    if not isinstance(original, _YamlIntegerConstructor):
        raise NotImplementedError

    @beartype
    def _construct(
        constructor_obj: object, node: _YamlScalarNode, /
    ) -> object:
        """Construct a YAML integer while preserving signed zero.

        ruamel converts the token itself, so the digit count is checked
        first: otherwise the interpreter's conversion limit surfaces as
        its own bare ``ValueError`` (issue #4558).
        """
        value: str = node.value
        if re.fullmatch(pattern=r"-0(?:_?0)*", string=value) is not None:
            return -0.0
        reject_excessive_decimal_token(token=value)
        return original(constructor_obj, node)

    return {**constructor.yaml_constructors, _YAML_INT_TAG: _construct}


class _SignedZeroSafeConstructor(SafeConstructor):
    """Safe loader with its own signed-zero integer dispatch table."""


_SignedZeroSafeConstructor.yaml_constructors = _signed_zero_yaml_constructors(
    constructor=SafeConstructor
)


class _SignedZeroRoundTripConstructor(RoundTripConstructor):
    """Round-trip loader with its own signed-zero integer dispatch
    table.
    """


_SignedZeroRoundTripConstructor.yaml_constructors = (
    _signed_zero_yaml_constructors(constructor=RoundTripConstructor)
)


@beartype
def _configure_negative_zero_yaml_constructor(*, ruamel_yaml: _Yaml) -> None:
    """Select the private constructor matching this loader's parser."""
    ruamel_yaml.Constructor = (
        _SignedZeroRoundTripConstructor
        if issubclass(ruamel_yaml.Constructor, RoundTripConstructor)
        else _SignedZeroSafeConstructor
    )


class _YamlParserCache(threading.local):
    """One pair of mutable ruamel parsers per calling thread."""

    round_trip: _Yaml | None = None
    safe: _Yaml | None = None


_YAML_PARSERS = _YamlParserCache()


@beartype
def get_yaml() -> _Yaml:
    """Return this thread's cached round-trip ``YAML`` instance.

    The round-trip loader is used everywhere so a single parse covers
    both data extraction and comment metadata.  Constructing ``YAML()``
    globs the package directory for plug-ins on every call. A thread-local
    cache avoids that cost without sharing mutable parser state between
    concurrent calls.
    """
    cached = _YAML_PARSERS.round_trip
    if cached is None:
        cached = require_yaml(yaml=YAML())
        _configure_negative_zero_yaml_constructor(ruamel_yaml=cached)
        _YAML_PARSERS.round_trip = cached
    return cached


@beartype
def _get_safe_yaml() -> _Yaml:
    """Return this thread's safe (C-backed) ``YAML`` instance.

    Used for the comment-free fast path in :func:`_parse_yaml`: the
    round-trip loader is pure Python and ~8x slower than the safe
    loader backed by ``ruamel.yaml.clib``.  When the source contains
    none of the constructs that require round-trip fidelity (comments,
    explicit tags, merge keys), the data parsed by the safe loader is
    structurally identical to the demoted round-trip data.
    """
    cached = _YAML_PARSERS.safe
    if cached is None:
        cached = require_yaml(yaml=YAML(typ="safe", pure=False))
        _configure_negative_zero_yaml_constructor(ruamel_yaml=cached)
        _YAML_PARSERS.safe = cached
    return cached


@beartype
def _yaml_load_detail(*, exc: Exception) -> object:
    """Describe one ruamel failure for the public error message.

    ``ruamel`` reports a repeated key in an ``!!omap`` by asserting
    rather than by raising a parser error, and that assertion carries
    no message of its own (issue #3967).  An ``IndexError`` or
    ``AttributeError`` out of the scanner carries none either.
    """
    if isinstance(exc, AssertionError):
        return "duplicate key in an ordered mapping"
    if isinstance(exc, (IndexError, AttributeError)):
        return "malformed input"
    return exc


@beartype
def _yaml_needs_roundtrip(*, source: str) -> bool:
    """Return True when *source* needs the comment-preserving loader.

    The fast path is only safe when the source has none of the
    constructs that either carry metadata the safe loader drops
    (``#`` comments) or resolve differently between the two loaders
    (explicit ``!``/``!!`` tags such as ``!!omap``/``!!set``,
    anchors/aliases, merge keys, and ``=`` plain scalars that the safe
    loader resolves as a legacy value tag).  The checks are intentionally
    conservative text-presence checks — a ``#`` inside a quoted string
    still forces the slow path, which is correct but slightly
    pessimistic.
    """
    return (
        "#" in source
        or "!" in source
        or "&" in source
        or "*" in source
        or "<<" in source
        or "=" in source
    )


@beartype
@dataclasses.dataclass(frozen=True, kw_only=True)
class _YamlAnchorBinding:
    """The identity of one anchored collection as it opens."""

    anchor: str


@beartype
def _yaml_event_anchor(*, event: _AnchoredYamlEvent) -> str:
    """Return *event*'s anchor, or the empty string when absent."""
    if event.anchor is None:
        return ""
    return event.anchor


@beartype
def _close_yaml_collection(
    *,
    open_collections: list[_YamlAnchorBinding | None],
    open_anchors: dict[str, _YamlAnchorBinding],
) -> None:
    """Close the current collection without removing a newer binding."""
    closing = open_collections.pop()
    if closing is not None and open_anchors.get(closing.anchor) is closing:
        del open_anchors[closing.anchor]


@beartype
def _self_referential_alias(*, source: str) -> str | None:
    """Return the anchor of an alias written inside the node it names.

    An alias uses the most recent binding of its anchor name. Closing a
    collection completes that particular binding even if a newer node
    has since claimed the same name. For example, in ``&x [1, &x 2, *x]``
    the alias refers to the scalar while the outer sequence is still open.
    """
    open_anchors: dict[str, _YamlAnchorBinding] = {}
    open_collections: list[_YamlAnchorBinding | None] = []
    try:
        for event in require_yaml(yaml=YAML()).parse(stream=source):
            match event:
                case CollectionStartEvent():
                    anchor = _yaml_event_anchor(event=event)
                    binding = None
                    if anchor != "":
                        binding = _YamlAnchorBinding(anchor=anchor)
                        open_anchors[anchor] = binding
                    open_collections.append(binding)
                case CollectionEndEvent():
                    _close_yaml_collection(
                        open_collections=open_collections,
                        open_anchors=open_anchors,
                    )
                case ScalarEvent():
                    anchor = _yaml_event_anchor(event=event)
                    _ = open_anchors.pop(anchor, None)
                case AliasEvent() if (
                    alias := _yaml_event_anchor(event=event)
                ) in open_anchors:
                    return alias
                case _:
                    pass
    except (YAMLError, ValueError, IndexError, AttributeError):
        # Malformed input: the load reports it with a position instead.
        return None
    return None


@beartype
def _reject_yaml_alias_cycle(*, source: str) -> None:
    """Reject a YAML alias written inside the node it names.

    ruamel cannot build a value for such an alias: it leaves ``None``
    where the alias was, so the document silently loses the reference,
    or descends without end and the failure is reported as excessive
    nesting.  The event stream still shows it, because the alias arrives
    while the collection carrying its anchor is open (issue #4562).
    """
    if "&" not in source or "*" not in source:
        return
    anchor = _self_referential_alias(source=source)
    if anchor is None:
        return
    raise _format_parse_error(
        input_format=InputFormat.YAML,
        detail=f"alias *{anchor} refers to the node that defines it",
    )


@beartype
def _check_yaml_numbers(*, source: str) -> None:
    """Translate numeric scanner failures and discard partial state."""
    try:
        _validate_yaml_float_tokens(source=source)
    except (
        YAMLError,
        ValueError,
        IndexError,
        AttributeError,
    ) as exc:
        # The scan is abandoned part way through whenever it raises, so
        # the thread's parser keeps whatever state it had reached.
        # Never hand that to the next public call (issue #3959).
        _YAML_PARSERS.round_trip = None
        message = f"Invalid YAML: {_yaml_load_detail(exc=exc)}"
        raise YAMLParseError(message) from exc


@beartype
def _parse_yaml(*, source: str) -> ParsedInput:
    """Parse a YAML string into a ``ParsedInput``.

    When the source contains no comments or other round-trip-only
    constructs, uses a C-backed safe loader and marks the result with
    ``yaml_needs_comment_resolve=False`` so the comment-resolution
    phase can be skipped.  Otherwise uses the comment-preserving
    (round-trip) loader so the same parse can later feed comment
    extraction without a second pass through the YAML source.
    """
    _reject_yaml_alias_cycle(source=source)
    # A plain exponent needs a mantissa and at least one exponent digit.
    # The scanner still decides which matches are actual numeric tokens.
    if re.search(pattern=r"[0-9_.][eE][-+]?[0-9]", string=source) is not None:
        _check_yaml_numbers(source=source)
    try:
        return _load_yaml(source=source)
    except YAMLParseError:
        # Preserve scanner diagnostics for malformed input even when
        # there was no reason to scan it before loading.
        _check_yaml_numbers(source=source)
        raise


@beartype
def _load_yaml(*, source: str) -> ParsedInput:
    """Load YAML with the parser required for its document features."""
    if _yaml_needs_roundtrip(source=source):
        ruamel_yaml = get_yaml()
        try:
            # https://sourceforge.net/p/ruamel-yaml/tickets/564/
            raw_data = ruamel_yaml.load(stream=source)
        except (
            YAMLError,
            ValueError,
            IndexError,
            AttributeError,
            AssertionError,
        ) as exc:
            # A failed ruamel load leaves mutable scanner/parser state
            # behind. Never expose that partial state to the next public
            # call on this thread.
            _YAML_PARSERS.round_trip = None
            detail = _yaml_load_detail(exc=exc)
            message = f"Invalid YAML: {detail}"
            mark = _parser_mark(exc=exc)
            effective_line_4 = None
            effective_column_4 = None
            if mark is not None:
                effective_line_4 = mark.line + 1
                effective_column_4 = mark.column + 1
            raise YAMLParseError(
                message,
                line=effective_line_4,
                column=effective_column_4,
            ) from exc
        data = _coerce_yaml_data(data=raw_data)
        return ParsedYaml(
            data=data,
            raw_data=raw_data,
            needs_comment_resolve=True,
        )

    safe_yaml = _get_safe_yaml()
    try:
        plain_data = safe_yaml.load(stream=source)
    except (
        YAMLError,
        ValueError,
        IndexError,
        AttributeError,
        AssertionError,
    ) as exc:
        _YAML_PARSERS.safe = None
        detail = _yaml_load_detail(exc=exc)
        message = f"Invalid YAML: {detail}"
        mark = _parser_mark(exc=exc)
        effective_line_2 = None
        effective_column_2 = None
        if mark is not None:
            effective_line_2 = mark.line + 1
            effective_column_2 = mark.column + 1
        raise YAMLParseError(
            message,
            line=effective_line_2,
            column=effective_column_2,
        ) from exc
    data = _coerce_yaml_data(data=plain_data)
    return ParsedYaml(
        data=data,
        raw_data=plain_data,
        needs_comment_resolve=False,
    )


type _TomlData = dict[str, _TomlData] | list[_TomlData] | Scalar


@beartype
def _validate_toml_float_tokens(*, data: object) -> None:
    """Check TOML numeric tokens before unwrapping discards their
    spelling.
    """
    if isinstance(data, TomlFloat | TomlInteger):
        # tomlkit reads a decimal integer too wide for ``int`` as a
        # float, so checking the spelling first reports the real cause
        # rather than a binary64 range complaint (issue #4558).
        reject_excessive_decimal_token(token=data.as_string())
    if isinstance(data, TomlFloat):
        _ = _parse_finite_float(data.as_string())
    elif _is_object_dict(data):
        for value in data.values():
            _validate_toml_float_tokens(data=value)
    elif _is_object_list(data):
        for value in data:
            _validate_toml_float_tokens(data=value)


@beartype
def _preserve_toml_negative_zero(
    *, data: _TomlData, raw_data: object
) -> _TomlData:
    """Rebuild TOML data with signed integer zero represented as a
    float.
    """
    if isinstance(raw_data, TomlInteger) and raw_data.as_string() == "-0":
        return -0.0
    if isinstance(data, dict) and _is_object_dict(raw_data):
        return {
            key: _preserve_toml_negative_zero(
                data=value,
                raw_data=raw_data[key],
            )
            for key, value in data.items()
        }
    if isinstance(data, list) and _is_object_list(raw_data):
        return [
            _preserve_toml_negative_zero(
                data=value,
                raw_data=raw_data[index],
            )
            for index, value in enumerate(iterable=data)
        ]
    return data


@beartype
def _toml_data_to_value(*, data: _TomlData) -> Value:
    """Re-shape ``tomlkit`` output as a ``Value``.

    ``tomlkit.TOMLDocument.unwrap`` returns ``dict[str, Any]`` (modeled
    as ``_TomlData`` here); its dict and list arms have narrower static
    types than ``Value`` so dicts/lists are rebuilt to widen them.
    Scalar leaves -- including ``datetime.time`` now that it's part of
    ``Scalar`` -- are passed through unchanged.
    """
    match data:
        case dict():
            coerced: dict[Scalar, Value] = {
                k: _toml_data_to_value(data=v) for k, v in data.items()
            }
            return coerced
        case list():
            return [_toml_data_to_value(data=item) for item in data]
        case _:
            return data


@beartype
def _parse_toml(*, source: str) -> ParsedInput:
    """Parse a TOML string into a ``ParsedInput``."""
    try:
        toml_doc = tomlkit.parse(string=source)
    except TOMLKitError as exc:
        message = f"Invalid TOML: {exc}"
        effective_line_3 = None
        effective_column_3 = None
        if isinstance(exc, _PositionedTomlError):
            effective_line_3 = exc.line
            effective_column_3 = exc.col + 1
        raise TOMLParseError(
            message,
            line=effective_line_3,
            column=effective_column_3,
        ) from exc
    try:
        _validate_toml_float_tokens(data=toml_doc)
    except _FiniteFloatRangeError as exc:
        message = f"Invalid TOML: {exc}"
        raise TOMLParseError(message) from exc
    return ParsedToml(
        data=_toml_data_to_value(
            data=_preserve_toml_negative_zero(
                data=toml_doc.unwrap(),
                raw_data=toml_doc,
            ),
        ),
        toml_doc=toml_doc,
    )


@beartype
def _parse_by_format(
    *,
    source: str,
    input_format: InputFormat,
) -> ParsedInput:
    """Dispatch to the parser selected by *input_format*."""
    match input_format:
        case InputFormat.JSON:
            return _parse_json(source=source)
        case InputFormat.JSONC | InputFormat.JSON5:
            return _parse_json_document(
                source=source, input_format=input_format
            )
        case InputFormat.YAML:
            return _parse_yaml(source=source)
        case InputFormat.TOML:
            return _parse_toml(source=source)
        case _ as unreachable:
            assert_never(unreachable)


@beartype
def parse_input(*, source: str, input_format: InputFormat) -> ParsedInput:
    """Parse and coerce an input string according to its format."""
    if (source_surrogate := _find_surrogate(data=source)) is not None:
        raise _surrogate_parse_error(
            input_format=input_format,
            surrogate=source_surrogate,
        )

    try:
        parsed = _parse_by_format(source=source, input_format=input_format)
        surrogate = _find_surrogate(data=parsed.data)
    except RecursionError as exc:
        raise recursion_parse_error(input_format=input_format) from exc
    if surrogate is not None:
        raise _surrogate_parse_error(
            input_format=input_format,
            surrogate=surrogate,
        )
    return parsed
