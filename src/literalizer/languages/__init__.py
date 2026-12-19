"""Built-in language specifications for common programming languages."""

from functools import cache
from importlib import import_module
from typing import TYPE_CHECKING

from beartype import beartype

from literalizer._language import (
    LanguageCls,
    register_language_provider,
    require_language_class,
)

if TYPE_CHECKING:
    from .ada import Ada
    from .bash import Bash
    from .c import C
    from .clojure import Clojure
    from .cobol import Cobol
    from .common_lisp import CommonLisp
    from .cpp import Cpp
    from .crystal import Crystal
    from .csharp import CSharp
    from .d import D
    from .dart import Dart
    from .dhall import Dhall
    from .elixir import Elixir
    from .elm import Elm
    from .erlang import Erlang
    from .forth import Forth
    from .fortran import Fortran
    from .fsharp import FSharp
    from .gleam import Gleam
    from .go import Go
    from .groovy import Groovy
    from .haskell import Haskell
    from .haxe import Haxe
    from .hcl import Hcl
    from .java import Java
    from .javascript import JavaScript
    from .json5 import Json5
    from .jsonc import Jsonc
    from .jsonnet import Jsonnet
    from .julia import Julia
    from .kotlin import Kotlin
    from .lua import Lua
    from .matlab import Matlab
    from .mojo import Mojo
    from .nim import Nim
    from .nix import Nix
    from .norg import Norg
    from .objective_c import ObjectiveC
    from .ocaml import OCaml
    from .occam import Occam
    from .odin import Odin
    from .perl import Perl
    from .php import Php
    from .powershell import PowerShell
    from .purescript import PureScript
    from .python import Python
    from .r import R
    from .racket import Racket
    from .raku import Raku
    from .roc import Roc
    from .ruby import Ruby
    from .rust import Rust
    from .scala import Scala
    from .scheme import Scheme
    from .sml import Sml
    from .swift import Swift
    from .systemverilog import SystemVerilog
    from .tcl import Tcl
    from .toml import Toml
    from .typescript import TypeScript
    from .v import V
    from .vb import VisualBasic
    from .wren import Wren
    from .yaml import Yaml
    from .zig import Zig

    ALL_LANGUAGES: frozenset[LanguageCls]

__all__ = [
    "ALL_LANGUAGES",
    "Ada",
    "Bash",
    "C",
    "CSharp",
    "Clojure",
    "Cobol",
    "CommonLisp",
    "Cpp",
    "Crystal",
    "D",
    "Dart",
    "Dhall",
    "Elixir",
    "Elm",
    "Erlang",
    "FSharp",
    "Forth",
    "Fortran",
    "Gleam",
    "Go",
    "Groovy",
    "Haskell",
    "Haxe",
    "Hcl",
    "Java",
    "JavaScript",
    "Json5",
    "Jsonc",
    "Jsonnet",
    "Julia",
    "Kotlin",
    "Lua",
    "Matlab",
    "Mojo",
    "Nim",
    "Nix",
    "Norg",
    "OCaml",
    "ObjectiveC",
    "Occam",
    "Odin",
    "Perl",
    "Php",
    "PowerShell",
    "PureScript",
    "Python",
    "R",
    "Racket",
    "Raku",
    "Roc",
    "Ruby",
    "Rust",
    "Scala",
    "Scheme",
    "Sml",
    "Swift",
    "SystemVerilog",
    "Tcl",
    "Toml",
    "TypeScript",
    "V",
    "VisualBasic",
    "Wren",
    "Yaml",
    "Zig",
]


_MODULE_NAMES = {
    "CommonLisp": "common_lisp",
    "ObjectiveC": "objective_c",
    "VisualBasic": "vb",
}


@beartype
def _language(name: str, /) -> LanguageCls:
    """Load an exported language class from its implementation module."""
    module_name = _MODULE_NAMES.get(name, name.lower())
    module = import_module(name=f"{__name__}.{module_name}")
    language: object = getattr(module, name)
    return require_language_class(language)


@cache
def _all_languages() -> frozenset[LanguageCls]:
    """Load every built-in class for registry and option discovery."""
    return frozenset(
        _language(key) for key in __all__ if key != "ALL_LANGUAGES"
    )


register_language_provider(_all_languages)


def __getattr__(name: str, /) -> LanguageCls | frozenset[LanguageCls]:
    """Load individual backends on demand, preserving the full
    registry.
    """
    if name not in __all__:
        message = f"module {__name__!r} has no attribute {name!r}"
        raise AttributeError(message)
    value: LanguageCls | frozenset[LanguageCls]
    value = _all_languages() if name == "ALL_LANGUAGES" else _language(name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    """Include unloaded language classes in module introspection."""
    return sorted(set(globals()) | set(__all__))
