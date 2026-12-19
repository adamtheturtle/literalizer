"""Import a specific backend from its module or select one at runtime."""

from functools import cache

from literalizer._builtin_languages import BuiltinLanguage
from literalizer._language import LanguageCls, register_language_provider

__all__ = ["BuiltinLanguage", "all_languages"]


@cache
def all_languages() -> frozenset[LanguageCls]:
    """Load and return all built-in language classes."""
    return frozenset(backend.load() for backend in BuiltinLanguage)


register_language_provider(all_languages)
