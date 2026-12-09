"""COBOL language specification (GnuCOBOL free-format)."""

import dataclasses
import datetime as dt
import enum
import re
import textwrap
from collections.abc import Callable, Iterable, Mapping, Sequence
from functools import cached_property, partial
from types import MappingProxyType
from typing import TYPE_CHECKING, ClassVar, override

from beartype import beartype

from literalizer._checks import reject_cjson_unrepresentable
from literalizer._formatters.collection_openers import (
    fixed_open,
)
from literalizer._formatters.format_dates import (
    format_date_iso,
    format_datetime_epoch,
    format_datetime_iso,
    format_time_iso,
)
from literalizer._formatters.format_entries import (
    format_bytes_base64,
    format_bytes_hex,
    passthrough_sequence_entry,
)
from literalizer._formatters.format_floats import (
    format_float_fixed,
    format_float_repr,
    format_float_scientific,
    reject_special_floats,
)
from literalizer._formatters.format_integers import (
    make_overflow_fallback_formatter,
    raise_for_unrepresentable_int,
)
from literalizer._formatters.format_json_value import JsonValue, to_jsonable
from literalizer._formatters.format_strings import (
    reject_nul_string_formatter,
)
from literalizer._language import (
    ALL_REF_CASES,
    NO_CALL_PARAMETER_LIMIT,
    NO_HETEROGENEOUS_BEHAVIOR,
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
    FileSection,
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
    RenderedCallStub,
    SequenceFormatConfig,
    SetFormatConfig,
    StubReturn,
    TrailingCommaConfig,
    VariantMetadata,
    body_preamble_from_scalars,
    decode_file_sections,
    default_call_data_dependent_preamble,
    default_consumable_ref_value_inhibits_consuming_form,
    default_format_call_arg_ref_identifier,
    default_format_call_arg_ref_identifier_consumable,
    default_format_call_stub,
    default_format_call_variable_assignment,
    default_format_call_variable_declaration,
    default_sequence_binding_declarations,
    default_type_hint_collection_preamble_lines,
    default_wrap_calls_with_declarations,
    encode_file_sections,
    identity_constructor_target,
    is_reserved_identifier,
    no_call_binding_body_preamble,
    no_call_binding_file_pragmas,
    no_data_preamble,
    no_format_integer_beyond_i64,
    no_format_integer_widened,
    no_leading_preamble,
    prepend_body_preamble,
    requires_declared_binding,
)
from literalizer._types import Value
from literalizer.exceptions import (
    CallArgNotSupportedError,
    IncompatibleFormatsError,
    UnrepresentableEmptyDictError,
    UnrepresentableInputError,
    UnrepresentableStringError,
)

_COBOL_MAX_GROUP_LEVEL = 49
_COBOL_LEVEL_SPACING = 5

_COBOL_EMPTY_LITERAL = "05 FILLER PIC X(1) VALUE SPACES."
_COBOL_PIC_S9_18_MAX = 10**18 - 1
_COBOL_PIC_S9_18_MIN = -_COBOL_PIC_S9_18_MAX


_COBOL_MAX_NUMERIC_LITERAL_DIGITS = 38


@beartype
def _format_cobol_float_fixed(value: float, /) -> str:
    """Keep fixed-point literals within COBOL's 38-digit limit."""
    rendered = format_float_fixed(value)
    if sum(character.isdigit() for character in rendered) > (
        _COBOL_MAX_NUMERIC_LITERAL_DIGITS
    ):
        return format_float_scientific(value)
    return rendered


@beartype
def _format_string_cobol(value: str, /) -> str:
    """Format a COBOL alphanumeric string literal.

    Double quotes are escaped by doubling them, then the whole string
    is wrapped in double quotes.

    Example: ``say "hi" loud`` becomes ``"say ""hi"" loud"``.
    """
    escaped = value.replace('"', '""')
    return f'"{escaped}"'


# The control characters a plain COBOL alphanumeric literal cannot
# carry.  A literal has no escape sequences and cannot span lines, so
# these were silently replaced with spaces; the ``json_type=CJSON``
# value tree splices them as ``X"NN"`` fragments instead and is
# unaffected (issue #4513).
_COBOL_UNREPRESENTABLE_CONTROLS: Mapping[str, str] = MappingProxyType(
    mapping={
        "\t": "TAB",
        "\n": "LF",
        "\r": "CR",
    }
)


@beartype
def _reject_cjson_call_arg(value: Value, /) -> None:
    """Reject a call argument the cJSON representation would change."""
    reject_cjson_unrepresentable(data=value, language_name="Cobol")


@beartype
def _reject_cobol_control_call_arg(data: Value, /) -> None:
    """Reject a call argument carrying a control a literal cannot
    carry.
    """
    control = _first_cobol_unrepresentable_control(data=data)
    if control is not None:
        raise UnrepresentableStringError(
            language_name="COBOL",
            character_name=control,
        )


@beartype
def _first_cobol_unrepresentable_control(*, data: Value) -> str | None:
    """Return the name of the first control character a literal cannot
    carry, or ``None``.

    Only value positions are walked: a plain COBOL mapping key names a
    data item rather than being emitted as a literal, so a control
    character there is spelled out by the data-name derivation.
    """
    match data:
        case str():
            return next(
                (
                    name
                    for character, name in (
                        _COBOL_UNREPRESENTABLE_CONTROLS.items()
                    )
                    if character in data
                ),
                None,
            )
        case dict():
            values: Iterable[Value] = data.values()
        case list() | set():
            values = data
        case _:
            return None
    return next(
        (
            found
            for found in (
                _first_cobol_unrepresentable_control(data=value)
                for value in values
            )
            if found is not None
        ),
        None,
    )


@beartype
def _data_has_empty_string_value(*, data: Value) -> bool:
    """Return whether a value produces an empty alphanumeric string."""
    if isinstance(data, dict):
        return any(
            _data_has_empty_string_value(data=value) for value in data.values()
        )
    if isinstance(data, (list, set)):
        return any(_data_has_empty_string_value(data=value) for value in data)
    if isinstance(data, bytes):
        return len(data) == 0
    return data == ""


@beartype
def _first_cobol_placeholder(*, data: Value) -> str | None:
    """Return the first value shape plain COBOL would collapse to
    spaces.
    """
    values: Iterable[Value]
    if data is None:
        return "null"
    if isinstance(data, dict):
        if len(data) == 0:
            return "an empty mapping"
        values = data.values()
    elif isinstance(data, (list, set)):
        if len(data) == 0:
            return "an empty container"
        values = data
    else:
        return None
    return next(
        (
            placeholder
            for value in values
            if (placeholder := _first_cobol_placeholder(data=value))
            is not None
        ),
        None,
    )


_COBOL_LINE_BUDGET = 460
"""How long a source line this module writes may grow.

GnuCOBOL truncates source text past 512 bytes, so a long value is
continued instead (issue #4470).  The budget stays under that limit
because an entry is indented again when it is placed in a section.
"""

_COBOL_LITERAL_RUN_LENGTH = 400
"""How many bytes one quoted run inside a value may grow to.

A COBOL alphanumeric literal has no escape sequences and cannot span
lines, so a long value is carried by several quoted runs joined with
``&`` rather than by one run the source line cannot hold.  The limit
GnuCOBOL truncates at counts bytes, so a run of multi-byte characters
is measured the same way.
"""

_COBOL_CONTINUATION_INDENT = "    "
"""What a continued value line resumes with, before its ``&``."""


