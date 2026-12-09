"""Elixir language specification."""

import dataclasses
import datetime as dt
import enum
import re
import textwrap
from collections import Counter
from collections.abc import Callable, Sequence
from functools import cached_property
from types import MappingProxyType
from typing import TYPE_CHECKING, ClassVar

from beartype import beartype

from literalizer._formatters.collection_openers import (
    fixed_open,
)
from literalizer._formatters.format_dates import (
    date_iso_formatter,
    format_date_iso,
    format_datetime_epoch,
    format_datetime_iso,
    format_time_iso,
)
from literalizer._formatters.format_entries import (
    braced_dict_entry,
    dict_entry_with_separator,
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
    reject_special_floats,
)
from literalizer._formatters.format_integers import (
    format_integer_binary,
    format_integer_hex,
    format_integer_octal,
    format_integer_underscore,
)
from literalizer._formatters.format_strings import (
    bidi_escape_replacements,
    make_backslash_string_formatter,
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
    OrderedMapFormatConfig,
    PositionalCallStyle,
    RoundTripCapability,
    SequenceFormatConfig,
    SetFormatConfig,
    StubReturn,
    TrailingCommaConfig,
    VariantMetadata,
    WrapCombinedInFile,
    body_preamble_from_scalars,
    declares_binding,
    default_call_data_dependent_preamble,
    default_consumable_ref_value_inhibits_consuming_form,
    default_format_call_arg_ref_identifier,
    default_format_call_arg_ref_identifier_consumable,
    default_format_call_ref_identifier,
    default_format_call_statement,
    default_format_call_target,
    default_format_call_variable_assignment,
    default_format_call_variable_declaration,
    default_sequence_binding_declarations,
    default_type_hint_collection_preamble_lines,
    default_validate_call_arg,
    default_wrap_calls_with_declarations,
    identity_call_arg,
    no_call_binding_body_preamble,
    no_call_binding_file_pragmas,
    no_data_preamble,
    no_format_integer_beyond_i64,
    no_format_integer_widened,
    no_leading_preamble,
    no_validate_spec_for_data,
    prepend_body_preamble,
    unsupported_wrap_combined_in_file_static,
)
from literalizer._types import Value

# Prevent Elixir from interpreting ``#{…}`` as string interpolation.
_format_string = make_backslash_string_formatter(
    quote_char='"',
    extra_replacements=[
        ("#{", "\\#{"),
        ("\0", "\\0"),
        ("\x85", "\\u0085"),
        ("\u2028", "\\u2028"),
        ("\u2029", "\\u2029"),
        *bidi_escape_replacements(template="\\u{:04X}").items(),
    ],
)


@beartype
def _format_constructor_target(class_name: str, /) -> str:
    """Return an Elixir zero-argument constructor call target.

    A capitalized bare name is an alias rather than a function, so the
    constructor is spelled as a remote call on it (issue #3914).
    """
    return f"{class_name}.new"


# ``staticmethod`` over the ``beartype``-wrapped function directly is
# not assignable to the declared ``ClassVar`` under every type checker,
# so bind it through an explicitly typed name first, as Crystal does.
_constructor_target: Callable[[str], str] = _format_constructor_target


@beartype
def _format_datetime_elixir(value: dt.datetime, /) -> str:
    """Format a datetime as an Elixir sigil.

    Uses ``~U`` for timezone-aware datetimes (converted to UTC, since
    the ``~U`` sigil only accepts UTC offsets) and ``~N`` for naive ones.
    """
    if value.tzinfo is not None:
        utc_value = value.astimezone(tz=dt.UTC)
        iso = utc_value.isoformat()
        # Elixir sigil syntax uses a space separator instead of T.
        iso = iso.replace("T", " ")
        return f"~U[{iso}]"
    iso = value.isoformat()
    iso = iso.replace("T", " ")
    return f"~N[{iso}]"


@beartype
def _elixir_param(*, name: str) -> str:
    """Return *name* prefixed with ``_`` unless it already starts with one."""
    if name.startswith("_"):
        return name
    return f"_{name}"


