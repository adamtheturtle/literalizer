"""Scope detection and orchestration for the ``TUPLE`` heterogeneous
strategy.

The ``TUPLE`` strategy renders a fixed-length heterogeneous scalar
array as a native fixed-size tuple instead of rejecting it.  This
module owns the language-agnostic scope boundary -- which lists in a
data tree are tuple-eligible -- and the orchestration that composes
``TUPLE`` with ``RECORD`` (a record field whose value is such an array
becomes a tuple-typed field).

A list is tuple-eligible when it is a dict value (a record field
value is a dict value) or the document root, every element is a
scalar, and the elements span at least two scalar type buckets
(length is therefore at least two).  Lists nested directly inside
another list -- and the equivalent sibling-list shape -- are out of
scope: they keep raising as before because they have no single
representable element type and no unambiguous tuple parent.  Lists
containing any non-scalar element are likewise out of scope.

:func:`collect_tuple_list_ids` returns the ``id(list)`` of every
tuple-eligible list so :func:`~literalizer._checks.check_data` can
carve them out of the heterogeneous-scalar checks and
:mod:`literalizer._literalize` can render them as tuples.  It is the
counterpart of
:func:`~literalizer._formatters.type_inference.collect_record_shapes`,
keyed on list ids rather than dict ids (a heterogeneous array is a
``list``, invisible to record-shape detection).

:func:`build_tuple_strategy` is the counterpart of
:func:`~literalizer._formatters.record_strategy.build_record_strategy`
for languages whose ``TUPLE`` strategy composes ``RECORD`` through the
shared record machinery: it wraps a :class:`RecordRenderer` so a
tuple-eligible record field is typed by a :class:`TupleRenderer`, adds
the tuple render hook, and validates each eligible array's length at
check time (raising :class:`TupleArityNotRepresentableError` for a
length the target language has no native tuple for, rather than
falling back to a homogeneous list).
"""

import dataclasses
from collections.abc import Callable, Hashable, Sequence

from beartype import beartype

from literalizer._checks import scalar_type_bucket
from literalizer._formatters.record_strategy import (
    RecordFieldType,
    RecordRenderer,
    RecordStrategy,
    build_record_strategy,
)
from literalizer._language import RenderedTupleLiteral
from literalizer._types import Value
from literalizer.exceptions import TupleArityNotRepresentableError


@beartype
def is_tuple_eligible(*, value: list[Value]) -> bool:
    """Return whether *value* is a tuple-eligible heterogeneous array.

    Eligible when every element is a scalar and the elements span at
    least two distinct scalar type buckets.  An empty list, a list
    with any non-scalar element, and a homogeneous list (one bucket)
    are all ineligible.

    This is the structural half of tuple-eligibility (the positional
    half -- a list must be a dict value or the document root -- is
    enforced by :func:`_collect_tuple_lists` and by the caller's
    position when a language's type inference reuses this predicate
    directly).
    """
    buckets: set[type[object]] = set()
    for element in value:
        bucket = scalar_type_bucket(value=element)
        if bucket is None:
            return False
        buckets.add(bucket)
    # ``> 1`` (rather than ``>= 2``) mirrors
    # ``literalizer._checks._all_scalars_heterogeneous`` and keeps the
    # "spans more than one scalar bucket" rule in one phrasing.
    return len(buckets) > 1


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class _TupleElementShape:
    """Types of elements in order for a native tuple."""

    element_types: tuple[str, ...]


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class _ListElementShape:
    """Distinct element types in a native list."""

    element_types: frozenset[Hashable]


@beartype
def _element_signature(*, value: Value) -> Hashable:
    """Return the type an element would be written with.

    A tuple spells its element types, so two arrays that would become
    tuples of different types cannot sit in one list.  A plain list is
    read by what it holds rather than by how much, since its length is
    no part of the type the elements share.
    """
    if isinstance(value, list):
        if is_tuple_eligible(value=value):
            return _TupleElementShape(
                element_types=tuple(type(item).__name__ for item in value)
            )
        return _ListElementShape(
            element_types=frozenset(
                _element_signature(value=item) for item in value
            )
        )
    return type(value).__name__


@beartype
def _accumulate_tuple_lists(
    *,
    data: Value,
    out: list[list[Value]],
    inside_uniform_list: bool,
) -> None:
    """Walk *data* recording each tuple-eligible list it holds.

    A heterogeneous scalar array is written as a tuple wherever it
    sits: as a dict value, and equally as an element of another list,
    which the strategy once passed over and left to be widened or
    refused instead (issue #4555).

    Inside a list the elements are taken together: a tuple spells its
    element types, so a list whose elements would not all be written
    with one type has nothing to hold them, and the arrays under it are
    left where they were.
    """
    match data:
        case dict():
            # A mapping value stands on its own: what the list around
            # the mapping holds says nothing about it.
            for value in data.values():
                if isinstance(value, list) and is_tuple_eligible(value=value):
                    out.append(value)
                _accumulate_tuple_lists(
                    data=value,
                    out=out,
                    inside_uniform_list=True,
                )
        case list():
            uniform = inside_uniform_list and (
                len({_element_signature(value=item) for item in data}) <= 1
            )
            if uniform:
                out.extend(
                    item
                    for item in data
                    if isinstance(item, list) and is_tuple_eligible(value=item)
                )
            for item in data:
                _accumulate_tuple_lists(
                    data=item,
                    out=out,
                    inside_uniform_list=uniform,
                )
        case _:
            return