@beartype
def _cobol_quoted_runs(literal: str, /) -> list[str]:
    """Split a quoted literal into runs that each fit on a line.

    A double quote inside the literal is written as a doubled pair and
    is never split down the middle.
    """
    inner = literal[1:-1]
    runs: list[str] = []
    current = ""
    used = 0
    index = 0
    while index < len(inner):
        width = 1
        if inner[index] == '"':
            width = 2
        piece = inner[index : index + width]
        size = len(piece.encode(encoding="utf-8"))
        if used + size > _COBOL_LITERAL_RUN_LENGTH:
            runs.append(current)
            current = ""
            used = 0
        current += piece
        used += size
        index += width
    runs.append(current)
    return [f'"{run}"' for run in runs]


@beartype
def _cobol_value_tokens(value: str, /) -> list[str]:
    """Return the parts a formatted *value* is written as."""
    if value.startswith('"') and value.endswith('"'):
        return _cobol_quoted_runs(value)
    return [value]


@beartype
def _cobol_value_entry(*, prefix: str, tokens: Sequence[str]) -> str:
    """Return a data entry whose value fits the source line budget."""
    lines: list[str] = []
    current = f"{prefix} VALUE {tokens[0]}"
    for token in tokens[1:]:
        candidate = f"{current} & {token}"
        if len(candidate.encode(encoding="utf-8")) <= _COBOL_LINE_BUDGET:
            current = candidate
            continue
        lines.append(current)
        current = f"{_COBOL_CONTINUATION_INDENT}& {token}"
    lines.append(f"{current}.")
    return "\n".join(lines)


@beartype
def _is_data_entry(*, s: str) -> bool:
    """Return True if *s* looks like a COBOL DATA DIVISION entry.

    A DATA DIVISION entry starts with two decimal digits followed by a
    space (e.g. ``05 FILLER ...``).
    """
    return bool(re.match(pattern=r"^\d{2} ", string=s))


@beartype
def _pic_from_value(
    *,
    original: Value,
    formatted: str,
    datetime_as_int: bool,
) -> str:
    """Return a COBOL PIC (or storage) clause for a source value."""
    if original is None:
        return "PIC X(1)"
    if isinstance(original, dt.datetime) and datetime_as_int:
        return "PIC S9(18) COMP-5"
    if isinstance(
        original,
        (str, bytes, dt.date, dt.time),
    ):
        inner = formatted[1:-1].replace('""', '"')
        return f"PIC X({max(1, len(inner.encode(encoding='utf-8')))})"
    if isinstance(original, (bool, int)):
        return "PIC S9(18) COMP-5"
    return "COMP-2"


@beartype
def _to_cobol_entry(
    *,
    original: Value,
    value: str,
    name: str,
    level: int,
    datetime_as_int: bool,
) -> str:
    """Wrap a scalar literal in a COBOL DATA DIVISION entry.

    Example: ``"42"`` → ``"05 FILLER PIC S9(18) COMP-5 VALUE 42."``
    """
    picture_clause = _pic_from_value(
        original=original,
        formatted=value,
        datetime_as_int=datetime_as_int,
    )
    return _cobol_value_entry(
        prefix=f"{level:02d} {name} {picture_clause}",
        tokens=_cobol_value_tokens(value),
    )


@beartype
def _bump_levels(*, content: str) -> str:
    """Place entries below a new level-05 group.

    Keep the usual five-level spacing while it fits. For deeper groups,
    compact the distinct levels so children remain below their parents
    instead of clamping several generations to level 49.
    """
    pattern = r"^(\s*)(\d{2})(\s)"
    levels = sorted(
        {
            int(match.group(2))
            for match in re.finditer(
                pattern=pattern,
                string=content,
                flags=re.MULTILINE,
            )
        }
    )
    bumped = (
        {
            level: index + _COBOL_LEVEL_SPACING + 1
            for index, level in enumerate(iterable=levels)
        }
        if max(levels, default=0)
        > _COBOL_MAX_GROUP_LEVEL - _COBOL_LEVEL_SPACING
        else {level: level + _COBOL_LEVEL_SPACING for level in levels}
    )

    @beartype
    def _bump(m: re.Match[str], /) -> str:
        """Return an entry with its allocated child level."""
        return f"{m.group(1)}{bumped[int(m.group(2))]:02d}{m.group(3)}"

    return re.sub(
        pattern=pattern,
        repl=_bump,
        string=content,
        flags=re.MULTILINE,
    )


@beartype
def _format_cobol_sequence_entry(
    original: Value,
    item: str,
    /,
    *,
    datetime_as_int: bool,
) -> str:
    """Format a sequence item as a COBOL DATA DIVISION entry.

    Scalar values become ``05 FILLER PIC … VALUE …`` items.
    Nested collections are wrapped in a ``05 FILLER.`` group with
    inner level numbers bumped by 5.
    """
    if "\n" in item:
        bumped = _bump_levels(content=item)
        nested = textwrap.indent(text=bumped, prefix="    ")
        return f"05 FILLER.\n{nested}"
    if _is_data_entry(s=item.strip()):
        return item.strip()
    return _to_cobol_entry(
        original=original,
        value=item,
        name="FILLER",
        level=5,
        datetime_as_int=datetime_as_int,
    )


@beartype
def _key_to_cobol_name(*, raw_key: str) -> str:
    """Convert a source mapping key to a valid COBOL data name.

    Converts the key to upper case, replaces non-alphanumeric characters
    with hyphens, and adds the ``F-`` prefix to avoid clashes with COBOL
    reserved words. The result is truncated to 28 characters (leaving room
    for the prefix).

    This mapping discards information, so two distinct keys can collapse
    onto the same name (the character rewriting above, or the 28-character
    truncation).  Sibling clashes within a group are resolved afterwards
    by :func:`_disambiguate_data_names`.
    """
    name = raw_key
    name = name.upper()
    name = re.sub(pattern=r"[^A-Z0-9]", repl="-", string=name)
    name = re.sub(pattern=r"-+", repl="-", string=name).strip("-")
    name = name[:28].strip("-")
    if name == "":
        name = "FILLER"
    return f"F-{name}"


# COBOL user-defined words are limited to 30 characters in the COBOL 2002
# dialect this module targets.  ``_key_to_cobol_name`` already truncates a
# single name's body to fit that budget (``F-`` prefix plus 28 characters);
# the collision suffix appended below stays within it too.
_MAX_COBOL_NAME_LENGTH = 30

_DATA_NAME_LINE_RE = re.compile(
    pattern=(
        r"^(?P<indent>\s*)(?P<level>\d{2}) "
        r"(?P<name>[A-Za-z0-9-]+)(?P<rest>.*)$"
    )
)


@beartype
@dataclasses.dataclass(frozen=True)
class _NameScope:
    """Data names already used in one COBOL group.

    ``level`` is the group header's level number; ``used`` holds the
    direct-child names emitted so far so a colliding sibling can be given
    a distinct numeric suffix.
    """

    level: int
    used: set[str]
    next_suffix: dict[str, int]


@beartype
def _unique_cobol_name(*, base: str, scope: _NameScope) -> str:
    """Return *base*, or a suffixed variant absent from *scope.used*.

    On collision a ``-2``, ``-3``, ... suffix is appended; the base is
    truncated first when needed so the result stays within
    :data:`_MAX_COBOL_NAME_LENGTH`.  The chosen name is recorded in
    *scope.used*.  The next suffix is retained per base so repeated
    collisions do not restart the probe at ``-2``.
    """
    if base not in scope.used:
        scope.used.add(base)
        scope.next_suffix[base] = 2
        return base
    counter = scope.next_suffix.get(base, 2)
    while True:
        suffix = f"-{counter}"
        head = base[: _MAX_COBOL_NAME_LENGTH - len(suffix)].rstrip("-")
        proposed_name = f"{head}{suffix}"
        if proposed_name not in scope.used:
            scope.used.add(proposed_name)
            scope.next_suffix[base] = counter + 1
            return proposed_name
        counter += 1


