"""Language imports and public registry discovery."""

import pickle
import subprocess
import sys
from textwrap import dedent

from literalizer.languages import BuiltinLanguage, all_languages
from literalizer.languages.ada import Ada
from literalizer.languages.bash import Bash
from literalizer.languages.c import C
from literalizer.languages.clojure import Clojure
from literalizer.languages.cobol import Cobol
from literalizer.languages.common_lisp import CommonLisp
from literalizer.languages.cpp import Cpp
from literalizer.languages.crystal import Crystal
from literalizer.languages.csharp import CSharp
from literalizer.languages.d import D
from literalizer.languages.dart import Dart
from literalizer.languages.dhall import Dhall
from literalizer.languages.elixir import Elixir
from literalizer.languages.elm import Elm
from literalizer.languages.erlang import Erlang
from literalizer.languages.forth import Forth
from literalizer.languages.fortran import Fortran
from literalizer.languages.fsharp import FSharp
from literalizer.languages.gleam import Gleam
from literalizer.languages.go import Go
from literalizer.languages.groovy import Groovy
from literalizer.languages.haskell import Haskell
from literalizer.languages.haxe import Haxe
from literalizer.languages.hcl import Hcl
from literalizer.languages.java import Java
from literalizer.languages.javascript import JavaScript
from literalizer.languages.json5 import Json5
from literalizer.languages.jsonc import Jsonc
from literalizer.languages.jsonnet import Jsonnet
from literalizer.languages.julia import Julia
from literalizer.languages.kotlin import Kotlin
from literalizer.languages.lua import Lua
from literalizer.languages.matlab import Matlab
from literalizer.languages.mojo import Mojo
from literalizer.languages.nim import Nim
from literalizer.languages.nix import Nix
from literalizer.languages.norg import Norg
from literalizer.languages.objective_c import ObjectiveC
from literalizer.languages.ocaml import OCaml
from literalizer.languages.occam import Occam
from literalizer.languages.odin import Odin
from literalizer.languages.perl import Perl
from literalizer.languages.php import Php
from literalizer.languages.powershell import PowerShell
from literalizer.languages.purescript import PureScript
from literalizer.languages.python import Python
from literalizer.languages.r import R
from literalizer.languages.racket import Racket
from literalizer.languages.raku import Raku
from literalizer.languages.roc import Roc
from literalizer.languages.ruby import Ruby
from literalizer.languages.rust import Rust
from literalizer.languages.scala import Scala
from literalizer.languages.scheme import Scheme
from literalizer.languages.sml import Sml
from literalizer.languages.swift import Swift
from literalizer.languages.systemverilog import SystemVerilog
from literalizer.languages.tcl import Tcl
from literalizer.languages.toml import Toml
from literalizer.languages.typescript import TypeScript
from literalizer.languages.v import V
from literalizer.languages.vb import VisualBasic
from literalizer.languages.wren import Wren
from literalizer.languages.yaml import Yaml
from literalizer.languages.zig import Zig


def test_individual_import() -> None:
    """Importing one backend leaves other implementations unloaded."""
    script = dedent(
        text="""\
        import sys
        import pytest
        from literalizer.exceptions import UnsupportedOptionError
        from literalizer.languages import BuiltinLanguage

        assert BuiltinLanguage.PYTHON.language_id == "python"
        assert "literalizer.languages.python" not in sys.modules
        from literalizer.languages import Python
        assert BuiltinLanguage.PYTHON.load() is Python

        assert Python.__name__ == "Python"
        assert "literalizer.languages.rust" not in sys.modules
        with pytest.raises(UnsupportedOptionError):
            Python(bool_format=None)
        """
    )
    _ = subprocess.run(  # noqa: S603 - check imports in a fresh interpreter
        args=[sys.executable, "-c", script],
        check=True,
    )


