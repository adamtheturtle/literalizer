"""Typed loaders for built-in languages.

Imports are local so choosing one backend does not initialize the others.
"""

# pylint: disable=import-outside-toplevel

import enum
from collections.abc import Callable

from literalizer._language import LanguageCls


def _load_ada() -> LanguageCls:
    """Load Ada."""
    from literalizer.languages.ada import Ada  # noqa: PLC0415

    return Ada


def _load_bash() -> LanguageCls:
    """Load Bash."""
    from literalizer.languages.bash import Bash  # noqa: PLC0415

    return Bash


def _load_c() -> LanguageCls:
    """Load C."""
    from literalizer.languages.c import C  # noqa: PLC0415

    return C


def _load_clojure() -> LanguageCls:
    """Load Clojure."""
    from literalizer.languages.clojure import Clojure  # noqa: PLC0415

    return Clojure


def _load_cobol() -> LanguageCls:
    """Load Cobol."""
    from literalizer.languages.cobol import Cobol  # noqa: PLC0415

    return Cobol


def _load_common_lisp() -> LanguageCls:
    """Load CommonLisp."""
    from literalizer.languages.common_lisp import CommonLisp  # noqa: PLC0415

    return CommonLisp


def _load_cpp() -> LanguageCls:
    """Load Cpp."""
    from literalizer.languages.cpp import Cpp  # noqa: PLC0415

    return Cpp


def _load_crystal() -> LanguageCls:
    """Load Crystal."""
    from literalizer.languages.crystal import Crystal  # noqa: PLC0415

    return Crystal


def _load_csharp() -> LanguageCls:
    """Load CSharp."""
    from literalizer.languages.csharp import CSharp  # noqa: PLC0415

    return CSharp


def _load_d() -> LanguageCls:
    """Load D."""
    from literalizer.languages.d import D  # noqa: PLC0415

    return D


def _load_dart() -> LanguageCls:
    """Load Dart."""
    from literalizer.languages.dart import Dart  # noqa: PLC0415

    return Dart


def _load_dhall() -> LanguageCls:
    """Load Dhall."""
    from literalizer.languages.dhall import Dhall  # noqa: PLC0415

    return Dhall


def _load_elixir() -> LanguageCls:
    """Load Elixir."""
    from literalizer.languages.elixir import Elixir  # noqa: PLC0415

    return Elixir


def _load_elm() -> LanguageCls:
    """Load Elm."""
    from literalizer.languages.elm import Elm  # noqa: PLC0415

    return Elm


def _load_erlang() -> LanguageCls:
    """Load Erlang."""
    from literalizer.languages.erlang import Erlang  # noqa: PLC0415

    return Erlang


def _load_forth() -> LanguageCls:
    """Load Forth."""
    from literalizer.languages.forth import Forth  # noqa: PLC0415

    return Forth


def _load_fortran() -> LanguageCls:
    """Load Fortran."""
    from literalizer.languages.fortran import Fortran  # noqa: PLC0415

    return Fortran


def _load_fsharp() -> LanguageCls:
    """Load FSharp."""
    from literalizer.languages.fsharp import FSharp  # noqa: PLC0415

    return FSharp


def _load_gleam() -> LanguageCls:
    """Load Gleam."""
    from literalizer.languages.gleam import Gleam  # noqa: PLC0415

    return Gleam


def _load_go() -> LanguageCls:
    """Load Go."""
    from literalizer.languages.go import Go  # noqa: PLC0415

    return Go


def _load_groovy() -> LanguageCls:
    """Load Groovy."""
    from literalizer.languages.groovy import Groovy  # noqa: PLC0415

    return Groovy


def _load_haskell() -> LanguageCls:
    """Load Haskell."""
    from literalizer.languages.haskell import Haskell  # noqa: PLC0415

    return Haskell


def _load_haxe() -> LanguageCls:
    """Load Haxe."""
    from literalizer.languages.haxe import Haxe  # noqa: PLC0415

    return Haxe


def _load_hcl() -> LanguageCls:
    """Load Hcl."""
    from literalizer.languages.hcl import Hcl  # noqa: PLC0415

    return Hcl


def _load_java() -> LanguageCls:
    """Load Java."""
    from literalizer.languages.java import Java  # noqa: PLC0415

    return Java


def _load_javascript() -> LanguageCls:
    """Load JavaScript."""
    from literalizer.languages.javascript import JavaScript  # noqa: PLC0415

    return JavaScript


