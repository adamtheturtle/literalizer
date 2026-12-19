.. _heterogeneous-strategies:

Heterogeneous strategies
========================

Some target languages can hold a collection whose elements have different types; others require every element of a list, or every value of a map, to share one static type.
A *heterogeneous strategy* controls what :func:`~literalizer.literalize` does when the input data has mixed-type values but the target language's natural collection type cannot hold them.

Each built-in language exposes the strategy as a ``heterogeneous_strategy`` constructor argument whose value comes from the language's ``heterogeneous_strategies`` enum.
The default for every language is ``ERROR``.

What "heterogeneous" means here
-------------------------------

A value is heterogeneous when one collection mixes more than one scalar type, or a map mixes value types that a strict-map language cannot unify.
Two forms come up most often:

* A **list** whose elements are not all the same scalar type, e.g. ``[1, "two", 3.0]``.
  In a dynamically typed language this is an ordinary list; in Rust it is not a valid ``Vec<T>``.
* A non-empty, string-keyed dict whose values mix scalars with at least one container is eligible for a **record**, e.g. ``{"id": 100, "related_ids": [102, 103]}``.
  Conceptually this is a record (a struct), not a map, so a strict-map language has no ``HashMap`` that fits it.

Languages whose native collections are already heterogeneous (most dynamically typed languages, plus formats such as JSON5, YAML, and TOML) never reach a strategy: the data is representable as-is, so they expose only ``ERROR`` and never raise for these inputs.

The strategies
--------------

``ERROR`` (default)
~~~~~~~~~~~~~~~~~~~

Refuse to render data the target language's natural collection type cannot hold.
:func:`~literalizer.literalize` raises :class:`~literalizer.exceptions.HeterogeneousScalarCollectionError` (or :class:`~literalizer.exceptions.HeterogeneousSiblingListsError`, or :class:`~literalizer.exceptions.MixedDictValuesError`) instead of emitting code the target compiler would reject.
This is the safe default and matches the strict-typing convention of statically typed languages.

.. code-block:: python

   """The default ERROR strategy refuses a mixed-type list."""

   from literalizer import InputFormat, literalize
   from literalizer.exceptions import HeterogeneousScalarCollectionError
   from literalizer.languages.rust import Rust

   raised = False
   try:
       _ = literalize(
           source='[1, "two", 3.0]',
           input_format=InputFormat.JSON,
           language=Rust(),
       )
   except HeterogeneousScalarCollectionError:
       raised = True

   assert raised

``TAGGED_ENUM`` (and its per-language equivalents)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Generate a sum type in the preamble that contains only the variants actually present in the data, and wrap each heterogeneous scalar in the matching variant.
This keeps the collection homogeneous (every element is now the one wrapper type) while preserving each value's original type at the variant level.

This family appears under different names because each language's sum type is different: ``TAGGED_ENUM`` on :class:`~literalizer.Rust` (a tagged ``enum``), ``UNION_TYPE`` on :class:`~literalizer.Dhall`, ``VARIANT`` on :class:`~literalizer.Mojo`, ``OBJECT_VARIANT`` on :class:`~literalizer.Nim`, and ``INTERFACE`` on :class:`~literalizer.V`.
The generated type's name is configurable (for example ``Rust.heterogeneous_value_enum_name``, default ``"Value"``).

.. code-block:: python

   """TAGGED_ENUM wraps each mixed scalar in a generated Rust enum."""

   import textwrap

   from literalizer import InputFormat, literalize
   from literalizer.languages.rust import Rust

   result = literalize(
       source='[1, "two", 3.0]',
       input_format=InputFormat.JSON,
       language=Rust(
           heterogeneous_strategy=Rust.heterogeneous_strategies.TAGGED_ENUM,
       ),
   )

   assert result.code == textwrap.dedent(
       text="""\
       vec![
           Value::I32(1),
           Value::Str("two"),
           Value::F64(3.0),
       ]""",
   )
   assert result.preamble == (
       "enum Value {",
       "    I32(i32),",
       "    Str(&'static str),",
       "    F64(f64),",
       "}",
   )

Rust empty-container type hints
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