def test_registry_exports() -> None:
    """Every ID resolves to its directly importable class."""
    expected = {
        BuiltinLanguage.ADA: Ada,
        BuiltinLanguage.BASH: Bash,
        BuiltinLanguage.C: C,
        BuiltinLanguage.CLOJURE: Clojure,
        BuiltinLanguage.COBOL: Cobol,
        BuiltinLanguage.COMMON_LISP: CommonLisp,
        BuiltinLanguage.CPP: Cpp,
        BuiltinLanguage.CRYSTAL: Crystal,
        BuiltinLanguage.CSHARP: CSharp,
        BuiltinLanguage.D: D,
        BuiltinLanguage.DART: Dart,
        BuiltinLanguage.DHALL: Dhall,
        BuiltinLanguage.ELIXIR: Elixir,
        BuiltinLanguage.ELM: Elm,
        BuiltinLanguage.ERLANG: Erlang,
        BuiltinLanguage.FORTH: Forth,
        BuiltinLanguage.FORTRAN: Fortran,
        BuiltinLanguage.FSHARP: FSharp,
        BuiltinLanguage.GLEAM: Gleam,
        BuiltinLanguage.GO: Go,
        BuiltinLanguage.GROOVY: Groovy,
        BuiltinLanguage.HASKELL: Haskell,
        BuiltinLanguage.HAXE: Haxe,
        BuiltinLanguage.HCL: Hcl,
        BuiltinLanguage.JAVA: Java,
        BuiltinLanguage.JAVASCRIPT: JavaScript,
        BuiltinLanguage.JSON5: Json5,
        BuiltinLanguage.JSONC: Jsonc,
        BuiltinLanguage.JSONNET: Jsonnet,
        BuiltinLanguage.JULIA: Julia,
        BuiltinLanguage.KOTLIN: Kotlin,
        BuiltinLanguage.LUA: Lua,
        BuiltinLanguage.MATLAB: Matlab,
        BuiltinLanguage.MOJO: Mojo,
        BuiltinLanguage.NIM: Nim,
        BuiltinLanguage.NIX: Nix,
        BuiltinLanguage.NORG: Norg,
        BuiltinLanguage.OBJECTIVE_C: ObjectiveC,
        BuiltinLanguage.OCAML: OCaml,
        BuiltinLanguage.OCCAM: Occam,
        BuiltinLanguage.ODIN: Odin,
        BuiltinLanguage.PERL: Perl,
        BuiltinLanguage.PHP: Php,
        BuiltinLanguage.POWERSHELL: PowerShell,
        BuiltinLanguage.PURESCRIPT: PureScript,
        BuiltinLanguage.PYTHON: Python,
        BuiltinLanguage.R: R,
        BuiltinLanguage.RACKET: Racket,
        BuiltinLanguage.RAKU: Raku,
        BuiltinLanguage.ROC: Roc,
        BuiltinLanguage.RUBY: Ruby,
        BuiltinLanguage.RUST: Rust,
        BuiltinLanguage.SCALA: Scala,
        BuiltinLanguage.SCHEME: Scheme,
        BuiltinLanguage.SML: Sml,
        BuiltinLanguage.SWIFT: Swift,
        BuiltinLanguage.SYSTEMVERILOG: SystemVerilog,
        BuiltinLanguage.TCL: Tcl,
        BuiltinLanguage.TOML: Toml,
        BuiltinLanguage.TYPESCRIPT: TypeScript,
        BuiltinLanguage.V: V,
        BuiltinLanguage.VB: VisualBasic,
        BuiltinLanguage.WREN: Wren,
        BuiltinLanguage.YAML: Yaml,
        BuiltinLanguage.ZIG: Zig,
    }
    assert set(expected) == set(BuiltinLanguage)
    assert frozenset(expected.values()) == all_languages()
    for backend, cls in expected.items():
        assert backend.load() is cls
        assert cls.language_id == backend.language_id


def test_pickle_selectors() -> None:
    """Cached build configurations retain each typed selector."""
    for backend in BuiltinLanguage:
        data = pickle.dumps(obj=backend)
        assert pickle.loads(data) is backend  # noqa: S301 - local test data
