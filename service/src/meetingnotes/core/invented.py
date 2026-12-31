"""Lines the speech model is known to invent. It learned from subtitled films, so in silence or at the end
of a recording it can write a subtitler's credit that nobody said."""

import re

_NAME = r"[A-ZÆØÅÄÖÜÉ][\w.'-]+"
_CREDITS = (
    # A whole line with a full name, as in "Teksting av Nicolai Winther": "Teksting av møtet" is speech.
    re.compile(rf"(?:Teksting|Undertekster|Undertekstet|Undertekst|Tekstet) av (?:{_NAME}\s?){{2,4}}"),
    # "Subtitles by the Amara.org community", in the languages of the app.
    re.compile(
        r"(?:undertekster|teksting|undertexter|subtitles|untertitel|ondertitels|sous-titres)\b"
        r"[\w\s']{1,40}\bamara\.org\b.*",
        re.IGNORECASE,
    ),
    re.compile(rf"Textning (?:av )?(?:{_NAME}\s?){{2,4}}(?:www\.btistudios\.com)?"),
    re.compile(rf"Danske tekster af (?:{_NAME}\s?){{2,4}}Scandinavian Text Service \d{{4}}"),
)


def is_invented_credit(text: str) -> bool:
    line = text.strip().rstrip(".!")
    return any(pattern.fullmatch(line) for pattern in _CREDITS)