@beartype
def _elixir_params(*, params: Sequence[str]) -> tuple[str, ...]:
    """Return distinct ignored-variable names for stub parameters."""
    ignored = tuple(_elixir_param(name=param) for param in params)
    counts = Counter(ignored)
    collected_entries: list[str] = []
    for entry_index, entry_name in enumerate(iterable=ignored):
        effective_entry_name = entry_name
        if counts[effective_entry_name] > 1:
            effective_entry_name = f"{entry_name}_{entry_index}"
        collected_entries.append(effective_entry_name)
    return tuple(collected_entries)


@beartype
def _elixir_call_stub(
    parts: Sequence[str],
    _params: Sequence[str],
    _stub_return: StubReturn,
    _args: Sequence[Value],
    /,
) -> tuple[str, ...]:
    """Return the function-body alias for a dotted Elixir call."""
    if len(parts) == 1:
        return ()
    root = parts[0]
    # `Playlist = PlaylistType_` matches against an alias rather than
    # binding a variable, and fails at run time with a MatchError, so an
    # alias root is named by its stub module and needs no binding.
    if root[:1].isupper():
        return ()
    fields = parts[1:-1]
    if len(fields) == 0:
        return (f"{root} = {_elixir_root_module(root)}",)
    # Intermediate dot access is map field access; only the leaf is a module.
    value = fields[-1].capitalize() + "Type_"
    for field in reversed(fields):
        value = f"%{{{field}: {value}}}"
    return (f"{root} = {value}",)


@beartype
def _elixir_call_member_stub(
    parts: Sequence[str],
    params: Sequence[str],
    _stub_return: StubReturn,
    _args: Sequence[Value],
    /,
) -> tuple[str, ...]:
    """Return module-member stubs for a simple Elixir call."""
    if len(parts) != 1:
        return ()
    param_list = ", ".join(_elixir_params(params=params))
    return (f"def {parts[0]}({param_list}), do: nil",)


@beartype
def _elixir_root_module(root: str, /) -> str:
    """Return the module a dotted call's leading component resolves to.

    A capitalized root is already an alias, so the stub takes that name
    and the call reaches it directly.  A lowercase root is a variable,
    which is bound to a separately named stub module instead (a module
    name cannot be lowercase).
    """
    if root[:1].isupper():
        return root
    return root.capitalize() + "Type_"


@beartype
def _elixir_call_preamble_stub(
    parts: Sequence[str],
    params: Sequence[str],
    _stub_return: StubReturn,
    _args: Sequence[Value],
    /,
) -> tuple[str, ...]:
    """Return file-scope Elixir module stubs for dotted call *parts*.

    For simple (non-dotted) names nothing is needed at preamble scope.
    For dotted names the leaf module provides the method. Intermediate
    fields are maps.
    """
    if len(parts) == 1:
        return ()
    root = parts[0]
    method = parts[-1]
    fields = list(parts[1:-1])
    param_list = ", ".join(_elixir_params(params=params))
    if len(fields) == 0:
        root_module = _elixir_root_module(root)
        sig = f"{method}({param_list}), do: nil"
        stub = f"defmodule {root_module} do\n  def {sig}\nend"
        return (stub,)
    lines: list[str] = []
    inner_module = fields[-1].capitalize() + "Type_"
    inner_sig = f"{method}({param_list}), do: nil"
    lines.append(f"defmodule {inner_module} do\n  def {inner_sig}\nend")
    return tuple(lines)


# Work around https://github.com/astral-sh/ty/issues/4573.
if TYPE_CHECKING:
    _BytesEnumMember = enum.member[Callable[[bytes], str]]
else:
    _BytesEnumMember = enum.member


