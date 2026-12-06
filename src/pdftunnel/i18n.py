"""The texts of the pages, in English and Spanish.

One dictionary per language with the same keys; a test checks that they match. A text that is
missing in Spanish falls back to English.
"""

from pdftunnel.config.schema import Language

TEXTS: dict[Language, dict[str, str]] = {
    Language.EN: {
        "listing.empty": "This folder is empty.",
        "page.video": "Video",
        "page.empty": "Nothing published yet.",
        "page.links": "Links",
        "page.login": "login",
    },
    Language.ES: {
        "listing.empty": "Esta carpeta está vacía.",
        "page.video": "Vídeo",
        "page.empty": "Aún no hay nada publicado.",
        "page.links": "Enlaces",
        "page.login": "acceso",
    },
}


def words(language: Language) -> dict[str, str]:
    """Every text in `language`, with English where a translation is missing."""
    return {**TEXTS[Language.EN], **TEXTS.get(language, {})}
