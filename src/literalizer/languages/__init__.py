"""Load built-in languages on demand by name or typed selector."""

import enum
import operator
from functools import cache
from typing import override
lazy from collections.abc import Callable

from literalizer._language import LanguageCls, register_language_provider
lazy from literalizer.languages.ada import Ada
lazy from literalizer.languages.bash import Bash
lazy from literalizer.languages.c import C
lazy from literalizer.languages.clojure import Clojure
lazy from literalizer.languages.cobol import Cobol
lazy from literalizer.languages.common_lisp import CommonLisp
lazy from literalizer.languages.cpp import Cpp
lazy from literalizer.languages.crystal import Crystal
lazy from literalizer.languages.csharp import CSharp
lazy from literalizer.languages.d import D
lazy from literalizer.languages.dart import Dart
lazy from literalizer.languages.dhall import Dhall
lazy from literalizer.languages.elixir import Elixir
lazy from literalizer.languages.elm import Elm
lazy from literalizer.languages.erlang import Erlang
lazy from literalizer.languages.forth import Forth
lazy from literalizer.languages.fortran import Fortran
lazy from literalizer.languages.fsharp import FSharp
lazy from literalizer.languages.gleam import Gleam
lazy from literalizer.languages.go import Go
lazy from literalizer.languages.groovy import Groovy
lazy from literalizer.languages.haskell import Haskell
lazy from literalizer.languages.haxe import Haxe
lazy from literalizer.languages.hcl import Hcl
lazy from literalizer.languages.java import Java
lazy from literalizer.languages.javascript import JavaScript
lazy from literalizer.languages.json5 import Json5
lazy from literalizer.languages.jsonc import Jsonc
lazy from literalizer.languages.jsonnet import Jsonnet
lazy from literalizer.languages.julia import Julia
lazy from literalizer.languages.kotlin import Kotlin
lazy from literalizer.languages.lua import Lua
lazy from literalizer.languages.matlab import Matlab
lazy from literalizer.languages.mojo import Mojo
lazy from literalizer.languages.nim import Nim
lazy from literalizer.languages.nix import Nix
lazy from literalizer.languages.norg import Norg
lazy from literalizer.languages.objective_c import ObjectiveC
lazy from literalizer.languages.ocaml import OCaml
lazy from literalizer.languages.occam import Occam
lazy from literalizer.languages.odin import Odin
lazy from literalizer.languages.perl import Perl
lazy from literalizer.languages.php import Php
lazy from literalizer.languages.powershell import PowerShell
lazy from literalizer.languages.purescript import PureScript
lazy from literalizer.languages.python import Python
lazy from literalizer.languages.r import R
lazy from literalizer.languages.racket import Racket
lazy from literalizer.languages.raku import Raku
lazy from literalizer.languages.roc import Roc
lazy from literalizer.languages.ruby import Ruby
lazy from literalizer.languages.rust import Rust
lazy from literalizer.languages.scala import Scala
lazy from literalizer.languages.scheme import Scheme
lazy from literalizer.languages.sml import Sml
lazy from literalizer.languages.swift import Swift
lazy from literalizer.languages.systemverilog import SystemVerilog
lazy from literalizer.languages.tcl import Tcl
lazy from literalizer.languages.toml import Toml
lazy from literalizer.languages.typescript import TypeScript
lazy from literalizer.languages.v import V
lazy from literalizer.languages.vb import VisualBasic
lazy from literalizer.languages.wren import Wren
lazy from literalizer.languages.yaml import Yaml
lazy from literalizer.languages.zig import Zig

__all__ = [
    "Ada",
    "Bash",
    "BuiltinLanguage",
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
    "all_languages",
]


class BuiltinLanguage(enum.Enum):
    """A built-in backend with a stable language ID."""

    @override
    def __reduce_ex__(  # noqa: NTR001 - required by pickle
        self, proto: object
    ) -> tuple[Callable[..., object], tuple[type[BuiltinLanguage], str]]:
        """Serialize the selector by name for build caches."""
        return operator.getitem, (type(self), self.name)

    def __init__(self, loader: Callable[[], LanguageCls], /) -> None:
        """Bind the import function without running it."""
        self._loader = loader

    @property
    def language_id(self) -> str:
        """Return the stable external ID."""
        return self.name.lower()

    def load(self) -> LanguageCls:
        """Import and return the selected language class."""
        return self._loader()

    # Referencing the classes directly here would resolve every lazy import.
    ADA = (lambda: Ada,)
    BASH = (lambda: Bash,)
    C = (lambda: C,)
    CLOJURE = (lambda: Clojure,)
    COBOL = (lambda: Cobol,)
    COMMON_LISP = (lambda: CommonLisp,)
    CPP = (lambda: Cpp,)
    CRYSTAL = (lambda: Crystal,)
    CSHARP = (lambda: CSharp,)
    D = (lambda: D,)
    DART = (lambda: Dart,)
    DHALL = (lambda: Dhall,)
    ELIXIR = (lambda: Elixir,)
    ELM = (lambda: Elm,)
    ERLANG = (lambda: Erlang,)
    FORTH = (lambda: Forth,)
    FORTRAN = (lambda: Fortran,)
    FSHARP = (lambda: FSharp,)
    GLEAM = (lambda: Gleam,)
    GO = (lambda: Go,)
    GROOVY = (lambda: Groovy,)
    HASKELL = (lambda: Haskell,)
    HAXE = (lambda: Haxe,)
    HCL = (lambda: Hcl,)
    JAVA = (lambda: Java,)
    JAVASCRIPT = (lambda: JavaScript,)
    JSON5 = (lambda: Json5,)
    JSONC = (lambda: Jsonc,)
    JSONNET = (lambda: Jsonnet,)
    JULIA = (lambda: Julia,)
    KOTLIN = (lambda: Kotlin,)
    LUA = (lambda: Lua,)
    MATLAB = (lambda: Matlab,)
    MOJO = (lambda: Mojo,)
    NIM = (lambda: Nim,)
    NIX = (lambda: Nix,)
    NORG = (lambda: Norg,)
    OBJECTIVE_C = (lambda: ObjectiveC,)
    OCAML = (lambda: OCaml,)
    OCCAM = (lambda: Occam,)
    ODIN = (lambda: Odin,)
    PERL = (lambda: Perl,)
    PHP = (lambda: Php,)
    POWERSHELL = (lambda: PowerShell,)
    PURESCRIPT = (lambda: PureScript,)
    PYTHON = (lambda: Python,)
    R = (lambda: R,)
    RACKET = (lambda: Racket,)
    RAKU = (lambda: Raku,)
    ROC = (lambda: Roc,)
    RUBY = (lambda: Ruby,)
    RUST = (lambda: Rust,)
    SCALA = (lambda: Scala,)
    SCHEME = (lambda: Scheme,)
    SML = (lambda: Sml,)
    SWIFT = (lambda: Swift,)
    SYSTEMVERILOG = (lambda: SystemVerilog,)
    TCL = (lambda: Tcl,)
    TOML = (lambda: Toml,)
    TYPESCRIPT = (lambda: TypeScript,)
    V = (lambda: V,)
    VB = (lambda: VisualBasic,)
    WREN = (lambda: Wren,)
    YAML = (lambda: Yaml,)
    ZIG = (lambda: Zig,)


@cache
def all_languages() -> frozenset[LanguageCls]:
    """Load and return all built-in language classes."""
    return frozenset(backend.load() for backend in BuiltinLanguage)


register_language_provider(all_languages)
