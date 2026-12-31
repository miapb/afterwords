import pytest

from meetingnotes.core.invented import is_invented_credit


@pytest.mark.parametrize(
    "line",
    [
        "Teksting av Nicolai Winther",
        " Teksting av Nicolai Winther.",
        "Undertekster av Amara.org-fællesskabet",
        "Subtitles by the Amara.org community",
        "Undertexter från Amara.org-gemenskapen",
        "Untertitel der Amara.org-Community",
        "Ondertitels ingediend door de Amara.org gemeenschap",
        "Sous-titres réalisés par la communauté d'Amara.org",
        # For singing, in Swedish and Danish.
        "Textning Stina Hedin www.btistudios.com",
        "Danske tekster af Jesper Buhl Scandinavian Text Service 2018",
    ],
)
def test_subtitle_credits_are_invented(line):
    assert is_invented_credit(line)


@pytest.mark.parametrize(
    "line",
    [
        "Teksting av møtet må være ferdig fredag",
        "Teksting av Stortinget",
        "Subtitles by Monday, please.",
        "Vi bruker teksting av Nicolai Winther på filmen",
        "Textning av filmen är klar på fredag",
        "Danske tekster af Kim Larsen",
        "Untertitel brauchen wir bis Montag",
        "Takk for meg",
        "",
    ],
)
def test_speech_is_kept(line):
    assert not is_invented_credit(line)
