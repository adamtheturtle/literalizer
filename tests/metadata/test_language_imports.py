"""Language imports and public registry discovery."""

import subprocess
import sys
from textwrap import dedent

import pytest

from literalizer.languages import LANGUAGE_NAMES, all_languages, get_language
from literalizer.languages.occam import Occam


def test_individual_import() -> None:
    """Importing one backend leaves other implementations unloaded."""
    script = dedent(
        text="""\
        import sys
        import pytest
        from literalizer.exceptions import UnsupportedOptionError
        from literalizer.languages import LANGUAGE_NAMES, get_language

        assert "python" in LANGUAGE_NAMES
        assert "literalizer.languages.python" not in sys.modules
        backend = get_language("python")
        from literalizer.languages.python import Python
        assert backend is Python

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
    assert get_language("occam") is Occam
    classes = all_languages()
    assert {cls.language_id: cls.__name__ for cls in classes} == LANGUAGE_NAMES
    for cls in classes:
        assert get_language(cls.language_id) is cls
        assert cls.__module__ == f"literalizer.languages.{cls.language_id}"


def test_unknown_language() -> None:
    """Reject unknown IDs before attempting to import a module."""
    with pytest.raises(expected_exception=KeyError, match="unknown_backend"):
        _ = get_language("unknown_backend")
