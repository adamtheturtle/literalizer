"""Ada language specification."""

import dataclasses
import datetime as dt
import enum
import math
import re
import sys
import textwrap
from collections.abc import Callable, Sequence
from functools import cached_property, partial
from typing import TYPE_CHECKING, ClassVar

from beartype import beartype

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
    make_overflow_fallback_formatter,
    raise_for_unrepresentable_int,
)
from literalizer._formatters.format_strings import format_string_concat_control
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
    KeywordCallStyle,
    LanguageCls,
    ModifierCombination,
    NewVariableNameSyntax,
    OrderedMapFormatConfig,
    RenderedStatement,
    SequenceFormatConfig,
    SetFormatConfig,
    StubReturn,
    TrailingCommaConfig,
    VariantMetadata,
    default_call_data_dependent_preamble,
    default_consumable_ref_value_inhibits_consuming_form,
    default_format_call_arg_ref_identifier,
    default_format_call_arg_ref_identifier_consumable,
    default_format_call_ref_identifier,
    default_format_call_statement,
    default_format_call_stub,
    default_sequence_binding_declarations,
    default_type_hint_collection_preamble_lines,
    default_validate_call_arg,
    empty_scalar_preamble,
    identity_constructor_target,
    no_call_binding_body_preamble,
    no_call_binding_file_pragmas,
    no_data_preamble,
    no_format_integer_beyond_i64,
    no_format_integer_widened,
    no_leading_preamble,
    prepend_body_preamble,
    reject_empty_dicts,
    requires_declared_binding,
)
from literalizer._types import Value
from literalizer.exceptions import UnsupportedCallShapeError

_ADA_EMPTY_LITERAL = "AList'[]"
_C0_CONTROL_LIMIT = 32
_DELETE_CODE_POINT = 127

# Work around https://github.com/astral-sh/ty/issues/4573.
if TYPE_CHECKING:
    _BytesEnumMember = enum.member[Callable[[bytes], str]]
else:
    _BytesEnumMember = enum.member

_ADA_FLOAT_SPECIAL_DECLS = {
    "pos_inf": "Pos_Inf : constant Long_Float := 1.0 / Zero;",
    "neg_inf": "Neg_Inf : constant Long_Float := -1.0 / Zero;",
    "nan": "NaN : constant Long_Float := Zero / Zero;",
}


@beartype
def _ada_special_float_kinds(*, data: Value) -> frozenset[str]:
    """Return which IEEE-special float kinds appear anywhere in *data*.

    Walks lists, dicts, and sets so a nested ``float('inf')`` is still
    detected.  The returned set uses the tags ``pos_inf``, ``neg_inf``,
    and ``nan`` so :meth:`Ada.compute_body_preamble` only emits the
    constants it actually needs.
    """
    kinds: set[str] = set()
    stack: list[Value] = [data]
    while len(stack) > 0:
        item = stack.pop()
        match item:
            case bool():
                continue
            case float() if math.isnan(item):
                kinds.add("nan")
            case float() if math.isinf(item):
                effective_value = "neg_inf"
                if item > 0:
                    effective_value = "pos_inf"
                kinds.add(effective_value)
            case list() | set():
                stack.extend(item)
            case dict():
                stack.extend(item.values())
            case _:
                continue
    return frozenset(kinds)


@beartype
def _ada_narrowed_empty_form(_siblings: Sequence[list[Value]], /) -> str:
    """Ada's structured empty literal beside typed siblings.

    ``A_Stub.A_Val`` carries the Ada 2022 ``Aggregate`` aspect, so an
    empty container aggregate is written as ``AList'[]`` — the bracket
    form distinguishes container aggregates from array aggregates.
    """
    return _ADA_EMPTY_LITERAL