@beartype
def _disambiguate_data_names(*, content: str) -> str:
    """Make sibling COBOL data names unique within each group.

    ``_key_to_cobol_name`` can map distinct JSON keys to the same COBOL
    data name (its character rewriting or the 28-character truncation
    collapses them), producing two sibling items with identical names in
    one group -- ambiguous COBOL that GnuCOBOL refuses to compile once
    the name is referenced.  This pass walks the rendered DATA DIVISION
    entries level by level and appends a numeric suffix to any name that
    repeats among the direct children of one group, leaving ``FILLER``
    (the explicit unnamed placeholder, which may legitimately repeat)
    untouched.
    """
    scopes: list[_NameScope] = []
    out_lines: list[str] = []
    for line in content.split(sep="\n"):
        match = _DATA_NAME_LINE_RE.match(string=line)
        if match is None:
            out_lines.append(line)
            continue
        level = int(match["level"])
        while len(scopes) > 0 and scopes[-1].level >= level:
            _ = scopes.pop()
        name = match["name"]
        if name == "FILLER" or len(scopes) == 0:
            new_name = name
        else:
            new_name = _unique_cobol_name(base=name, scope=scopes[-1])
        scopes.append(_NameScope(level=level, used=set(), next_suffix={}))
        out_lines.append(
            f"{match['indent']}{match['level']} {new_name}{match['rest']}"
        )
    return "\n".join(out_lines)


@beartype
@dataclasses.dataclass(frozen=True)
class _CobolDictFormatConfig(DictFormatConfig):
    """COBOL mapping config that makes normalized sibling names unique."""

    @staticmethod
    @override
    def format_key(*, raw_key: str, formatted_key: str) -> str:
        """Build a COBOL data name from the source key."""
        del formatted_key
        return _key_to_cobol_name(raw_key=raw_key)

    @staticmethod
    @override
    def postprocess_entries(lines: list[str], /) -> list[str]:
        """Disambiguate one mapping even without a variable wrapper."""
        rooted = "\n".join(("00 ROOT.", *lines))
        return _disambiguate_data_names(content=rooted).split(sep="\n")[1:]


@beartype
@dataclasses.dataclass(frozen=True)
class _CobolOrderedMapFormatConfig(OrderedMapFormatConfig):
    """COBOL ordered-map config that classifies source keys."""

    @staticmethod
    @override
    def format_key(*, raw_key: str, formatted_key: str) -> str:
        """Build a COBOL data name from the source key."""
        del formatted_key
        return _key_to_cobol_name(raw_key=raw_key)


@beartype
def _format_cobol_dict_entry(
    key: str,
    raw_value: Value,
    formatted_value: str,
    /,
    *,
    datetime_as_int: bool,
) -> str:
    """Format a COBOL DATA DIVISION entry for a dict key-value pair.

    The key has already been converted to a valid COBOL data name. Scalar
    values produce elementary items; nested collections produce group items
    with bumped level numbers.
    """
    name = key
    if isinstance(raw_value, (list, dict, set)):
        content = formatted_value
        if "\n" not in content:
            content = formatted_value.strip()
        bumped = _bump_levels(content=content)
        nested = textwrap.indent(text=bumped, prefix="    ")
        return f"05 {name}.\n{nested}"
    picture_clause = _pic_from_value(
        original=raw_value,
        formatted=formatted_value,
        datetime_as_int=datetime_as_int,
    )
    return _cobol_value_entry(
        prefix=f"05 {name} {picture_clause}",
        tokens=_cobol_value_tokens(formatted_value),
    )


@beartype
def _to_cobol_name(*, python_name: str) -> str:
    """Convert a Python-style identifier to a COBOL data name.

    Converts the name to upper case and replaces underscores with hyphens.
    """
    return python_name.upper().replace("_", "-")


@beartype
def _cobol_call_target(parts: Sequence[str], /) -> str:
    """Return the COBOL CALL literal and USING keyword for a call target.

    Only the innermost name is used: ``app.client.fetch`` produces
    ``"FETCH" USING`` so that the call site emits
    ``CALL "FETCH" USING BY CONTENT ...``.
    """
    return f'"{_to_cobol_name(python_name=parts[-1])}" USING'


@beartype
def _cobol_format_call_arg(value: Value, formatted: str, /) -> str:
    """Prepend ``BY CONTENT`` to a scalar COBOL CALL argument.

    COBOL compound literals are DATA DIVISION entries, rather than
    expressions that can appear after ``USING BY CONTENT``.  Callers must
    bind those values before passing them to a program.
    """
    if isinstance(value, (list, dict, set)):
        raise CallArgNotSupportedError(
            language_name="COBOL",
            reason=(
                "compound values are DATA DIVISION entries, not inline "
                "CALL arguments"
            ),
        )
    return f"BY CONTENT {formatted}"


@beartype
def _cobol_call_statement(call: str, /) -> str:
    """Wrap a COBOL call expression as a complete CALL statement."""
    return f"CALL {call}."


@beartype
def _cobol_call_stub(
    parts: Sequence[str],
    _params: Sequence[str],
    _stub_return: StubReturn,
    _args: Sequence[Value],
    /,
    *,
    indent: str,
) -> tuple[RenderedCallStub, ...]:
    """Return a nested COBOL program stub for a call target.

    The stub is a minimal nested program that accepts any arguments
    and stops immediately, acting as a valid placeholder for the
    called subprogram.
    """
    name = _to_cobol_name(python_name=parts[-1])
    stub = "\n".join(
        [
            "IDENTIFICATION DIVISION.",
            f"PROGRAM-ID. {name}.",
            "PROCEDURE DIVISION.",
            f"{indent}STOP RUN.",
            f"END PROGRAM {name}.",
        ]
    )
    return (RenderedCallStub(code=stub, declared_names=frozenset({name})),)


@beartype
def _cobol_wrapper_program_name(
    *, program_ids: frozenset[str], base_name: str
) -> str:
    """Choose a wrapper name distinct from its generated nested
    programs.
    """
    occupied = {program_id.casefold() for program_id in program_ids}
    name = base_name
    while name.casefold() in occupied:
        name += "-WRAPPER"
    return name


@beartype
def _apply_variable_declaration(
    *,
    name: str,
    value: str,
    data: Value,
    datetime_as_int: bool,
) -> str:
    """Format a COBOL 01-level variable declaration.

    Scalars become an elementary 01-level item; collections become a
    group 01-level item containing 05-level sub-items.
    """
    cobol_name = _to_cobol_name(python_name=name)
    stripped = value.strip("\n")
    if isinstance(data, (list, dict, set)):
        return _disambiguate_data_names(
            content=f"01 {cobol_name}.\n{stripped}"
        )
    scalar = stripped.strip()
    picture_clause = _pic_from_value(
        original=data,
        formatted=scalar,
        datetime_as_int=datetime_as_int,
    )
    return _cobol_value_entry(
        prefix=f"01 {cobol_name} {picture_clause}",
        tokens=_cobol_value_tokens(scalar),
    )


@beartype
def _format_variable_declaration(
    name: str, value: str, data: Value, _modifiers: frozenset[enum.Enum], /
) -> str:
    """Format a declaration using COBOL's default ISO datetime form."""
    return _apply_variable_declaration(
        name=name,
        value=value,
        data=data,
        datetime_as_int=False,
    )


@beartype
def _build_variable_declaration(
    *, datetime_as_int: bool
) -> Callable[[str, str, Value, frozenset[enum.Enum]], str]:
    """Build a declaration formatter from datetime output metadata."""

    @beartype
    def _format(
        name: str, value: str, data: Value, _modifiers: frozenset[enum.Enum], /
    ) -> str:
        """Format a COBOL variable declaration."""
        return _apply_variable_declaration(
            name=name,
            value=value,
            data=data,
            datetime_as_int=datetime_as_int,
        )

    return _format