def _load_json5() -> LanguageCls:
    """Load Json5."""
    from literalizer.languages.json5 import Json5  # noqa: PLC0415

    return Json5


def _load_jsonc() -> LanguageCls:
    """Load Jsonc."""
    from literalizer.languages.jsonc import Jsonc  # noqa: PLC0415

    return Jsonc


def _load_jsonnet() -> LanguageCls:
    """Load Jsonnet."""
    from literalizer.languages.jsonnet import Jsonnet  # noqa: PLC0415

    return Jsonnet


def _load_julia() -> LanguageCls:
    """Load Julia."""
    from literalizer.languages.julia import Julia  # noqa: PLC0415

    return Julia


def _load_kotlin() -> LanguageCls:
    """Load Kotlin."""
    from literalizer.languages.kotlin import Kotlin  # noqa: PLC0415

    return Kotlin


def _load_lua() -> LanguageCls:
    """Load Lua."""
    from literalizer.languages.lua import Lua  # noqa: PLC0415

    return Lua


def _load_matlab() -> LanguageCls:
    """Load Matlab."""
    from literalizer.languages.matlab import Matlab  # noqa: PLC0415

    return Matlab


def _load_mojo() -> LanguageCls:
    """Load Mojo."""
    from literalizer.languages.mojo import Mojo  # noqa: PLC0415

    return Mojo


def _load_nim() -> LanguageCls:
    """Load Nim."""
    from literalizer.languages.nim import Nim  # noqa: PLC0415

    return Nim


def _load_nix() -> LanguageCls:
    """Load Nix."""
    from literalizer.languages.nix import Nix  # noqa: PLC0415

    return Nix


def _load_norg() -> LanguageCls:
    """Load Norg."""
    from literalizer.languages.norg import Norg  # noqa: PLC0415

    return Norg


def _load_objective_c() -> LanguageCls:
    """Load ObjectiveC."""
    from literalizer.languages.objective_c import ObjectiveC  # noqa: PLC0415

    return ObjectiveC


def _load_ocaml() -> LanguageCls:
    """Load OCaml."""
    from literalizer.languages.ocaml import OCaml  # noqa: PLC0415

    return OCaml


def _load_occam() -> LanguageCls:
    """Load Occam."""
    from literalizer.languages.occam import Occam  # noqa: PLC0415

    return Occam


def _load_odin() -> LanguageCls:
    """Load Odin."""
    from literalizer.languages.odin import Odin  # noqa: PLC0415

    return Odin


def _load_perl() -> LanguageCls:
    """Load Perl."""
    from literalizer.languages.perl import Perl  # noqa: PLC0415

    return Perl


def _load_php() -> LanguageCls:
    """Load Php."""
    from literalizer.languages.php import Php  # noqa: PLC0415

    return Php


def _load_powershell() -> LanguageCls:
    """Load PowerShell."""
    from literalizer.languages.powershell import PowerShell  # noqa: PLC0415

    return PowerShell


def _load_purescript() -> LanguageCls:
    """Load PureScript."""
    from literalizer.languages.purescript import PureScript  # noqa: PLC0415

    return PureScript


def _load_python() -> LanguageCls:
    """Load Python."""
    from literalizer.languages.python import Python  # noqa: PLC0415

    return Python


def _load_r() -> LanguageCls:
    """Load R."""
    from literalizer.languages.r import R  # noqa: PLC0415

    return R


def _load_racket() -> LanguageCls:
    """Load Racket."""
    from literalizer.languages.racket import Racket  # noqa: PLC0415

    return Racket


def _load_raku() -> LanguageCls:
    """Load Raku."""
    from literalizer.languages.raku import Raku  # noqa: PLC0415

    return Raku


def _load_roc() -> LanguageCls:
    """Load Roc."""
    from literalizer.languages.roc import Roc  # noqa: PLC0415

    return Roc


def _load_ruby() -> LanguageCls:
    """Load Ruby."""
    from literalizer.languages.ruby import Ruby  # noqa: PLC0415

    return Ruby


def _load_rust() -> LanguageCls:
    """Load Rust."""
    from literalizer.languages.rust import Rust  # noqa: PLC0415

    return Rust


def _load_scala() -> LanguageCls:
    """Load Scala."""
    from literalizer.languages.scala import Scala  # noqa: PLC0415

    return Scala


def _load_scheme() -> LanguageCls:
    """Load Scheme."""
    from literalizer.languages.scheme import Scheme  # noqa: PLC0415

    return Scheme