@beartype
def _format_ada_entry(
    *, original: Value, formatted: str, datetime_as_int: bool
) -> str:
    """Wrap a formatted entry in the appropriate Ada ``A_Val`` constructor."""
    match original:
        case bool():
            return formatted
        case dt.datetime():
            tag = "AStr"
            if datetime_as_int:
                tag = "AInt"
            return f"{tag} ({formatted})"
        case int():
            return f"AInt ({formatted})"
        case float():
            return f"AFloat ({formatted})"
        case str() | bytes() | dt.date() | dt.time():
            return f"AStr ({formatted})"
        case _:
            return formatted


@beartype
def _build_ada_entry_formatter(
    *, datetime_as_int: bool
) -> Callable[[Value, str], str]:
    """Build an entry formatter from datetime output metadata."""

    @beartype
    def _format(original: Value, formatted: str, /) -> str:
        """Wrap one Ada value."""
        return _format_ada_entry(
            original=original,
            formatted=formatted,
            datetime_as_int=datetime_as_int,
        )

    return _format


@beartype
def _build_ada_variable_declaration(
    *, format_entry: Callable[[Value, str], str]
) -> Callable[[str, str, Value, frozenset[enum.Enum]], str]:
    """Build an Ada object declaration formatter."""

    @beartype
    def _format(
        name: str, value: str, data: Value, _modifiers: frozenset[enum.Enum], /
    ) -> str:
        """Wrap and declare one Ada value."""
        wrapped = format_entry(data, value)
        return f"{name} : A_Val := {wrapped};"

    return _format


@beartype
def _build_ada_variable_assignment(
    *, format_entry: Callable[[Value, str], str]
) -> Callable[[str, str, Value], str]:
    """Build an Ada assignment formatter."""

    @beartype
    def _format(name: str, value: str, data: Value, /) -> str:
        """Wrap and assign one Ada value."""
        wrapped = format_entry(data, value)
        return f"{name} := {wrapped};"

    return _format


_format_ada_entry_iso = _build_ada_entry_formatter(datetime_as_int=False)


@beartype
def _format_ada_call_declaration(
    name: str, value: str, _data: Value, _modifiers: frozenset[enum.Enum], /
) -> str:
    """Format an Ada object declaration binding a call result.

    A literal binding wraps the right-hand side in the ``A_Val``
    constructor chosen from the parsed literal's runtime type
    (``AInt``/``AFloat``/``AStr``/...).  That is wrong for a call, whose
    return type is opaque to the renderer and whose result is not an
    ``A_Val`` projection of a known scalar.

    Ada has no type inference for object declarations, so the binding
    still needs an explicit declared type.  No caller-supplied
    return-type hint is required: every generated Ada call stub returns
    ``A_Val`` (see :func:`_ada_call_stub`), so the call result's static
    type is always ``A_Val`` -- exactly the type a literal binding
    already declares.  The only call-vs-literal difference is dropping
    the value-wrapping ``A_Val`` constructor, so the call result is
    bound directly with a plain ``A_Val`` declaration.

    Example: ``"my_data"`` and ``"Make_Widget (AInt (42))"`` →
    ``"my_data : A_Val := Make_Widget (AInt (42));"``
    """
    return f"{name} : A_Val := {value};"


@beartype
def _format_ada_call_assignment(name: str, value: str, _data: Value, /) -> str:
    """Format an Ada assignment binding a call result.

    The call-expression counterpart of
    :func:`_format_ada_call_declaration`; the variable is already
    declared ``A_Val``, so the call result is assigned directly with no
    ``A_Val`` constructor wrapping.

    Example: ``"my_data"`` and ``"Make_Widget (AInt (42))"`` →
    ``"my_data := Make_Widget (AInt (42));"``
    """
    return f"{name} := {value};"


@beartype
def _ada_discard_call_result(call: str, /, *, indent: str) -> str:
    """Evaluate a function result once in a local declaration block."""
    return "\n".join(
        (
            "declare",
            f"{indent}Discarded_Value : constant A_Val := {call};",
            f"{indent}pragma Unreferenced (Discarded_Value);",
            "begin",
            f"{indent}null;",
            "end",
        )
    )