@beartype
def _collect_tuple_lists(*, data: Value) -> list[list[Value]]:
    """Return every tuple-eligible list in *data*, in document order.

    The document root is eligible when it is itself a tuple-eligible
    heterogeneous scalar array; every other eligible list is a dict
    value reached during the walk.
    """
    out: list[list[Value]] = []
    if isinstance(data, list) and is_tuple_eligible(value=data):
        out.append(data)
    _accumulate_tuple_lists(data=data, out=out, inside_uniform_list=True)
    return out


@beartype
def collect_tuple_list_ids(*, data: Value) -> frozenset[int]:
    """Return ``id(list)`` for every tuple-eligible list in *data*."""
    return frozenset(id(lst) for lst in _collect_tuple_lists(data=data))


@beartype
@dataclasses.dataclass(frozen=True)
class TupleRenderer:
    """Per-language syntax hooks for the ``TUPLE`` strategy.

    ``render_literal`` builds the tuple literal as a
    :class:`RenderedTupleLiteral` (structured pieces the shared
    :mod:`literalizer._literalize` layout code assembles into compact
    or multiline form) from the raw list and its pre-formatted
    elements -- the same signature as
    :attr:`HeterogeneousBehavior.render_tuple_literal`.  ``field_type``
    maps the per-position element values of a tuple-eligible
    ``RECORD`` field to the declared tuple type (e.g.
    ``Pair<Int, String>``).  ``representable_arity`` returns whether
    the language has a native fixed-size tuple of the given length;
    :func:`build_tuple_strategy` raises
    :class:`TupleArityNotRepresentableError` for an eligible array
    whose length it rejects rather than degrading to a homogeneous
    list.
    """

    render_literal: Callable[
        [list[Value], Sequence[str]],
        RenderedTupleLiteral,
    ]
    field_type: Callable[[list[Value]], str]
    representable_arity: Callable[[int], bool]


@beartype
def build_tuple_strategy(
    *,
    record_renderer: RecordRenderer,
    tuple_renderer: TupleRenderer,
) -> RecordStrategy:
    """Build the behavior + preamble for a ``TUPLE`` strategy that
    composes ``RECORD`` through the shared record machinery.

    Wraps *record_renderer* so a record field whose value is a
    tuple-eligible heterogeneous scalar array is typed by
    *tuple_renderer* (every record field is a dict value, so the
    structural :func:`is_tuple_eligible` predicate is exactly the
    field's tuple-eligibility), then adds the tuple render hook and a
    ``compute_tuple_list_ids`` hook that validates every eligible
    array's length at check time -- raising
    :class:`TupleArityNotRepresentableError` for a length the language
    has no native tuple for instead of falling back to a homogeneous
    list (which would re-trip the heterogeneity checks).
    """

    @beartype
    def _tuple_aware_field_type(request: RecordFieldType, /) -> str:
        """Type a tuple-eligible record field via *tuple_renderer*;
        defer every other field to *record_renderer*.
        """
        value = request.value
        if isinstance(value, list) and is_tuple_eligible(value=value):
            return tuple_renderer.field_type(value)
        return record_renderer.field_type(request)

    wrapped_renderer = dataclasses.replace(
        record_renderer,
        field_type=_tuple_aware_field_type,
    )
    # Field-type splitting is also needed for the tuple composition:
    # same-key-set records can disagree on a tuple field's per-position
    # types.  The wrapped field-type hook captures that tuple signature,
    # and refinement propagates a nested split to every enclosing shape.
    record_strategy = build_record_strategy(
        renderer=wrapped_renderer,
        widen_unrecordizable_nested_sibling_maps=False,
        derecordized_map_open=None,
    )

    @beartype
    def _compute_tuple_list_ids(data: Value, /) -> frozenset[int]:
        """Return the tuple-eligible list ids, raising for any whose
        length the language has no native tuple for.
        """
        lists = _collect_tuple_lists(data=data)
        for lst in lists:
            if not tuple_renderer.representable_arity(len(lst)):
                raise TupleArityNotRepresentableError(arity=len(lst))
        return frozenset(id(lst) for lst in lists)

    behavior = dataclasses.replace(
        record_strategy.behavior,
        render_tuple_literal=tuple_renderer.render_literal,
        compute_tuple_list_ids=_compute_tuple_list_ids,
    )
    return RecordStrategy(
        behavior=behavior,
        preamble=record_strategy.preamble,
        record_name_for_value=record_strategy.record_name_for_value,
    )
