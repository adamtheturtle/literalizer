Breaking change.
Import each language from its own module, for example `from literalizer.languages.python import Python`.
For runtime selection import `BuiltinLanguage` from `literalizer.languages` and use `BuiltinLanguage.PYTHON.load()`.
Replace `ALL_LANGUAGES` with `all_languages()`.