@beartype
def _ada_call_stub(
    parts: Sequence[str],
    params: Sequence[str],
    stub_return: StubReturn,
    _args: Sequence[Value],
    /,
) -> tuple[str, ...]:
    """Return Ada stub declarations for a call expression.

    Stubs go in the declarative section of the enclosing procedure.
    Only the innermost name is used: ``app.client.fetch`` produces the
    same stub as ``fetch``, so that the call site can use a simple
    ``Fetch(...)`` rather than Ada prefix notation (which requires
    package-scope declarations).
    """
    method_ada = parts[-1].title()
    param_list = "; ".join(f"{p.strip('_').title()} : A_Val" for p in params)

    match stub_return, bool(param_list):
        case StubReturn.VOID, True:
            stub = (
                f"procedure {method_ada} ({param_list})"
                f" is begin null; end {method_ada};"
            )
        case StubReturn.VOID, False:
            stub = f"procedure {method_ada} is begin null; end {method_ada};"
        case _, True:
            stub = (
                f"function {method_ada} ({param_list}) return A_Val"
                f" is (ANull);"
            )
        case _:
            stub = f"function {method_ada} return A_Val is (ANull);"
    return (stub,)


@beartype
def _ada_call_target(parts: Sequence[str], /) -> str:
    """Return the title-cased method name for an Ada call expression.

    Ada primitive operations (needed for prefix notation) must be in a
    package spec, not a procedure body.  Using the plain method name
    avoids prefix notation and produces a stub that GNAT can compile.
    """
    return parts[-1].title()