@beartype
def _format_variable_assignment(name: str, value: str, data: Value, /) -> str:
    """Format a COBOL PROCEDURE DIVISION assignment statement.

    Scalars use a ``MOVE … TO …`` statement; complex group items use
    ``INITIALIZE`` (which resets alphanumeric sub-items to SPACES and
    numeric sub-items to ZEROS).
    """
    cobol_name = _to_cobol_name(python_name=name)
    stripped = value.strip("\n")
    if isinstance(data, (list, dict, set)):
        return f"INITIALIZE {cobol_name}."
    scalar = stripped.strip()
    return f"MOVE {scalar} TO {cobol_name}."


# Names of the two file regions a ``json_type=CJSON`` payload carries.
# COBOL forces declarations and statements into different divisions, but
# ``format_variable_declaration`` returns a single string, so the two
# halves travel joined as :class:`FileSection` regions (see
# :func:`encode_file_sections`); :meth:`Cobol.wrap_in_file` /
# :meth:`Cobol.wrap_combined_in_file` split them back out, and
# :attr:`~literalizer.LiteralizeResult.sections` exposes them to callers
# composing their own program.
_CJSON_WORKING_STORAGE_SECTION = "WORKING-STORAGE"
_CJSON_PROCEDURE_SECTION = "PROCEDURE"

_CJSON_CALL_ARG_MSG = (
    "COBOL json_type=CJSON builds each value as a multi-statement cJSON "
    "node tree, and COBOL has no inline call-expression form to pass one "
    "as a CALL argument"
)


@beartype
@dataclasses.dataclass(frozen=True, kw_only=True)
class _CobolStringLiteral:
    """A COBOL alphanumeric literal expression and its byte length.

    :attr:`tokens` are the parts that follow ``VALUE`` (quoted runs and
    ``X"NN"`` hex bytes, joined with ``&``); :attr:`size` is the byte
    count a ``PIC X(size)`` clause must reserve to hold them.
    """

    tokens: tuple[str, ...]
    size: int


# A byte in this inclusive range is a printable ASCII character that
# can sit inside a quoted COBOL literal run; anything else (control
# bytes, the trailing bytes of a multi-byte UTF-8 character) is spliced
# in as an ``X"NN"`` hex literal instead.
_ASCII_PRINTABLE_MIN = 0x20
_ASCII_PRINTABLE_MAX = 0x7E
# A double quote inside a quoted run is escaped by doubling it.
_ASCII_DOUBLE_QUOTE = 0x22


@beartype
def _cobol_null_terminated_literal(text: str, /) -> _CobolStringLiteral:
    """Return a null-terminated COBOL literal expression for *text*.

    cJSON's ``cJSON_CreateString`` / ``cJSON_AddItemToObject`` take a C
    ``const char *``, so every string and object key must be a
    null-terminated buffer.  COBOL alphanumeric literals have no escape
    sequences and cannot span lines, so non-printable bytes (and the
    trailing ``X"00"`` terminator) are spliced in as ``X"NN"`` hex
    literals joined with ``&``; printable ASCII stays a readable quoted
    run, with an embedded double quote doubled per COBOL's own escaping.
    The string is encoded as UTF-8 so multi-byte characters survive.
    """
    data = text.encode(encoding="utf-8")
    tokens: list[str] = []
    run = ""
    for byte in data:
        if _ASCII_PRINTABLE_MIN <= byte <= _ASCII_PRINTABLE_MAX:
            effective_value = '""'
            if byte != _ASCII_DOUBLE_QUOTE:
                effective_value = chr(byte)
            run += effective_value
            if len(run) >= _COBOL_LITERAL_RUN_LENGTH:
                tokens.append(f'"{run}"')
                run = ""
            continue
        if run != "":
            tokens.append(f'"{run}"')
            run = ""
        tokens.append(f'X"{byte:02X}"')
    if run != "":
        tokens.append(f'"{run}"')
    tokens.append('X"00"')
    return _CobolStringLiteral(tokens=tuple(tokens), size=len(data) + 1)


# A child is composed into its parent with ``cJSON_AddItemTo*``, which
# returns a ``cJSON_bool`` (1 on success).  A CALL return that is not
# captured lands in GnuCOBOL's ``RETURN-CODE`` special register, which
# ``STOP RUN`` then propagates as the process exit status, so a
# container build would exit non-zero; capturing the status into a
# throwaway item keeps ``RETURN-CODE`` at zero.  The item is named after
# the build's node *prefix* (``N-STATUS`` / ``M-STATUS``) and declared by
# the build itself, so each build stays self-contained: the combined
# declaration+assignment form gets two distinct items instead of sharing
# (and so duplicating) one declaration.
_CJSON_STATUS_PIC = "PIC S9(9) COMP-5"


@beartype
@dataclasses.dataclass(frozen=True, kw_only=True)
class _CobolCJsonBuild:
    """The two-division build of one cJSON node tree.

    :attr:`ws_lines` are the WORKING-STORAGE entries (one ``USAGE
    POINTER`` per node plus the literal items its constructor reads),
    :attr:`proc_lines` the PROCEDURE DIVISION ``CALL`` statements that
    build and compose the nodes, and :attr:`root` the data name of the
    outermost node.  A build is self-contained: ``ws_lines`` already
    includes its own ``{prefix}-STATUS`` capture item when any
    ``cJSON_AddItemTo*`` CALL needs it.
    """

    ws_lines: tuple[str, ...]
    proc_lines: tuple[str, ...]
    root: str


@beartype
@dataclasses.dataclass(frozen=True, kw_only=True)
class _CobolScalarNode:
    """A leaf cJSON node's optional value item and its create CALL.

    :attr:`value_line` is the WORKING-STORAGE item the constructor reads
    (``None`` for ``cJSON_CreateNull``, which takes no argument);
    :attr:`create_call` is the ``cJSON_Create*`` statement that binds the
    node pointer.
    """

    value_line: str | None
    create_call: str


@beartype
def _cobol_cjson_scalar_node(
    name: str,
    node: JsonValue,
    /,
    *,
    format_integer: Callable[[int], str],
    format_float: Callable[[float], str],
) -> _CobolScalarNode:
    """Return the value item and create CALL for a leaf *node*.

    cJSON has no integer constructor, so a number (``int`` or ``float``)
    is stored in a ``COMP-2`` (C ``double``) item and passed ``BY
    VALUE``; *format_integer* supplies the literal (and raises for a
    value beyond COBOL's widest integer, matching the default record
    mode).  A boolean becomes a 0/1 ``COMP-5`` int and a string a
    null-terminated ``PIC X`` buffer.
    """
    create = (
        'CALL "cJSON_Create{verb}" USING {passing} {name}-V RETURNING {name}.'
    )
    match node:
        case bool():
            effective_value_line = 0
            if node:
                effective_value_line = 1
            return _CobolScalarNode(
                value_line=(
                    f"01 {name}-V PIC S9(9) COMP-5 "
                    f"VALUE {effective_value_line}."
                ),
                create_call=create.format(
                    verb="Bool", passing="BY VALUE", name=name
                ),
            )
        case int():
            return _CobolScalarNode(
                value_line=(
                    f"01 {name}-V USAGE COMP-2 VALUE {format_integer(node)}."
                ),
                create_call=create.format(
                    verb="Number", passing="BY VALUE", name=name
                ),
            )
        case float():
            return _CobolScalarNode(
                value_line=(
                    f"01 {name}-V USAGE COMP-2 VALUE {format_float(node)}."
                ),
                create_call=create.format(
                    verb="Number", passing="BY VALUE", name=name
                ),
            )
        case str():
            literal = _cobol_null_terminated_literal(node)
            return _CobolScalarNode(
                value_line=_cobol_value_entry(
                    prefix=f"01 {name}-V PIC X({literal.size})",
                    tokens=literal.tokens,
                ),
                create_call=create.format(
                    verb="String", passing="BY REFERENCE", name=name
                ),
            )
        case _:
            return _CobolScalarNode(
                value_line=None,
                create_call=f'CALL "cJSON_CreateNull" RETURNING {name}.',
            )


