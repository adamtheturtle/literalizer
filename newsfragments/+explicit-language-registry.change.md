Breaking change.
Import each language from its own module, for example `from literalizer.languages.python import Python`.
For dynamic lookup use `get_language("python")` from `literalizer.languages`.
Replace `ALL_LANGUAGES` with `all_languages()`.
Inspect `LANGUAGE_NAMES` to list IDs without loading backends.