@beartype
@dataclasses.dataclass(frozen=True, kw_only=True)
class Ada(metaclass=LanguageCls):
    """Ada language specification.

    Wrapped Ada output depends on the companion ``A_Stub`` package that
    defines ``A_Val`` and its constructors.  Copy ``scripts/a_stub.ads`` and
    ``scripts/a_stub.adb`` beside the generated ``.adb`` file before compiling
    it.  The package requires Ada 2022 aggregate support.
    """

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
    new_variable_name_syntax = (
        NewVariableNameSyntax.ASCII_SEPARATING_UNDERSCORE
    )
    max_variable_identifier_length: ClassVar[int | None] = None
    call_stub_result: ClassVar[CallStubResult | None] = None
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

    module_name: str = "Check"

    leading_preamble = no_leading_preamble
    extension = ".adb"
    pygments_name = "ada"
    stringifies_nested_collections = False
    supports_special_floats = True
    supports_variable_names = True
    supports_no_variable_wrap_in_file = False
    wraps_data_dependent_preamble_in_body = False
    dict_supports_heterogeneous_values = True
    supports_local_binding_documents = False
    supports_stateful_free_call_consumers = False
    supports_stateful_receiver_result_checks = False
    supports_native_invocations = False
    supports_dotted_calls = True
    allows_empty_call_parens = False
    has_free_function_calls = True
    declares_call_parameter_names = True
    reserved_variable_identifiers_case_sensitive: bool = False
    reserved_variable_identifiers: frozenset[str] = frozenset(
        {
            "abort",
            "abs",
            "abstract",
            "accept",
            "access",
            "aliased",
            "all",
            "and",
            "array",
            "at",
            "begin",
            "body",
            "case",
            "constant",
            "declare",
            "delay",
            "delta",
            "digits",
            "do",
            "else",
            "elsif",
            "end",
            "entry",
            "exception",
            "exit",
            "for",
            "function",
            "generic",
            "goto",
            "if",
            "in",
            "interface",
            "is",
            "limited",
            "loop",
            "mod",
            "new",
            "not",
            "null",
            "of",
            "or",
            "others",
            "out",
            "overriding",
            "package",
            "parallel",
            "pragma",
            "private",
            "procedure",
            "protected",
            "raise",
            "range",
            "record",
            "rem",
            "renames",
            "requeue",
            "return",
            "reverse",
            "select",
            "separate",
            "some",
            "subtype",
            "synchronized",
            "tagged",
            "task",
            "terminate",
            "then",
            "type",
            "until",
            "use",
            "when",
            "while",
            "with",
            "xor",
        }
    )
    reserved_identifiers: ClassVar[frozenset[str]] = (
        reserved_variable_identifiers
    )
    supports_dotted_call_stub = False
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
    supports_multiline_string_literals = False
    supports_empty_sibling_sequence_type_hints = True
    supports_typed_dict_open = False
    language_id: ClassVar[str] = "ada"
    variant_metadata: ClassVar[VariantMetadata] = VariantMetadata(
        round_trip_capabilities=frozenset(),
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
        """Date format options for Ada."""

        ISO = DateFormatConfig(
            formatter=format_date_iso, type_produced=str, preamble_lines=()
        )

    class DatetimeFormats(DatetimeFormatEnum):
        """Datetime format options for Ada."""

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
        """Sequence type options for Ada."""

        LIST = SequenceFormatConfig(
            length_is_part_of_type=False,
            sequence_open=fixed_open(open_str="AList'["),
            close="]",
            supports_heterogeneity=True,
            single_element_trailing_comma=False,
            single_element_template=None,
            supports_trailing_comma=True,
            empty_sequence=_ADA_EMPTY_LITERAL,
            preamble_lines=(),
            format_entry=passthrough_sequence_entry,
            typed_opener_fallback=None,
            uses_typed_literal_for_scalars=False,
            requires_uniform_record_shapes=False,
            declared_type=None,
            narrowed_empty_form=None,
        )

    class SetFormats(enum.Enum):
        """Set type options for Ada."""

        SET = SetFormatConfig(
            set_open=fixed_open(open_str="ASet'["),
            close="]",
            empty_set="ASet'[]",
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

    class DeclarationStyles(enum.Enum):
        """Declaration style options."""

        DECLARE = DeclarationStyleConfig(
            formatter=_build_ada_variable_declaration(
                format_entry=_format_ada_entry_iso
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
        positive_infinity="Pos_Inf",
        negative_infinity="Neg_Inf",
        nan="NaN",
    ):
        """Float format options."""

        REPR = enum.member(value=format_float_repr)
        SCIENTIFIC = enum.member(value=format_float_scientific)
        FIXED = enum.member(value=format_float_fixed)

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
        """Ada call style options."""

        KEYWORD = KeywordCallStyle(separator=" => ")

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
        """Version options for Ada."""

        ADA_2022 = enum.auto()

    version_formats = VersionFormats

    module_name_case: ClassVar[IdentifierCase] = IdentifierCase.PASCAL

    modifier_combinations: ClassVar[tuple[ModifierCombination, ...]] = ()
    identifier_cases: ClassVar[tuple[IdentifierCase, ...]] = (
        IdentifierCase.SNAKE,
        IdentifierCase.UPPER_SNAKE,
    )
    supported_ref_cases: ClassVar[frozenset[IdentifierCase]] = (
        NON_KEBAB_REF_CASES
    )

    @staticmethod
    def validate_spec_for_data(data: Value, /) -> None:
        """Reject inputs containing an empty mapping on Ada.

        The Ada runtime stub renders empty container aggregates
        (``AList'[]``, ``AMap'[]``) by sharing a single ``Aggregate``
        aspect on the unified ``A_Val`` private type, so an empty
        mapping and an empty sequence collapse to the same value at
        run time and the mapping/sequence distinction is lost on
        round-trip.  Reject the empty mapping at literalize time
        rather than emit a literal that silently degrades.
        """
        reject_empty_dicts(data=data, language_name="Ada")

    validate_call_arg = default_validate_call_arg

    format_call_statement = default_format_call_statement

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_identity_transformed_call_statement(
        self,
    ) -> Callable[[str], str]:
        """Evaluate an unchanged transformed function and discard its
        value.
        """
        return partial(_ada_discard_call_result, indent=self.indent)

    def wrap_calls_with_declarations(
        self,
        *,
        declarations: tuple[str, ...],
        calls: str,
        context: FileWrapperContext,
    ) -> str:
        """Wrap Ada call stubs and variable declarations alongside calls.

        Stubs and variable declarations go in the declarative section;
        call expressions go in the executable section.
        """
        body_preamble = context.body_preamble
        object_declarations: list[str] = []
        statements: list[str] = []
        for fragment in declarations:
            if isinstance(fragment, RenderedStatement):
                statements.append(fragment)
            elif len(statements) > 0:
                raise UnsupportedCallShapeError(
                    language_name="Ada",
                    reason=(
                        "a declaration after an executable assignment "
                        "requires a nested declarative region"
                    ),
                )
            else:
                object_declarations.append(fragment)
        return self.wrap_in_file(
            content="\n".join((*statements, calls)),
            context=dataclasses.replace(
                context,
                variable_name="",
                body_preamble=(*body_preamble, *object_declarations),
            ),
        )

    def wrap_in_file(
        self,
        *,
        content: str,
        context: FileWrapperContext,
    ) -> str:
        """Wrap an Ada object declaration or call block inside a procedure.

        The returned compilation unit imports the companion ``A_Stub``
        package shipped as ``scripts/a_stub.ads`` and ``scripts/a_stub.adb``;
        those two files must be present beside the generated source.

        When *variable_name* is non-empty (variable declaration mode),
        *body_preamble* and *content* go in the declarative section and
        the executable section contains only ``null;``.  When
        *variable_name* is empty (call mode), *body_preamble* (stubs)
        goes in the declarative section and *content* (calls) goes in
        the executable section.
        """
        variable_name = context.variable_name
        body_preamble = context.body_preamble
        if variable_name != "":
            content = prepend_body_preamble(
                content=content,
                body_preamble=body_preamble,
            )
            indented = textwrap.indent(text=content, prefix=self.indent)
            return (
                "with A_Stub; use A_Stub;\n"
                f"procedure {self.module_name} is\n{indented}\n"
                f"begin\n{self.indent}null;\nend {self.module_name};"
            )
        calls_indented = textwrap.indent(text=content, prefix=self.indent)
        decl_section = textwrap.indent(
            text="\n".join(body_preamble), prefix=self.indent
        )
        return "\n".join(
            part
            for part in [
                "with A_Stub; use A_Stub;",
                f"procedure {self.module_name} is",
                decl_section,
                "begin",
                calls_indented,
                f"end {self.module_name};",
            ]
            if part != ""
        )

    def wrap_combined_in_file(
        self,
        *,
        declaration: str,
        assignment: str,
        context: FileWrapperContext,
    ) -> str:
        """Wrap Ada declaration + assignment in a single procedure.

        Earlier revisions wrapped each form in its own nested
        ``Check_Declaration`` / ``Check_Assignment`` procedure, but the
        assignment then referenced ``my_data`` from a sibling scope and
        only compiled because the lint job did syntax-only checking.
        Putting both in one procedure keeps the variable in scope so
        the fixture compiles and runs end-to-end.
        """
        body_preamble = context.body_preamble
        declaration = prepend_body_preamble(
            content=declaration,
            body_preamble=body_preamble,
        )
        decl_indented = textwrap.indent(text=declaration, prefix=self.indent)
        assign_indented = textwrap.indent(text=assignment, prefix=self.indent)
        return (
            "with A_Stub; use A_Stub;\n"
            f"procedure {self.module_name} is\n"
            f"{decl_indented}\n"
            "begin\n"
            f"{assign_indented}\n"
            f"end {self.module_name};"
        )

    date_format: DateFormats = DateFormats.ISO
    datetime_format: DatetimeFormats = DatetimeFormats.ISO
    bytes_format: BytesFormats = BytesFormats.HEX
    sequence_format: SequenceFormats = SequenceFormats.LIST
    set_format: SetFormats = SetFormats.SET
    variable_type_hints: VariableTypeHints = VariableTypeHints.NEVER
    comment_format: CommentFormats = CommentFormats.DOUBLE_DASH
    declaration_style: DeclarationStyles = DeclarationStyles.DECLARE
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
    call_style: CallStyles = CallStyles.KEYWORD
    # Keep in sync with the `-gnat2022` flag passed to the Ada linter in
    # `scripts/check_ada_syntax.py` and `scripts/run_ada.py`.
    language_version: VersionFormats = VersionFormats.ADA_2022
    indent: str = "    "

    null_literal: ClassVar[str] = "ANull"
    true_literal: ClassVar[str] = "ABool (True)"
    false_literal: ClassVar[str] = "ABool (False)"
    indent_closing_delimiter: ClassVar[bool] = False
    element_separator: ClassVar[str] = ", "
    skip_null_dict_values: ClassVar[bool] = False
    supports_collection_comments: ClassVar[bool] = True
    supports_scalar_before_comments: ClassVar[bool] = True
    supports_scalar_inline_comments: ClassVar[bool] = False
    statement_terminator: ClassVar[str] = ";"
    static_preamble: ClassVar[Sequence[str]] = ()
    static_body_preamble: ClassVar[Sequence[str]] = ()
    special_float_preamble: ClassVar[tuple[str, ...]] = ()

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_integer(self) -> Callable[[int], str]:
        """Format an int value as a literal."""
        return make_overflow_fallback_formatter(
            base=str,
            fallback=raise_for_unrepresentable_int(language_name="Ada"),
            min_value=I64_MIN,
            max_value=I64_MAX,
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def _entry_formatter(self) -> Callable[[Value, str], str]:
        """Entry formatter built from datetime output metadata."""
        return _build_ada_entry_formatter(
            datetime_as_int=self.datetime_format.value.type_produced is int
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_sequence_entry(self) -> Callable[[Value, str], str]:
        """Format a sequence entry."""
        return self._entry_formatter

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_set_entry(self) -> Callable[[Value, str], str]:
        """Format a set entry."""
        return self._entry_formatter

    assignment_declares_binding = requires_declared_binding
    reference_assignment_declares_binding = assignment_declares_binding
    call_assignment_declares_binding = False

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_variable_assignment(self) -> Callable[[str, str, Value], str]:
        """Format an assignment to an existing variable."""
        return _build_ada_variable_assignment(
            format_entry=self._entry_formatter
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_call_variable_declaration(
        self,
    ) -> Callable[[str, str, Value, frozenset[enum.Enum]], str]:
        """Callable that formats a declaration binding a call result.

        Unlike :attr:`format_variable_declaration`, the call result is
        opaque (it is whatever the ``A_Val``-returning call stub
        returns), so the call result is bound directly with a plain
        ``A_Val`` declaration and no ``A_Val`` constructor wrapping.
        """
        return _format_ada_call_declaration

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_call_variable_assignment(
        self,
    ) -> Callable[[str, str, Value], str]:
        """Callable that formats an assignment binding a call result.

        The call-expression counterpart of
        :attr:`format_call_variable_declaration`; the ``A_Val``
        constructor wrapping is dropped since the call already yields an
        ``A_Val``.
        """
        return _format_ada_call_assignment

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
        tuple[str, ...],
    ]:
        """Return stub declarations for a call expression."""
        return _ada_call_stub

    format_call_class_scope_stub = default_format_call_stub

    format_call_preamble_stub = default_format_call_stub

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_call_target(self) -> Callable[[Sequence[str]], str]:
        """Rewrite a dotted call target into the language's call
        syntax.
        """
        return _ada_call_target

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_call_arg(self) -> Callable[[Value, str], str]:
        """Wrap a call argument in the appropriate A_Val constructor."""
        return self._entry_formatter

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
        return dataclasses.replace(
            self.sequence_format.value,
            narrowed_empty_form=_ada_narrowed_empty_form,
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
        return DictFormatConfig(
            dict_open=fixed_open(open_str="AMap'["),
            close="]",
            format_entry=dict_entry_with_template(
                template="AEntry ({key}, {value})",
                format_value=self._entry_formatter,
            ),
            empty_dict="AMap'[]",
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
    def format_string(self) -> Callable[[str], str]:
        """Callable that formats a string value as a quoted literal.

        Ada distinguishes ``String`` from ``Character``, so a literal
        consisting solely of ``Character'Val(N)`` would not satisfy the
        ``AStr (S : String)`` constructor.  Prepend an empty string in
        that case so the ``&`` operator widens the result to ``String``.
        """
        inner = format_string_concat_control(
            quote_char='"',
            quote_escape='""',
            control_char_template="Character'Val({})",
            concat_operator=" & ",
            escape_delete_and_c1=True,
        )

        @beartype
        def _format(value: str, /) -> str:
            """Widen a bare ``Character'Val(N)`` result to ``String``."""
            formatted = inner(value)
            if len(value) == 1 and (
                ord(value) < _C0_CONTROL_LIMIT
                or ord(value) == _DELETE_CODE_POINT
            ):
                return f'"" & {formatted}'
            return formatted

        return _format

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_float(self) -> Callable[[float], str]:
        """Callable that formats a float value as a literal."""

        @beartype
        def _format(value: float, /) -> str:
            """Parse subnormal values without compile-time underflow
            warnings.
            """
            formatted = self.float_format(value)
            if 0 < abs(value) < sys.float_info.min:
                return f'Long_Float\'Value("{formatted}")'
            return formatted

        return _format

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
            ordered_map_open=fixed_open(open_str="AMap'["),
            close="]",
            preamble_lines=(),
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_ordered_map_entry(self) -> Callable[[str, Value, str], str]:
        """Callable that formats one ordered-map entry."""
        return dict_entry_with_template(
            template="AEntry ({key}, {value})",
            format_value=self._entry_formatter,
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def format_variable_declaration(
        self,
    ) -> Callable[[str, str, Value, frozenset[enum.Enum]], str]:
        """Callable that formats a new variable declaration."""
        return _build_ada_variable_declaration(
            format_entry=self._entry_formatter
        )

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def scalar_preamble(self) -> dict[type[object], tuple[str, ...]]:
        """Per-instance scalar preamble (Ada needs none)."""
        return {}

    scalar_body_preamble: ClassVar[
        cached_property[dict[type[object], tuple[str, ...]]]
    ] = cached_property(func=empty_scalar_preamble)

    @cached_property
    @beartype  # pyrefly: ignore[partially-unknown-type]  # https://github.com/pyrefly-org/pyrefly/issues/5853
    def compute_body_preamble(
        self,
    ) -> Callable[[frozenset[type[object]], Value], tuple[str, ...]]:
        """Emit local IEEE-special constants when needed.

        Ada has no portable inline literal for ``+Inf``, ``-Inf`` or
        ``NaN``: GNAT statically rejects ``1.0 / 0.0`` with
        ``static expression fails Constraint_Check``.  When the data
        contains one of these IEEE specials, declare matching local
        constants in the enclosing procedure's declarative part using
        a volatile zero denominator so GNAT cannot constant-fold the
        division, and suppress ``Division_Check`` so the IEEE result
        propagates instead of raising ``Constraint_Error`` at runtime.
        """

        @beartype
        def _compute(
            types: frozenset[type[object]],
            data: Value,
            /,
        ) -> tuple[str, ...]:
            """Build the IEEE-special constant declarations for *data*."""
            del types
            kinds = _ada_special_float_kinds(data=data)
            if len(kinds) == 0:
                return ()
            return (
                "pragma Suppress (Division_Check);",
                "Zero : Long_Float := 0.0;",
                "pragma Volatile (Zero);",
                *(_ADA_FLOAT_SPECIAL_DECLS[kind] for kind in sorted(kinds)),
            )

        return _compute