Rust's ``TAGGED_ENUM`` strategy normally represents an empty map beside a scalar as ``Value::Map(HashMap::new())``.
When the caller has schema knowledge, pass ``empty_container_type_hints`` to ``Rust`` to supply the concrete type at an input path.
Paths consist of mapping keys and list indexes; ``()`` is the document root.
For example, ``{(1,): "HashMap<String, String>"}`` renders the empty map in ``[1, {}]`` as ``Value::Map(<HashMap<String, String>>::new())`` and uses the enum variant for ``HashMap<String, String>``.
Omitting the hint preserves the default ``HashMap<&'static str, Value>`` variant.

A tagged enum cannot wrap container values, so it does not help a dictionary with record fields whose fields mix scalars with a list or another dict.
Use ``RECORD`` for that.

``RECORD``
~~~~~~~~~~

Treat each dictionary with record fields (non-empty, string-keyed) as a generated struct/record declared in the preamble plus a matching struct literal, so its fields may legitimately mix scalars and containers.
Each distinct ordered key set becomes one declaration; the declaration name prefix is configurable via ``record_struct_name_prefix`` (default ``"Record"``).

This is the right strategy for data that is conceptually a record, not a map.
On :class:`~literalizer.Python` (whose ``dict`` is already heterogeneous) it is purely an idiomatic-output choice; the default ``ERROR`` strategy renders the same data as a plain ``dict``.

.. code-block:: python

   """RECORD renders a dictionary with record fields as a frozen dataclass."""

   import textwrap

   from literalizer import InputFormat, literalize
   from literalizer.languages.python import Python

   source = (
       '{"id": 100, "label": "first entry", '
       '"enabled": false, "related_ids": [102, 103]}'
   )

   result = literalize(
       source=source,
       input_format=InputFormat.JSON,
       language=Python(
           heterogeneous_strategy=Python.heterogeneous_strategies.RECORD,
       ),
   )

   assert result.code == textwrap.dedent(
       text="""\
       Record0(
           id=100,
           label="first entry",
           enabled=False,
           related_ids=(
               102,
               103,
           ),
       )""",
   )
   assert result.preamble == (
       "from __future__ import annotations",
       "import dataclasses",
       textwrap.dedent(
           text="""\
           @dataclasses.dataclass(frozen=True)
           class Record0:
               id: int
               label: str
               enabled: bool
               related_ids: tuple[int, ...]""",
       ),
   )

   # The default ERROR strategy renders the same data as a plain dict:
   default_result = literalize(
       source=source,
       input_format=InputFormat.JSON,
       language=Python(),
   )
   assert default_result.code.startswith("{")

Widened map fields
^^^^^^^^^^^^^^^^^^

A record field whose dict has no record fields of its own -- sibling dicts under one key with differing key sets, which no individual generated type can describe -- is widened to a plain map instead.
By default the value type of that map follows the data: when every scalar inside the widened maps shares one type, the field narrows to that type; otherwise it takes the strategy's value carrier (Rust's generated enum, Go's ``any``, C++'s ``LiteralizerRecordValue`` alias).

That choice is made per input, so two data files sharing the same record fields may declare the same field two different ways, and the second file's literals then fail to compile against the first file's declaration.
:class:`~literalizer.Rust`, :class:`~literalizer.Go` and :class:`~literalizer.Cpp` accept ``record_map_value_typing=WIDE`` to pin the value carrier instead, regardless of the input types:

.. code-block:: python

   """WIDE keeps the value carrier however uniform the data is."""

   from literalizer import InputFormat, literalize
   from literalizer.languages.rust import Rust

   uniform = (
       '[{"name": "row_1", "attributes": {"colour": "green", "size": "s"}},'
       ' {"name": "row_2", "attributes": {"colour": "white"}}]'
   )

   result = literalize(
       source=uniform,
       input_format=InputFormat.JSON,
       language=Rust(
           heterogeneous_strategy=Rust.heterogeneous_strategies.RECORD,
           record_map_value_typing=Rust.record_map_value_typings.WIDE,
       ),
   )

   assert "attributes: HashMap<&'static str, Value>," in result.preamble[2]
   assert 'Value::Str("green")' in result.code

Rust's generated enum contains only the variants required by the input.
Use a declaration source that includes every variant required by the dependent literals.
The default is ``record_map_value_typings.NARROW``.

``TUPLE``
~~~~~~~~~

