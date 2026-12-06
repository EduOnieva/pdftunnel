"""The texts of the pages, in English and Spanish.

One dictionary per language with the same keys; a test checks that they match. A text that is
missing in Spanish falls back to English.
"""

from pdftunnel.config.schema import Language

TEXTS: dict[Language, dict[str, str]] = {
    Language.EN: {
        "listing.empty": "This folder is empty.",
    },
    Language.ES: {
        "listing.empty": "Esta carpeta está vacía.",
    },
}


def words(language: Language) -> dict[str, str]:
    """Every text in `language`, with English where a translation is missing."""
    return {**TEXTS[Language.EN], **TEXTS.get(language, {})}
