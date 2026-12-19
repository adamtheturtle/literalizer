Load language implementations on demand so importing one backend no longer initializes every language.
Accessing `ALL_LANGUAGES` still loads the complete registry.