Render a fixed-length heterogeneous **scalar** array (all elements scalar, spanning at least two scalar types) as the language's native fixed-length tuple instead of rejecting it or widening it to a homogeneous list.
Where the language also has ``RECORD``, ``TUPLE`` composes with it, so a record field whose value is such an array becomes a tuple-typed field.
Some languages cap the tuple length (:class:`~literalizer.Kotlin` has only ``Pair`` and ``Triple`` and raises :class:`~literalizer.exceptions.TupleArityNotRepresentableError` otherwise); :class:`~literalizer.Rust` and :class:`~literalizer.Scala` support arbitrary lengths.
For C++14, heterogeneous standard-library collections use a generated ``Value`` carrier by default (configurable with ``heterogeneous_value_variant_name``).
Its ``is<T>()`` and ``get<T>()`` methods inspect and retrieve the active value without requiring C++17's ``std::variant``.
``TUPLE`` remains available for fixed-length scalar lists.

Which should I use? Heterogeneous strategies vs. JSON value types
-----------------------------------------------------------------

A heterogeneous strategy is not the only way to render mixed-type data.
Several languages also expose a ``json_type`` constructor argument that renders the whole value through one type for JSON values at runtime (for example ``Rust.json_types.SERDE_JSON_VALUE`` yielding ``serde_json::Value``).
Both features accept input such as ``[1, "two", 3.0]`` that the language's narrow collection type cannot hold, so the same data often qualifies for either one.
They differ in the type of the rendered value:

* A heterogeneous strategy keeps the result **statically typed**.
  The generated enum, struct, or tuple preserves each value's original type, and the rendered collection stays a normal typed collection of that wrapper.
  Use this when the surrounding code is statically typed and you want the compiler to keep tracking the element types, or when the data is conceptually a record (use ``RECORD``).
* ``json_type`` renders the value as **one type for JSON values at runtime** (``serde_json::Value``, ``JsonNode``, ``JSON::Any``, and so on).
  The static type is uniform and the element types are recovered at runtime.
  Use this when the value is genuinely arbitrary JSON, when you already pass it to a JSON library, or when synthesizing a typed wrapper per shape would be more structure than the data deserves.

The two are mutually exclusive for a given render, and some languages reject specific combinations (for instance Java, Kotlin, Zig, and Odin reject ``RECORD`` while in their ``json_type`` mode).
See :ref:`json-value-types` for every ``json_type`` value, its emitted form, and the per-language constraints.

Per-language support matrix
---------------------------

Every built-in language supports ``ERROR`` and defaults to it.
The table below lists every language that exposes a richer strategy; any language not listed exposes ``ERROR`` only.
It is generated from the language registry at build time, so it always matches the ``heterogeneous_strategies`` enum on each language class.

.. jinja:: heterogeneous_strategies

   .. list-table::
      :header-rows: 1
      :widths: 25 75

      * - Language
        - Strategies (besides ``ERROR``)
      {% for language in languages %}
      * - :class:`~literalizer.{{ language.name }}`
        - {{ language.strategies }}
      {%- endfor %}

Naming the generated type
-------------------------

The strategies that synthesize a declaration accept a constructor argument that controls its name:

.. list-table::
   :header-rows: 1
   :widths: 40 60

   * - Argument
     - Applies to
   * - ``record_struct_name_prefix`` (default ``"Record"``)
     - ``RECORD`` on Rust, Go, Java, Python, Kotlin, Scala, Cpp, Swift, Nim, Odin, V, Crystal, D, and Zig
   * - ``heterogeneous_value_enum_name`` (default ``"Value"``)
     - ``TAGGED_ENUM`` on Rust
   * - ``heterogeneous_value_union_name`` (default ``"Value"``)
     - ``UNION_TYPE`` on Dhall
   * - ``heterogeneous_value_variant_name`` (default ``"Value"``)
     - ``VARIANT`` on Mojo, ``OBJECT_VARIANT`` on Nim

Rust, Go, Java, Kotlin, Scala, and CSharp additionally accept ``record_shape_names`` to map a specific key set to a custom declaration name.
Cpp accepts it to map a set of keys to a type declared by the caller: literalizer uses that type for the aggregate literal but does not emit its ``struct`` declaration.
This is useful when documentation starter code already defines the domain type.

C and CSharp do not accept ``record_struct_name_prefix``, despite supporting the ``RECORD`` strategy.

.. seealso::

   :ref:`json-value-types` for the option of using one type for JSON values at runtime as an alternative to a statically typed strategy.

   :ref:`languages` for every language class and its other format options.
