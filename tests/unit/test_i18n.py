from pdftunnel.config.schema import Language
from pdftunnel.i18n import TEXTS, words


def test_both_languages_have_the_same_keys():
    assert set(TEXTS) == set(Language)
    assert TEXTS[Language.EN].keys() == TEXTS[Language.ES].keys()


def test_a_missing_text_falls_back_to_english(monkeypatch):
    monkeypatch.setitem(TEXTS, Language.ES, {})
    assert words(Language.ES)["listing.empty"] == "This folder is empty."
    assert words(Language.EN)["listing.empty"] == "This folder is empty."
