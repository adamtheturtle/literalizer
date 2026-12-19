"""Language imports and public registry discovery."""

import subprocess
import sys
from textwrap import dedent

import pytest

import literalizer.languages


def test_individual_import() -> None:
    """Importing one backend leaves other implementations unloaded."""
    script = dedent(
        text="""\
        import sys
        import pytest
        from literalizer.exceptions import UnsupportedOptionError
        from literalizer.languages import Python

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
    """All registry entries remain discoverable as module attributes."""
    names = dir(literalizer.languages)
    for cls in literalizer.languages.ALL_LANGUAGES:
        assert cls.__name__ in names
        assert getattr(literalizer.languages, cls.__name__) is cls
    name = "unknown_backend"
    with pytest.raises(expected_exception=AttributeError, match=name):
        _: object = getattr(literalizer.languages, name)