def _load_sml() -> LanguageCls:
    """Load Sml."""
    from literalizer.languages.sml import Sml  # noqa: PLC0415

    return Sml


def _load_swift() -> LanguageCls:
    """Load Swift."""
    from literalizer.languages.swift import Swift  # noqa: PLC0415

    return Swift


def _load_systemverilog() -> LanguageCls:
    """Load SystemVerilog."""
    from literalizer.languages.systemverilog import SystemVerilog  # noqa: PLC0415

    return SystemVerilog


def _load_tcl() -> LanguageCls:
    """Load Tcl."""
    from literalizer.languages.tcl import Tcl  # noqa: PLC0415

    return Tcl


def _load_toml() -> LanguageCls:
    """Load Toml."""
    from literalizer.languages.toml import Toml  # noqa: PLC0415

    return Toml


def _load_typescript() -> LanguageCls:
    """Load TypeScript."""
    from literalizer.languages.typescript import TypeScript  # noqa: PLC0415

    return TypeScript


def _load_v() -> LanguageCls:
    """Load V."""
    from literalizer.languages.v import V  # noqa: PLC0415

    return V


def _load_vb() -> LanguageCls:
    """Load VisualBasic."""
    from literalizer.languages.vb import VisualBasic  # noqa: PLC0415

    return VisualBasic


def _load_wren() -> LanguageCls:
    """Load Wren."""
    from literalizer.languages.wren import Wren  # noqa: PLC0415

    return Wren


def _load_yaml() -> LanguageCls:
    """Load Yaml."""
    from literalizer.languages.yaml import Yaml  # noqa: PLC0415

    return Yaml


def _load_zig() -> LanguageCls:
    """Load Zig."""
    from literalizer.languages.zig import Zig  # noqa: PLC0415

    return Zig


class BuiltinLanguage(enum.Enum):
    """A built-in backend with a stable language ID."""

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

    ADA = (_load_ada,)
    BASH = (_load_bash,)
    C = (_load_c,)
    CLOJURE = (_load_clojure,)
    COBOL = (_load_cobol,)
    COMMON_LISP = (_load_common_lisp,)
    CPP = (_load_cpp,)
    CRYSTAL = (_load_crystal,)
    CSHARP = (_load_csharp,)
    D = (_load_d,)
    DART = (_load_dart,)
    DHALL = (_load_dhall,)
    ELIXIR = (_load_elixir,)
    ELM = (_load_elm,)
    ERLANG = (_load_erlang,)
    FORTH = (_load_forth,)
    FORTRAN = (_load_fortran,)
    FSHARP = (_load_fsharp,)
    GLEAM = (_load_gleam,)
    GO = (_load_go,)
    GROOVY = (_load_groovy,)
    HASKELL = (_load_haskell,)
    HAXE = (_load_haxe,)
    HCL = (_load_hcl,)
    JAVA = (_load_java,)
    JAVASCRIPT = (_load_javascript,)
    JSON5 = (_load_json5,)
    JSONC = (_load_jsonc,)
    JSONNET = (_load_jsonnet,)
    JULIA = (_load_julia,)
    KOTLIN = (_load_kotlin,)
    LUA = (_load_lua,)
    MATLAB = (_load_matlab,)
    MOJO = (_load_mojo,)
    NIM = (_load_nim,)
    NIX = (_load_nix,)
    NORG = (_load_norg,)
    OBJECTIVE_C = (_load_objective_c,)
    OCAML = (_load_ocaml,)
    OCCAM = (_load_occam,)
    ODIN = (_load_odin,)
    PERL = (_load_perl,)
    PHP = (_load_php,)
    POWERSHELL = (_load_powershell,)
    PURESCRIPT = (_load_purescript,)
    PYTHON = (_load_python,)
    R = (_load_r,)
    RACKET = (_load_racket,)
    RAKU = (_load_raku,)
    ROC = (_load_roc,)
    RUBY = (_load_ruby,)
    RUST = (_load_rust,)
    SCALA = (_load_scala,)
    SCHEME = (_load_scheme,)
    SML = (_load_sml,)
    SWIFT = (_load_swift,)
    SYSTEMVERILOG = (_load_systemverilog,)
    TCL = (_load_tcl,)
    TOML = (_load_toml,)
    TYPESCRIPT = (_load_typescript,)
    V = (_load_v,)
    VB = (_load_vb,)
    WREN = (_load_wren,)
    YAML = (_load_yaml,)
    ZIG = (_load_zig,)