@beartype
def _cobol_cjson_build(
    jsonable: JsonValue,
    /,
    *,
    prefix: str,
    format_integer: Callable[[int], str],
    format_float: Callable[[float], str],
) -> _CobolCJsonBuild:
    """Walk a JSON-able tree and return its COBOL cJSON build.

    Each node is bound to its own ``{prefix}{n}`` ``USAGE POINTER`` data
    item, created with the matching ``cJSON_Create*`` CALL, and composed
    into its parent with ``cJSON_AddItemToObject`` /
    ``cJSON_AddItemToArray`` in a following statement.  Nodes are numbered
    in pre-order, so the document root is always ``{prefix}0``.  A
    distinct *prefix* keeps the declaration and assignment builds of the
    combined form from defining the same data name twice.

    cJSON has no integer constructor, so a number is stored in a
    ``COMP-2`` (C ``double``) item and passed ``BY VALUE``; *format_integer*
    supplies the literal (and raises for a value beyond COBOL's widest
    integer, matching the default record mode).
    """
    ws_lines: list[str] = []
    proc_lines: list[str] = []
    counter = 0
    status_item = f"{prefix}-STATUS"
    uses_status = False

    @beartype
    def _emit(node: JsonValue, /) -> str:
        """Emit the build entries for *node*; return its data name."""
        nonlocal counter, uses_status
        name = f"{prefix}{counter}"
        counter += 1
        ws_lines.append(f"01 {name} USAGE POINTER.")
        match node:
            case dict():
                proc_lines.append(
                    f'CALL "cJSON_CreateObject" RETURNING {name}.'
                )
                for key, child_value in node.items():
                    child = _emit(child_value)
                    uses_status = True
                    key_literal = _cobol_null_terminated_literal(
                        str(object=key)
                    )
                    ws_lines.append(
                        _cobol_value_entry(
                            prefix=(f"01 {child}-K PIC X({key_literal.size})"),
                            tokens=key_literal.tokens,
                        )
                    )
                    proc_lines.append(
                        'CALL "cJSON_AddItemToObject" USING BY VALUE '
                        f"{name} BY REFERENCE {child}-K BY VALUE {child} "
                        f"RETURNING {status_item}."
                    )
            case list():
                proc_lines.append(
                    f'CALL "cJSON_CreateArray" RETURNING {name}.'
                )
                for item in node:
                    child = _emit(item)
                    uses_status = True
                    proc_lines.append(
                        'CALL "cJSON_AddItemToArray" USING BY VALUE '
                        f"{name} BY VALUE {child} "
                        f"RETURNING {status_item}."
                    )
            case _:
                scalar = _cobol_cjson_scalar_node(
                    name,
                    node,
                    format_integer=format_integer,
                    format_float=format_float,
                )
                if scalar.value_line is not None:
                    ws_lines.append(scalar.value_line)
                proc_lines.append(scalar.create_call)
        return name

    root = _emit(jsonable)
    if uses_status:
        ws_lines.append(f"01 {status_item} {_CJSON_STATUS_PIC}.")
    return _CobolCJsonBuild(
        ws_lines=tuple(ws_lines),
        proc_lines=tuple(proc_lines),
        root=root,
    )


@beartype
def _render_cjson_payload(
    *,
    ws_lines: tuple[str, ...],
    proc_lines: tuple[str, ...],
) -> str:
    """Join a cJSON build's two halves as encoded file-section regions."""
    return encode_file_sections(
        (
            FileSection(
                name=_CJSON_WORKING_STORAGE_SECTION,
                content="\n".join(ws_lines),
            ),
            FileSection(
                name=_CJSON_PROCEDURE_SECTION,
                content="\n".join(proc_lines),
            ),
        )
    )


@beartype
@dataclasses.dataclass(frozen=True, kw_only=True)
class _CobolCJsonSections:
    """The WORKING-STORAGE and PROCEDURE halves of a split payload."""

    working_storage: str
    procedure: str


@beartype
def _split_cjson_payload(payload: str, /) -> _CobolCJsonSections:
    """Split a :func:`_render_cjson_payload` string into its regions."""
    by_name = {
        section.name: section.content
        for section in decode_file_sections(payload)
    }
    return _CobolCJsonSections(
        working_storage=by_name[_CJSON_WORKING_STORAGE_SECTION],
        procedure=by_name[_CJSON_PROCEDURE_SECTION],
    )


# Work around https://github.com/astral-sh/ty/issues/4573.
if TYPE_CHECKING:
    _BytesEnumMember = enum.member[Callable[[bytes], str]]
else:
    _BytesEnumMember = enum.member


