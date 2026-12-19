"""Shared helpers for the PureScript lint scripts."""

import functools
import textwrap
lazy from pathlib import Path

from literalizer import InputFormat, literalize_call
from literalizer.languages.purescript import PureScript

PRELUDE_PURS: str = textwrap.dedent(
    text="""\
    module Prelude where
    foreign import data Unit :: Type
    foreign import unit :: Unit
    foreign import negate :: forall a. a -> a
    foreign import sub :: forall a. a -> a -> a
    infixl 6 sub as -
    foreign import div :: forall a. a -> a -> a
    infixl 7 div as /
    """,
)

PRELUDE_JS: str = textwrap.dedent(
    text="""\
    export const unit = {};
    export const negate = x => -x;
    export const sub = x => y => x - y;
    export const div = x => y => x / y;
    """,
)

# Minimal shims for ``PureScript(json_type=ARGONAUT_JSON)`` fixtures.
# Real ``argonaut-core`` / ``argonaut-parser`` / ``either`` packages
# would require a spago or psc-package setup; the lint job's existing
# hand-rolled ``PRELUDE_*`` shims already establish the
# foreign-import-against-tiny-JS-runtime pattern, so the json_type
# fixtures get the same treatment here.  The JS implementations defer
# to the runtime's ``JSON.parse``, so the round-tripping invariant
# pinned by the goldens still gets a real compile + run check.
EITHER_PURS: str = textwrap.dedent(
    text="""\
    module Data.Either where
    foreign import data Either :: Type -> Type -> Type
    foreign import fromRight :: forall a b. b -> Either a b -> b
    """,
)

EITHER_JS: str = textwrap.dedent(
    text="""\
    export const fromRight = d => e => e.tag === "Right" ? e.value : d;
    """,
)

ARGONAUT_CORE_PURS: str = textwrap.dedent(
    text="""\
    module Data.Argonaut.Core where
    foreign import data Json :: Type
    foreign import jsonNull :: Json
    """,
)

ARGONAUT_CORE_JS: str = textwrap.dedent(
    text="""\
    export const jsonNull = null;
    """,
)

ARGONAUT_PARSER_PURS: str = textwrap.dedent(
    text="""\
    module Data.Argonaut.Parser where
    import Data.Argonaut.Core (Json)
    import Data.Either (Either)
    foreign import jsonParser :: String -> Either String Json
    """,
)

ARGONAUT_PARSER_JS: str = textwrap.dedent(
    text="""\
    export const jsonParser = s => {
        try {
            return { tag: "Right", value: JSON.parse(s) };
        } catch (e) {
            return { tag: "Left", value: e.message };
        }
    };
    """,
)


# The standard Partial.Unsafe interface permits native consumer assertions.
PARTIAL_UNSAFE_PURS: str = textwrap.dedent(
    text="""\
    module Partial.Unsafe where
    foreign import unsafeCrashWith :: forall a. String -> a
    """,
)
PARTIAL_UNSAFE_JS = (
    "export const unsafeCrashWith = message => {\n"
    "  throw new Error(message);\n"
    "};\n"
)


@functools.cache
def _call_target_module() -> str:
    """Generate the exported function used by the qualified-call
    fixture.
    """
    result = literalize_call(
        source="[[1]]",
        input_format=InputFormat.JSON,
        language=PureScript(
            module_name="CallTarget",
            dict_format=PureScript.DictFormats["RECORD"],
        ),
        target_function="consume",
        parameter_names=("value",),
        wrap_in_file=True,
    )
    return result.code + "\n"


def write_lint_environment(*, tmpdir: Path) -> list[Path]:
    """Write the native support modules to *tmpdir*.

    Returns the list of ``.purs`` paths to pass to ``purs compile``
    alongside the fixture under check.  Each FFI shim gets a matching
    ``.js`` file so PureScript resolves its foreign imports.
    """
    modules: list[tuple[str, str, str]] = [
        ("Prelude.purs", PRELUDE_PURS, PRELUDE_JS),
        ("PartialUnsafe.purs", PARTIAL_UNSAFE_PURS, PARTIAL_UNSAFE_JS),
        ("Either.purs", EITHER_PURS, EITHER_JS),
        ("ArgonautCore.purs", ARGONAUT_CORE_PURS, ARGONAUT_CORE_JS),
        ("ArgonautParser.purs", ARGONAUT_PARSER_PURS, ARGONAUT_PARSER_JS),
    ]
    purs_paths: list[Path] = []
    for purs_filename, purs_text, js_text in modules:
        purs_path = tmpdir / purs_filename
        _ = purs_path.write_text(data=purs_text, encoding="utf-8")
        js_path = purs_path.with_suffix(suffix=".js")
        _ = js_path.write_text(data=js_text, encoding="utf-8")
        purs_paths.append(purs_path)
    call_target_path = tmpdir / "CallTarget.purs"
    _ = call_target_path.write_text(
        data=_call_target_module(), encoding="utf-8"
    )
    return [*purs_paths, call_target_path]