@beartype
@dataclasses.dataclass(frozen=True, kw_only=True)
class Elixir(metaclass=LanguageCls):
    """Elixir language specification.

    Args:
        date_format: Which date format to use.

            * ``date_formats.ISO`` — ISO 8601 string literal,
              e.g. ``"2024-01-15"``.
            * ``date_formats.ELIXIR`` — Elixir ``~D`` sigil,
              e.g. ``~D[2024-01-15]``.

        datetime_format: Which datetime format to use.

            * ``datetime_formats.ISO`` — ISO 8601 string literal,
              e.g. ``"2024-01-15T12:30:00+00:00"``.
            * ``datetime_formats.ELIXIR`` — Elixir ``~U`` sigil for
              timezone-aware datetimes (e.g. ``~U[2024-01-15 12:30:00+00:00]``)
              or ``~N`` sigil for naive datetimes
              (e.g. ``~N[2024-01-15 12:30:00]``).

        sequence_format: Which Elixir sequence type to use.

            * ``sequence_formats.LIST`` — list literal,
              e.g. ``[1, 2, 3]``.
            * ``sequence_formats.TUPLE`` — tuple literal,
              e.g. ``{1, 2, 3}``.
    """

    @property
    def format_call_class_scope_stub(
        self,
    ) -> Callable[
        [Sequence[str], Sequence[str], StubReturn, Sequence[Value]],
        tuple[str, ...],
    ]:
        """Provide declarations at module-member scope."""
        return _elixir_call_member_stub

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
    max_variable_identifier_length: ClassVar[int | None] = None
    call_stub_result: ClassVar[CallStubResult | None] = None
    call_literal_syntax: ClassVar[None] = None
    call_target_name_syntax: ClassVar[NewVariableNameSyntax | None] = None
    supports_multiline_dict_layout = True
    pools_map_integer_width = True

    new_variable_name_syntax: ClassVar[NewVariableNameSyntax] = (
        NewVariableNameSyntax.LOWER_ASCII
    )

    format_integer_widened = no_format_integer_widened
    format_integer_beyond_i64 = no_format_integer_beyond_i64
    uses_data_keyword_for_algebraic_constructors = False
    accepts_type_name_call_target: ClassVar[bool] = False
    format_constructor_target: ClassVar["staticmethod[[str], str]"] = (
        staticmethod(_constructor_target)
    )
    format_call_variable_declaration = default_format_call_variable_declaration
    format_call_variable_assignment = default_format_call_variable_assignment
    sequence_binding_declarations = default_sequence_binding_declarations
    format_call_binding_body_preamble = no_call_binding_body_preamble
    format_call_binding_file_pragmas = no_call_binding_file_pragmas

    leading_preamble = no_leading_preamble
    extension = ".ex"
    pygments_name = "elixir"
    stringifies_nested_collections = False
    supports_special_floats = False
    supports_variable_names = True
    supports_no_variable_wrap_in_file = True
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
            # ``_`` is only meaningful inside a pattern, so the
            # generated file cannot read it back (issue #4510).
            "_",
            "__CALLER__",
            "__DIR__",
            "__ENV__",
            "__MODULE__",
            "__STACKTRACE__",
            "after",
            "alias",
            "and",
            "case",
            "catch",
            "cond",
            "def",
            "defdelegate",
            "defexception",
            "defimpl",
            "defmacro",
            "defmodule",
            "defp",
            "defprotocol",
            "defstruct",
            "do",
            "else",
            "end",
            "false",
            "fn",
            "for",
            "if",
            "import",
            "in",
            "nil",
            "not",
            "or",
            "rescue",
            "true",
            "try",
            "unless",
            "use",
            "when",
            "with",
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
    language_id: ClassVar[str] = "elixir"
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
    supports_non_string_dict_keys = True
    checks_raw_control_dict_keys_separately = False

    format_call_arg: ClassVar["staticmethod[[Value, str], str]"] = (
        staticmethod(
            identity_call_arg,
        )
    )
    """Callable that rewrites a formatted direct call argument."""

    class DateFormats(DateFormatEnum):
        """Date format options for Elixir."""

        ISO = DateFormatConfig(
            formatter=format_date_iso, type_produced=str, preamble_lines=()
        )
        ELIXIR = DateFormatConfig(
            formatter=date_iso_formatter(template="~D[{iso}]"),
            preamble_lines=(),
            type_produced=dt.date,
        )

    class DatetimeFormats(DatetimeFormatEnum):
        """Datetime format options for Elixir."""

        ISO = DatetimeFormatConfig(
            formatter=format_datetime_iso,
            type_produced=str,
            preamble_lines=(),
        )
        ELIXIR = DatetimeFormatConfig(
            formatter=_format_datetime_elixir,
            preamble_lines=(),
            type_produced=dt.datetime,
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
        """Sequence type options for Elixir."""

        LIST = SequenceFormatConfig(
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
            length_is_part_of_type=False,
            sequence_open=fixed_open(open_str="{"),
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

    class SetFormats(enum.Enum):
        """Set type options for Elixir."""

        MAP_SET = SetFormatConfig(
            set_open=fixed_open(open_str="MapSet.new(["),
            close="])",
            empty_set="MapSet.new()",
            preamble_lines=(),
            set_opener_template="",
            supports_heterogeneity=True,
            supports_trailing_comma=True,
        )

    class CommentFormats(enum.Enum):
        """Comment style options."""

        HASH = CommentConfig(
            prefix="#",
            suffix="",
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

    class EmptyDictKey(enum.Enum):
        """Empty dict key options."""

        ALLOW = enum.auto()

    class FloatFormats(
        FloatSpecialsMixin,
        enum.Enum,
        positive_infinity=":infinity",
        negative_infinity=":negative_infinity",
        nan=":nan",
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
        """Elixir call style options."""

        POSITIONAL = PositionalCallStyle(
            arg_separator=", ", parenthesize_each_arg=False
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

    class JsonTypes(JsonType):
        """Empty: this language has no JSON value-type variants."""

    json_types = JsonTypes

    class BoolFormats(enum.Enum):
        """Empty: this language has no alternative boolean formats."""

    bool_formats = BoolFormats

    class VersionFormats(enum.Enum):
        """Version options for Elixir."""

        V1_14 = enum.auto()

    version_formats = VersionFormats

    modifier_combinations: ClassVar[tuple[ModifierCombination, ...]] = ()
    identifier_cases: ClassVar[tuple[IdentifierCase, ...]] = (
        IdentifierCase.SNAKE,
        IdentifierCase.UPPER_SNAKE,
        IdentifierCase.PASCAL,
    )
    supported_ref_cases: ClassVar[frozenset[IdentifierCase]] = (
        NON_KEBAB_REF_CASES
    )

    validate_spec_for_data = no_validate_spec_for_data

    validate_call_arg = default_validate_call_arg

    format_call_statement = default_format_call_statement

    wrap_calls_with_declarations = default_wrap_calls_with_declarations

    @property
    def call_wrapper_entrypoint_name(self) -> str:
        """Return the generated complete-file entry-point name.

        The wrapper defines ``defmodule Check``, and a capitalized call
        root is stubbed as a module of that same name, so a root of
        ``Check`` would define the module twice and lose the stub.
        """
        return "Check"

    def wrap_in_file(
        self,
        *,
        content: str,
        context: FileWrapperContext,
    ) -> str:
        """Wrap an Elixir variable assignment in a module function.

        The context places module-member declarations before ``def x do``
        and body bindings inside that function.
        """
        variable_name = context.variable_name
        body_preamble = context.body_preamble
        if variable_name != "":
            content = prepend_body_preamble(
                content=content,
                body_preamble=body_preamble,
            )
            indented = textwrap.indent(text=content, prefix=self.indent)
            use_line = f"\n{self.indent}_ = {variable_name}"
            return (
                "defmodule Check do\n"
                f"  def x do\n{indented}{use_line}\n  end\nend"
            )
        module_defs = context.class_preamble
        body_assigns = body_preamble
        body = prepend_body_preamble(
            content=content, body_preamble=body_assigns
        )
        indented_body = textwrap.indent(text=body, prefix=self.indent)
        parts: list[str] = ["defmodule Check do"]
        parts.extend(f"  {stub}" for stub in module_defs)
        parts.append("  def x do")
        parts.append(indented_body)
        parts.append("  end")
        parts.append("end")
        return "\n".join(parts)

    def wrap_call_variable_in_file(
        self,
        *,
        content: str,
        context: FileWrapperContext,
    ) -> str:
        """Wrap a call-result variable binding in an Elixir module.

        The context keeps stub definitions at module-member scope while
        dotted-call root aliases and the result binding stay in ``def x do``.
        """
        variable_name = context.variable_name
        body_preamble = context.body_preamble
        module_defs = context.class_preamble
        body_assigns = body_preamble
        body = prepend_body_preamble(
            content=content, body_preamble=body_assigns
        )
        indented_body = textwrap.indent(text=body, prefix=self.indent)
        use_line = f"{self.indent}_ = {variable_name}"
        parts: list[str] = ["defmodule Check do"]
        parts.extend(f"  {stub}" for stub in module_defs)
        parts.append("  def x do")
        parts.append(indented_body)
        parts.append(use_line)
        parts.append("  end")
        parts.append("end")
        return "\n".join(parts)

    wrap_combined_in_file: ClassVar[WrapCombinedInFile] = (
        unsupported_wrap_combined_in_file_static
    )

    date_format: DateFormats = DateFormats.ELIXIR
    datetime_format: DatetimeFormats = DatetimeFormats.ISO
    bytes_format: BytesFormats = BytesFormats.HEX
    sequence_format: SequenceFormats = SequenceFormats.LIST
    set_format: SetFormats = SetFormats.MAP_SET
    variable_type_hints: VariableTypeHints = VariableTypeHints.NEVER
    comment_format: CommentFormats = CommentFormats.HASH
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
    trailing_comma: TrailingCommas = TrailingCommas.YES
    statement_terminator_style: StatementTerminatorStyles = (
        StatementTerminatorStyles.SEMICOLON
    )
    call_style: CallStyles = CallStyles.POSITIONAL
    heterogeneous_strategy: HeterogeneousStrategies = (
        HeterogeneousStrategies.ERROR
    )
    language_version: VersionFormats = VersionFormats.V1_14
    indent: str = "    "

    null_literal: ClassVar[str] = "nil"
    true_literal: ClassVar[str] = "true"
    false_literal: ClassVar[str] = "false"
    indent_closing_delimiter: ClassVar[bool] = False
    element_separator: ClassVar[str] = ", "
    skip_null_dict_values: ClassVar[bool] = False
    supports_collection_comments: ClassVar[bool] = True
    supports_scalar_before_comments: ClassVar[bool] = True
    supports_scalar_inline_comments: ClassVar[bool] = True
    statement_terminator: ClassVar[str] = ""
    static_preamble: ClassVar[Sequence[str]] = ()
    static_body_preamble: ClassVar[Sequence[str]] = ()
    special_float_preamble: ClassVar[tuple[str, ...]] = ()

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_string(self) -> Callable[[str], str]:
        """Format a string value as a quoted literal."""
        return _format_string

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
        return _elixir_call_stub

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_call_preamble_stub(
        self,
    ) -> Callable[
        [Sequence[str], Sequence[str], StubReturn, Sequence[Value]],
        tuple[str, ...],
    ]:
        """Return file-scope stubs for a call expression."""
        return _elixir_call_preamble_stub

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
    def call_style_config(self) -> CallStyle:
        """Return the call style configuration."""
        return self.call_style.value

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
        return DictFormatConfig(
            dict_open=fixed_open(open_str="%{"),
            close="}",
            format_entry=dict_entry_with_separator(
                separator=" => ",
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
        return reject_special_floats(
            formatter=self.float_format,
            language_name="Elixir",
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_integer(self) -> Callable[[int], str]:
        """Callable that formats an int value as a literal."""
        return self.integer_format.get_formatter(
            numeric_separator=self.numeric_separator,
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
            ordered_map_open=fixed_open(open_str="["),
            close="]",
            preamble_lines=(),
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_ordered_map_entry(self) -> Callable[[str, Value, str], str]:
        """Callable that formats one ordered-map entry."""
        return braced_dict_entry(format_value=passthrough_sequence_entry)

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_variable_declaration(
        self,
    ) -> Callable[[str, str, Value, frozenset[enum.Enum]], str]:
        """Callable that formats a new variable declaration."""
        return self.declaration_style.value.formatter

    assignment_declares_binding = declares_binding
    reference_assignment_declares_binding = assignment_declares_binding
    call_assignment_declares_binding = True

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_variable_assignment(
        self,
    ) -> Callable[[str, str, Value], str]:
        """Callable that formats an assignment to an existing variable."""
        return variable_formatter(template="{name} = {value}")

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def scalar_preamble(self) -> dict[type[object], tuple[str, ...]]:
        """Per-instance scalar preamble (Elixir needs none)."""
        return {}

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def scalar_body_preamble(self) -> dict[type[object], tuple[str, ...]]:
        """Per-instance scalar body preamble (Elixir needs none)."""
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
