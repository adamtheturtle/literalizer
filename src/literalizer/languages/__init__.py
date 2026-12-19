"""Look up built-in language classes by their stable IDs."""

from functools import cache
from importlib import import_module
from types import MappingProxyType

from beartype import beartype

from literalizer._language import (
    LanguageCls,
    register_language_provider,
    require_language_class,
)

__all__ = ["LANGUAGE_NAMES", "all_languages", "get_language"]

LANGUAGE_NAMES: MappingProxyType[str, str] = MappingProxyType(
    mapping={
        "ada": "Ada",
        "bash": "Bash",
        "c": "C",
        "clojure": "Clojure",
        "cobol": "Cobol",
        "common_lisp": "CommonLisp",
        "cpp": "Cpp",
        "crystal": "Crystal",
        "csharp": "CSharp",
        "d": "D",
        "dart": "Dart",
        "dhall": "Dhall",
        "elixir": "Elixir",
        "elm": "Elm",
        "erlang": "Erlang",
        "forth": "Forth",
        "fortran": "Fortran",
        "fsharp": "FSharp",
        "gleam": "Gleam",
        "go": "Go",
        "groovy": "Groovy",
        "haskell": "Haskell",
        "haxe": "Haxe",
        "hcl": "Hcl",
        "java": "Java",
        "javascript": "JavaScript",
        "json5": "Json5",
        "jsonc": "Jsonc",
        "jsonnet": "Jsonnet",
        "julia": "Julia",
        "kotlin": "Kotlin",
        "lua": "Lua",
        "matlab": "Matlab",
        "mojo": "Mojo",
        "nim": "Nim",
        "nix": "Nix",
        "norg": "Norg",
        "objective_c": "ObjectiveC",
        "ocaml": "OCaml",
        "occam": "Occam",
        "odin": "Odin",
        "perl": "Perl",
        "php": "Php",
        "powershell": "PowerShell",
        "purescript": "PureScript",
        "python": "Python",
        "r": "R",
        "racket": "Racket",
        "raku": "Raku",
        "roc": "Roc",
        "ruby": "Ruby",
        "rust": "Rust",
        "scala": "Scala",
        "scheme": "Scheme",
        "sml": "Sml",
        "swift": "Swift",
        "systemverilog": "SystemVerilog",
        "tcl": "Tcl",
        "toml": "Toml",
        "typescript": "TypeScript",
        "v": "V",
        "vb": "VisualBasic",
        "wren": "Wren",
        "yaml": "Yaml",
        "zig": "Zig",
    }
)
"""Language IDs and class names, available without loading backends."""


@beartype
@cache
def get_language(language_id: str, /) -> LanguageCls:
    """Return a language class by ID. Unknown IDs raise
    :exc:`KeyError`.
    """
    name = LANGUAGE_NAMES[language_id]
    module = import_module(name=f"{__name__}.{language_id}")
    language: object = vars(module)[name]
    return require_language_class(language)


@cache
def all_languages() -> frozenset[LanguageCls]:
    """Load and return all built-in language classes."""
    return frozenset(get_language(key) for key in LANGUAGE_NAMES)


register_language_provider(all_languages)