@beartype
@dataclasses.dataclass(frozen=True, kw_only=True)
class Cobol(metaclass=LanguageCls):
    """GnuCOBOL free-format language specification.

    Data is represented as COBOL WORKING-STORAGE SECTION level items:
    scalars become elementary data items with VALUE clauses, and
    sequences / dicts become group items with 05-level sub-items.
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
    contextual_call_target_identifiers: ClassVar[frozenset[str]] = frozenset(
        {"before"}
    )
    call_parameter_shadowing = CallParameterShadowing.ALLOWED
    reserved_call_target_keywords_case_sensitive = True
    module_name_must_start_uppercase = False
    max_variable_identifier_length: ClassVar[int | None] = 63
    call_stub_result: ClassVar[CallStubResult | None] = None
    call_literal_syntax: ClassVar[None] = None
    call_target_name_syntax: ClassVar[NewVariableNameSyntax | None] = None
    supports_multiline_dict_layout = True
    pools_map_integer_width = True

    new_variable_name_syntax: ClassVar[NewVariableNameSyntax] = (
        NewVariableNameSyntax.ASCII_KEBAB_LETTER_BOUNDED
    )

    #: :attr:`~literalizer.FileSection.name` of the declarations region a
    #: ``json_type=CJSON`` ``wrap_in_file=False`` result exposes through
    #: :attr:`~literalizer.LiteralizeResult.sections`; its content belongs
    #: in a program's WORKING-STORAGE SECTION.
    CJSON_WORKING_STORAGE_SECTION: ClassVar[str] = (
        _CJSON_WORKING_STORAGE_SECTION
    )
    #: :attr:`~literalizer.FileSection.name` of the statements region a
    #: ``json_type=CJSON`` ``wrap_in_file=False`` result exposes; its
    #: content belongs in a program's PROCEDURE DIVISION.
    CJSON_PROCEDURE_SECTION: ClassVar[str] = _CJSON_PROCEDURE_SECTION

    format_integer_widened = no_format_integer_widened
    format_integer_beyond_i64 = no_format_integer_beyond_i64
    format_constructor_target: ClassVar["staticmethod[[str], str]"] = (
        staticmethod(identity_constructor_target)
    )
    format_call_variable_declaration = default_format_call_variable_declaration
    format_call_variable_assignment = default_format_call_variable_assignment
    sequence_binding_declarations = default_sequence_binding_declarations
    format_call_binding_body_preamble = no_call_binding_body_preamble
    format_call_binding_file_pragmas = no_call_binding_file_pragmas

    leading_preamble = no_leading_preamble
    extension = ".cob"
    pygments_name = "cobol"
    stringifies_nested_collections = False
    supports_special_floats = False
    supports_variable_names = True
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
    # A COBOL stub takes its arguments positionally and writes
    # no parameter names, so a name reserved as a data name
    # cannot collide with anything in the file (issue #4771).
    declares_call_parameter_names = False
    reserved_variable_identifiers_case_sensitive: bool = False
    reserved_variable_identifiers: frozenset[str] = frozenset(
        {
            "accept",
            "add",
            "all",
            "alter",
            "before",
            "call",
            "cancel",
            "close",
            "comp",
            "comp-2",
            "comp-5",
            "compute",
            "continue",
            "copy",
            "count",
            "data",
            "date",
            "day",
            "delete",
            "display",
            "divide",
            "division",
            "else",
            "end",
            "end-if",
            "end-perform",
            "evaluate",
            "exec",
            "exit",
            "filler",
            "first",
            "from",
            "function",
            "giving",
            "goback",
            "high-value",
            "high-values",
            "identification",
            "if",
            "initialize",
            "inspect",
            "key",
            "last",
            "length",
            "low-value",
            "low-values",
            "move",
            "multiply",
            "next",
            "not",
            "null",
            "number",
            "object",
            "occurs",
            "open",
            "perform",
            "pic",
            "picture",
            "pointer",
            "procedure",
            "program",
            "program-id",
            "quote",
            "quotes",
            "read",
            "redefines",
            "return",
            "returning",
            "rewrite",
            "run",
            "search",
            "section",
            "self",
            "set",
            "size",
            "sort",
            "space",
            "spaces",
            "start",
            "stop",
            "string",
            "subtract",
            "test",
            "then",
            "times",
            "time",
            "to",
            "transform",
            "type",
            "usage",
            "use",
            "using",
            "value",
            "when",
            "working-storage",
            "write",
            "zero",
            "zeroes",
            "zeros",
        }
    )
    allows_empty_call_parens = True
    supports_dotted_call_stub = False
    dotted_call_stub_indexes_colliding_helpers = False
    call_returns_expression = False
    supports_json_call_result_binding = False
    supports_zero_parameter_calls = False
    max_call_parameters = NO_CALL_PARAMETER_LIMIT
    supports_inline_multiline_dict_args = False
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
    language_id: ClassVar[str] = "cobol"
    variant_metadata: ClassVar[VariantMetadata] = VariantMetadata(
        round_trip_capabilities=frozenset(),
        modifier_sequence_format_overrides={},
        string_literals_escape_null_byte=False,
        supports_ref_elements_in_tuple_strategy=False,
    )
    supports_record_struct_name_prefix = False
    supports_record_shape_names = False
    record_shape_names_emit_declarations = False
    supports_non_string_dict_keys = False
    checks_raw_control_dict_keys_separately = True

    class DateFormats(DateFormatEnum):
        """Date format options for Cobol."""

        ISO = DateFormatConfig(
            formatter=format_date_iso, type_produced=str, preamble_lines=()
        )

    class DatetimeFormats(DatetimeFormatEnum):
        """Datetime format options for Cobol."""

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
        """Sequence type options for COBOL."""

        SEQUENCE = SequenceFormatConfig(
            length_is_part_of_type=False,
            sequence_open=fixed_open(open_str=""),
            close="",
            supports_heterogeneity=True,
            single_element_trailing_comma=False,
            single_element_template=None,
            supports_trailing_comma=True,
            empty_sequence=_COBOL_EMPTY_LITERAL,
            preamble_lines=(),
            format_entry=passthrough_sequence_entry,
            typed_opener_fallback=None,
            uses_typed_literal_for_scalars=False,
            requires_uniform_record_shapes=False,
            declared_type=None,
            narrowed_empty_form=None,
        )

    class SetFormats(enum.Enum):
        """Set type options for COBOL."""

        SET = SetFormatConfig(
            set_open=fixed_open(open_str=""),
            close="",
            empty_set=_COBOL_EMPTY_LITERAL,
            preamble_lines=(),
            set_opener_template="",
            supports_heterogeneity=True,
            supports_trailing_comma=True,
        )

    class CommentFormats(enum.Enum):
        """Comment style options."""

        STAR_ANGLE = CommentConfig(
            prefix="*>",
            suffix="",
        )

    class DeclarationStyles(enum.Enum):
        """Declaration style options."""

        TYPED = DeclarationStyleConfig(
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
        positive_infinity="9.99E99",
        negative_infinity="-9.99E99",
        nan="0.0",
    ):
        """Float format options."""

        REPR = enum.member(value=format_float_repr)
        SCIENTIFIC = enum.member(value=format_float_scientific)
        FIXED = enum.member(value=_format_cobol_float_fixed)

    class IntegerFormats(enum.Enum):
        """Integer format options."""

        DECIMAL = enum.auto()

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
        """Cobol call style options."""

        POSITIONAL = CommandCallStyle(arg_separator=" ")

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

    class JsonTypes(JsonType):
        """JSON value type options for COBOL."""

        CJSON = "cJSON"
        """The ``cJSON`` library's ``cJSON *`` dynamic JSON value, built
        through GnuCOBOL's C ``CALL`` interface.

        The document is rendered as a tree of ``cJSON_Create*`` CALLs
        composed with ``cJSON_AddItemTo*`` rather than a WORKING-STORAGE
        record, so arbitrary string keys, JSON booleans, real numbers,
        heterogeneous arrays, and the empty string are all faithful.
        """

        @property
        @override
        def string_literals_escape_null_byte(self) -> bool:
            """Return whether this JSON type faithfully encodes null
            bytes.
            """
            return self is self.CJSON

    json_types = JsonTypes

    class BoolFormats(enum.Enum):
        """Empty: this language has no alternative boolean formats."""

    bool_formats = BoolFormats

    class VersionFormats(enum.Enum):
        """Version options for COBOL."""

        V2002 = enum.auto()

    version_formats = VersionFormats

    modifier_combinations: ClassVar[tuple[ModifierCombination, ...]] = ()
    identifier_cases: ClassVar[tuple[IdentifierCase, ...]] = (
        IdentifierCase.UPPER_SNAKE,
    )
    supported_ref_cases: ClassVar[frozenset[IdentifierCase]] = ALL_REF_CASES

    def validate_spec_for_data(self, data: Value, /) -> None:
        """Reject empty strings outside the faithful JSON
        representation backed by the C library.

        The C library has limits of its own: its numbers are stored as
        a ``double`` and printed to 15 significant digits, and its
        strings end at the first null byte (issues #4469, #4512 and
        #4539).
        """
        if self._json_type_active:
            reject_cjson_unrepresentable(data=data, language_name="Cobol")
        has_empty_string = _data_has_empty_string_value(data=data)
        if not self._json_type_active and has_empty_string:
            raise UnrepresentableStringError(
                language_name="COBOL",
                character_name="an empty string",
            )
        control = _first_cobol_unrepresentable_control(data=data)
        if not self._json_type_active and control is not None:
            raise UnrepresentableStringError(
                language_name="COBOL",
                character_name=control,
            )
        placeholder = _first_cobol_placeholder(data=data)
        if self._json_type_active or placeholder is None:
            return
        if placeholder == "an empty mapping":
            raise UnrepresentableEmptyDictError
        msg = f"Plain COBOL cannot distinguish {placeholder} from spaces."
        raise UnrepresentableInputError(msg)

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def validate_call_arg(self) -> Callable[[Value], None]:
        """Return call-argument validation for this language.

        A call argument is emitted as an alphanumeric literal like any
        other value, so it carries the same control-character limits;
        ``validate_spec_for_data`` covers only the ``literalize`` path
        (issue #4513).  Under ``json_type=CJSON`` it goes into the
        same tree a declared value does, so it faces the limits of
        the C library instead (issue #4469).
        """
        if self._json_type_active:
            return _reject_cjson_call_arg
        return _reject_cobol_control_call_arg

    wrap_calls_with_declarations = default_wrap_calls_with_declarations

    _PROGRAM_PREFIX: ClassVar[str] = (
        "IDENTIFICATION DIVISION.\n"
        "PROGRAM-ID. CHECK.\n"
        "DATA DIVISION.\n"
        "WORKING-STORAGE SECTION.\n"
    )
    _PROGRAM_SUFFIX: ClassVar[str] = "PROCEDURE DIVISION.\n    STOP RUN."

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def _program_prefix(self) -> str:
        """Name the wrapper without changing its data sections."""
        return self._PROGRAM_PREFIX.replace(
            "PROGRAM-ID. CHECK.", f"PROGRAM-ID. {self.program_name}."
        )

    def wrap_in_file(
        self,
        *,
        content: str,
        context: FileWrapperContext,
    ) -> str:
        """Wrap a COBOL variable declaration or call block in a program.

        In variable-declaration mode (*variable_name* is non-empty),
        *content* goes in the DATA DIVISION and *body_preamble* is
        prepended before it.  In call mode (*variable_name* is empty),
        *content* holds PROCEDURE DIVISION statements and *body_preamble*
        holds nested-program stubs that follow ``STOP RUN.``.

        Under ``json_type=CJSON`` *content* is a two-region payload (see
        :func:`_render_cjson_payload`): its WORKING-STORAGE half supplies
        the node pointers and literal items and its PROCEDURE half the
        ``CALL`` statements that build the tree.
        """
        variable_name = context.variable_name
        body_preamble = context.body_preamble
        if len(decode_file_sections(content)) > 0:
            sections = _split_cjson_payload(content)
            indented = textwrap.indent(
                text=sections.procedure,
                prefix=self.indent,
            )
            return (
                self._program_prefix
                + f"{sections.working_storage}\n"
                + "PROCEDURE DIVISION.\n"
                + f"{indented}\n"
                + f"{self.indent}STOP RUN."
            )
        if variable_name != "":
            content = prepend_body_preamble(
                content=content,
                body_preamble=body_preamble,
            )
            return (
                self._program_prefix + f"{content}\n" + Cobol._PROGRAM_SUFFIX
            )
        indented = textwrap.indent(text=content, prefix=self.indent)
        stubs = "\n".join(body_preamble)
        program_name = _cobol_wrapper_program_name(
            program_ids=context.call_stub_names,
            base_name=self.program_name,
        )
        program_prefix = Cobol._PROGRAM_PREFIX.replace(
            "PROGRAM-ID. CHECK.", f"PROGRAM-ID. {program_name}."
        )
        return (
            program_prefix
            + "PROCEDURE DIVISION.\n"
            + f"{indented}\n"
            + f"{self.indent}STOP RUN.\n"
            + f"{stubs}\n"
            + f"END PROGRAM {program_name}."
        )

    def wrap_combined_in_file(
        self,
        *,
        declaration: str,
        assignment: str,
        context: FileWrapperContext,
    ) -> str:
        """Wrap COBOL declaration and assignment in a complete program.

        Under ``json_type=CJSON`` both *declaration* and *assignment* are
        two-region payloads: their WORKING-STORAGE halves merge into one
        DATA DIVISION (the declaration already declares the binding
        pointer; the assignment build only adds its ``M`` nodes) and their
        PROCEDURE halves run one after the other.  The file-section
        markers in *declaration* are the reliable discriminator, so this
        stays a :func:`staticmethod`.
        """
        body_preamble = context.body_preamble
        if len(decode_file_sections(declaration)) > 0:
            decl_sections = _split_cjson_payload(declaration)
            assign_sections = _split_cjson_payload(assignment)
            working_storage = (
                f"{decl_sections.working_storage}\n"
                f"{assign_sections.working_storage}"
            )
            procedure = textwrap.indent(
                text=(
                    f"{decl_sections.procedure}\n{assign_sections.procedure}"
                ),
                prefix="    ",
            )
            return (
                self._program_prefix
                + f"{working_storage}\n"
                + "PROCEDURE DIVISION.\n"
                + f"{procedure}\n"
                + "    STOP RUN."
            )
        declaration = prepend_body_preamble(
            content=declaration,
            body_preamble=body_preamble,
        )
        return (
            self._program_prefix
            + f"{declaration}\n"
            + "PROCEDURE DIVISION.\n"
            + f"    {assignment}\n"
            + "    STOP RUN."
        )

    date_format: DateFormats = DateFormats.ISO
    datetime_format: DatetimeFormats = DatetimeFormats.ISO
    bytes_format: BytesFormats = BytesFormats.HEX
    sequence_format: SequenceFormats = SequenceFormats.SEQUENCE
    set_format: SetFormats = SetFormats.SET
    variable_type_hints: VariableTypeHints = VariableTypeHints.NEVER
    comment_format: CommentFormats = CommentFormats.STAR_ANGLE
    declaration_style: DeclarationStyles = DeclarationStyles.TYPED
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
    heterogeneous_strategy: HeterogeneousStrategies = (
        HeterogeneousStrategies.ERROR
    )
    # Keep in sync with the ``GNUCOBOL_VERSION`` pin in the
    # ``lint-cobol`` job of ``.github/workflows/lint.yml``; the pinned
    # GnuCOBOL must support COBOL ``>=`` this ``V2002`` default.
    language_version: VersionFormats = VersionFormats.V2002
    json_type: JsonTypes | None = None
    indent: str = "    "
    #: COBOL identifier used for the enclosing program in wrapped output.
    program_name: str = "CHECK"

    def __post_init__(self) -> None:
        """Require a program identifier that can be emitted verbatim."""
        if not self.new_variable_name_syntax.accepts(
            name=self.program_name
        ) or is_reserved_identifier(
            case_sensitive=self.reserved_variable_identifiers_case_sensitive,
            name=self.program_name,
            reserved_identifiers=self.reserved_variable_identifiers,
        ):
            msg = "COBOL program_name must be a non-reserved COBOL identifier"
            raise IncompatibleFormatsError(msg)

    null_literal: ClassVar[str] = "SPACES"
    true_literal: ClassVar[str] = "1"
    false_literal: ClassVar[str] = "0"
    indent_closing_delimiter: ClassVar[bool] = False
    element_separator: ClassVar[str] = "\n"
    skip_null_dict_values: ClassVar[bool] = False
    supports_scalar_before_comments: ClassVar[bool] = False
    supports_scalar_inline_comments: ClassVar[bool] = False
    statement_terminator: ClassVar[str] = ""
    static_preamble: ClassVar[Sequence[str]] = ()
    static_body_preamble: ClassVar[Sequence[str]] = ()
    special_float_preamble: ClassVar[tuple[str, ...]] = ()
    call_style: CallStyles = CallStyles.POSITIONAL

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_string(self) -> Callable[[str], str]:
        """Format a string value as a quoted literal.

        Plain COBOL string literals have no escape for an embedded null
        byte and a raw null byte terminates the literal, so such values
        are rejected.  Under ``json_type=CJSON`` the value tree is
        discarded and each string is rebuilt as a null-terminated
        ``cJSON`` node (which can splice a null byte as an ``X"00"``
        fragment), so no rejection applies there.
        """
        if self._json_type_active:
            return _format_string_cobol
        return reject_nul_string_formatter(
            _format_string_cobol,
            language_name="COBOL",
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_integer(self) -> Callable[[int], str]:
        """Format an int value as a literal."""
        return make_overflow_fallback_formatter(
            base=str,
            fallback=raise_for_unrepresentable_int(language_name="Cobol"),
            min_value=_COBOL_PIC_S9_18_MIN,
            max_value=_COBOL_PIC_S9_18_MAX,
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_sequence_entry(self) -> Callable[[Value, str], str]:
        """Format a sequence entry."""
        return partial(
            _format_cobol_sequence_entry,
            datetime_as_int=(self.datetime_format.value.type_produced is int),
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_set_entry(self) -> Callable[[Value, str], str]:
        """Format a set entry."""
        return self.format_sequence_entry

    assignment_declares_binding = requires_declared_binding
    reference_assignment_declares_binding = assignment_declares_binding
    call_assignment_declares_binding = False

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_variable_assignment(self) -> Callable[[str, str, Value], str]:
        """Format an assignment to an existing variable.

        Under ``json_type=CJSON`` the value is rebuilt as a fresh
        ``cJSON`` node tree (a distinct ``M`` node prefix keeps the combined
        declaration+assignment form from defining a data name twice) and
        the existing pointer is reset to its root.
        """
        if self._json_type_active:
            format_integer = self.format_integer
            format_float = self.format_float

            @beartype
            def _format_cjson_assign(
                name: str, _value: str, data: Value, /
            ) -> str:
                """Build a cJSON node tree and reset the binding
                pointer.
                """
                build = _cobol_cjson_build(
                    to_jsonable(data=data),
                    prefix="M",
                    format_integer=format_integer,
                    format_float=format_float,
                )
                cobol_name = _to_cobol_name(python_name=name)
                return _render_cjson_payload(
                    ws_lines=build.ws_lines,
                    proc_lines=(
                        *build.proc_lines,
                        f"SET {cobol_name} TO {build.root}.",
                    ),
                )

            return _format_cjson_assign
        return _format_variable_assignment

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_ordered_map_entry(self) -> Callable[[str, Value, str], str]:
        """Format one ordered-map entry."""
        return partial(
            _format_cobol_dict_entry,
            datetime_as_int=(self.datetime_format.value.type_produced is int),
        )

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
    def call_style_config(self) -> CallStyle:
        """Configuration for the chosen call style."""
        return self.call_style.value

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_call_stub(
        self,
    ) -> Callable[
        [Sequence[str], Sequence[str], StubReturn, Sequence[Value]],
        tuple[RenderedCallStub, ...],
    ]:
        """Return nested-program stub declarations for a call
        expression.
        """
        return partial(_cobol_call_stub, indent=self.indent)

    format_call_preamble_stub = default_format_call_stub

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_call_target(self) -> Callable[[Sequence[str]], str]:
        """Return the quoted COBOL program name and USING keyword."""
        return _cobol_call_target

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_call_arg(self) -> Callable[[Value, str], str]:
        """Prepend ``BY CONTENT`` to each COBOL CALL argument.

        Under ``json_type=CJSON`` a value is a multi-statement ``cJSON``
        node tree, and COBOL has no inline call-expression form to pass one
        as
        a CALL argument, so call binding is rejected (the case is skipped,
        no golden emitted).
        """
        if self._json_type_active:

            @beartype
            def _reject_cjson_call_arg(
                _value: Value,
                _formatted: str,
                /,
            ) -> str:
                """Reject a cJSON call argument."""
                raise CallArgNotSupportedError(
                    language_name="COBOL",
                    reason=_CJSON_CALL_ARG_MSG,
                )

            return _reject_cjson_call_arg
        return _cobol_format_call_arg

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_call_statement(self) -> Callable[[str], str]:
        """Wrap a call expression as a complete COBOL CALL statement."""
        return _cobol_call_statement

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_call_ref_identifier(
        self,
    ) -> Callable[[str, Value | None], str]:
        """Raise for any ``{"$ref": "name"}`` identifier.

        COBOL DATA DIVISION VALUE clauses only accept literals, not
        identifier references, so refs are not supported.
        """

        @beartype
        def _raise_for_cobol_ref(name: str, _value: Value | None, /) -> str:
            """Raise ``CallArgNotSupportedError`` unconditionally."""
            raise CallArgNotSupportedError(
                language_name="COBOL",
                reason=(
                    "COBOL DATA DIVISION VALUE clauses only accept "
                    f"literals, not identifier references (got {name!r})"
                ),
            )

        return _raise_for_cobol_ref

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
        return dataclasses.replace(
            self.sequence_format.value,
            narrowed_empty_form=None,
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
    def dict_format_config(self) -> DictFormatConfig:
        """Configuration for dict formatting."""
        config_cls: type[DictFormatConfig] = _CobolDictFormatConfig
        if self._json_type_active:
            config_cls = DictFormatConfig
        return config_cls(
            dict_open=fixed_open(open_str=""),
            close="",
            format_entry=partial(
                _format_cobol_dict_entry,
                datetime_as_int=(
                    self.datetime_format.value.type_produced is int
                ),
            ),
            empty_dict=_COBOL_EMPTY_LITERAL,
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
        return reject_special_floats(
            formatter=self.float_format,
            language_name="COBOL",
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
        config_cls: type[OrderedMapFormatConfig] = _CobolOrderedMapFormatConfig
        if self._json_type_active:
            config_cls = OrderedMapFormatConfig
        return config_cls(
            ordered_map_open=fixed_open(open_str=""),
            close="",
            preamble_lines=(),
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def supports_collection_comments(self) -> bool:
        """Whether a comment can sit inside the rendered value.

        ``cJSON_Parse`` is handed one JSON document, and JSON has no
        comments, so a comment written inside
        it would be text the parser refuses.  The comments go
        before the declaration instead (issue #4546).
        """
        return not self._json_type_active

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def _json_type_active(self) -> bool:
        """Return whether COBOL renders via cJSON's ``cJSON *`` type."""
        return self.json_type is not None

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_variable_declaration(
        self,
    ) -> Callable[[str, str, Value, frozenset[enum.Enum]], str]:
        """Callable that formats a new variable declaration.

        Under ``json_type=CJSON`` the rendered record value is discarded:
        the data is built as a ``cJSON`` node tree (WORKING-STORAGE
        pointer items plus PROCEDURE DIVISION ``CALL`` statements, joined
        as encoded file-section regions) and the binding pointer is set to
        its root.
        """
        if self._json_type_active:
            format_integer = self.format_integer
            format_float = self.format_float

            @beartype
            def _format_cjson_decl(
                name: str,
                _value: str,
                data: Value,
                _modifiers: frozenset[enum.Enum],
                /,
            ) -> str:
                """Build a cJSON node tree and declare its root
                pointer.
                """
                build = _cobol_cjson_build(
                    to_jsonable(data=data),
                    prefix="N",
                    format_integer=format_integer,
                    format_float=format_float,
                )
                cobol_name = _to_cobol_name(python_name=name)
                return _render_cjson_payload(
                    ws_lines=(
                        *build.ws_lines,
                        f"01 {cobol_name} USAGE POINTER.",
                    ),
                    proc_lines=(
                        *build.proc_lines,
                        f"SET {cobol_name} TO {build.root}.",
                    ),
                )

            return _format_cjson_decl
        if self.datetime_format.value.type_produced is int:
            return _build_variable_declaration(datetime_as_int=True)
        return _format_variable_declaration

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def scalar_preamble(self) -> dict[type[object], tuple[str, ...]]:
        """Per-instance scalar preamble (COBOL needs none)."""
        return {}

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def scalar_body_preamble(self) -> dict[type[object], tuple[str, ...]]:
        """Per-instance scalar body preamble (COBOL needs none)."""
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
