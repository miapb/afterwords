"""The languages of meetings, by the codes that the speech model gives them."""

import re
import unicodedata
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence

# A language that the speech model heard, and the seconds of sound it heard it in.
Vote = tuple[str, float]

# Whisper calls Norwegian "no"; NB-Whisper and Nynorsk detection can answer "nb" or "nn".
_ALIASES = {"nb": "no", "nn": "no"}
# With poor sound the speech model takes these for each other, and for Icelandic most of all. The same rule
# holds for each of them, so that nobody's language is left out.
_NORDIC = ("no", "sv", "da", "is", "fo")
# So close that hearing one in a meeting in the other says too little. Only the Nordic ones are measured.
_CLOSE = (
    _NORDIC,
    ("hr", "sr", "bs", "sl", "mk", "bg"),
    ("cs", "sk"),
    ("ru", "uk", "be"),
    ("es", "pt", "gl", "ca"),
    ("nl", "af"),
    ("hi", "ur"),
    ("id", "ms", "jw", "su"),
    ("zh", "yue"),
)
# Can be asked for in instructions, but the speech model does not have them.
_NOT_TRANSCRIBED = ("ku", "nn", "se", "ti")
# This many votes, with this much of the sound behind them, are no guess (measured, see quality/RESULTS.md).
AGREEING_VOTES = 2
AGREEING_SHARE = 2 / 3
# What it takes for a language that is new to the person, against its neighbours that they have meetings in.
NEIGHBOUR_VOTES = 3
NEIGHBOUR_SHARE = 0.6
# This much speech, in seconds, makes a second language in a meeting.
SECOND_LANGUAGE_S = 15.0
SCATTERED_VOTES = 3
# The code, the name in English, and how the name starts in the languages next to it, for finding it in the
# instructions that people write themselves. Nynorsk can be asked for too.
_LANGUAGES = """
af Afrikaans | am Amharic amharisk | ar Arabic arabisk arabisch arabe | as Assamese | az Azerbaijani
ba Bashkir | be Belarusian | bg Bulgarian bulgarisk bulgarsk bulgarisch | bn Bengali | bo Tibetan tibetansk
br Breton | bs Bosnian bosnisk bosnisch | ca Catalan katalansk | cs Czech tsjekkisk tjeckisk tjekkisk
cs Czech tschechisch česky | cy Welsh | da Danish dansk dänisch danois deens danes
de German tysk deutsch allemand duits alemán alemão tedesco niemieck
el Greek gresk grekisk græsk griechisch grec grieks | es Spanish spansk spanisch espagnol spaans español
en English engelsk englisch anglais engels inglés inglês inglese angielsk englann englant ensku ingiliz
en English английск англійськ | et Estonian estisk estnisk estnisch eesti | eu Basque baskisk
fa Persian persisk persisch farsi | fi Finnish finsk finnisch finnois suome suomi
fo Faroese færøysk færøsk färöisk føroysk
fr French fransk französisch français frans frances francuski | gl Galician | gu Gujarati | ha Hausa
haw Hawaiian | he Hebrew hebraisk hebräisch | hi Hindi | hr Croatian kroatisk kroatisch hrvatsk | ht Haitian
hu Hungarian ungarsk ungersk ungarisch magyar | hy Armenian armensk armenisch | id Indonesian indonesisk
is Icelandic islandsk isländisch íslensk | it Italian italien italiano
ja Japanese japansk japanisch japonais | jw Javanese | ka Georgian georgisk georgisch | kk Kazakh
km Khmer | kn Kannada
ko Korean koreansk koreanisch | la Latin latinsk | lb Luxembourgish luxemburg | ln Lingala | lo Lao
lt Lithuanian litauisk litauisch lietuvi | lv Latvian latvisk lettisk lettisch latvie | mg Malagasy | mi Maori
mk Macedonian makedonsk mazedonisch | ml Malayalam | mn Mongolian mongolsk | mr Marathi | ms Malay malayisk
mt Maltese maltesisk | my Burmese burmesisk | ne Nepali nepalsk
nl Dutch nederlands niederländisch néerlandais hollandsk holländisch olandese holandés
no Norwegian norsk norwegisch norvégien noors noruego norvegese norwesk bokmål | nn Nynorsk nynorsk
oc Occitan | pa Punjabi | pl Polish polsk polnisch polonais polaco polacco | ps Pashto
pt Portuguese portugisisk portugiesisch portugués português portugais
ro Romanian rumensk rumænsk rumänsk rumänisch
ru Russian russisk rysk russisch русск | sa Sanskrit | sd Sindhi | si Sinhala
sk Slovak slovakisk slowakisch | sl Slovenian slovensk slowenisch | sn Shona | so Somali somalisk
sq Albanian albansk albanisch shqip | sr Serbian serbisk serbisch srpski | su Sundanese
sv Swedish svensk schwedisch suédois zweeds sueco svedese szwedzk ruotsi | sw Swahili | ta Tamil tamilsk
te Telugu | tg Tajik | th Thai thailandsk thailändisch | tk Turkmen | tl Tagalog filipin
tr Turkish tyrkisk turkisk türkisch turc türkçe | tt Tatar
uk Ukrainian ukrainsk ukrainisch українськ украинск | ur Urdu | uz Uzbek | vi Vietnamese vietnamesisk
yi Yiddish jiddisch | yo Yoruba | yue Cantonese kantonesisk | zh Chinese kinesisk chinesisch chinois mandarin
ku Kurdish kurdisk kurdisch kurmanji sorani | se Sami samisk nordsamisk | ti Tigrinya tigrinja
"""


def _plain(text: str) -> str:
    """The text in small letters and without accents, which people leave out: "Francais"."""
    return "".join(c for c in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(c))


def _patterns() -> Iterator[tuple[str, str, str]]:
    """Each code with its name and what to look for: the name as a whole word, and the start of the others."""
    for code, name, *others in (entry.split() for entry in re.split(r"[|\n]", _LANGUAGES.strip())):
        # To polish a text is no wish for a language.
        before = r"\b(?:in|into)\s+" if name == "Polish" else r"\b"
        starts = "|".join(map(_plain, others))
        yield code, name, rf"{before}{name.lower()}\b" + (rf"|\b(?:{starts})" if starts else "")


_NAMES = {code: name for code, name, _ in _patterns()}
_NAMED = [(code, re.compile(pattern)) for code, _, pattern in _patterns()]


def normalize_language(code: str) -> str:
    code = code.strip().lower()
    return _ALIASES.get(code, code)


def transcribed_languages() -> dict[str, str]:
    """The languages the speech model can write, by code, with their names in English."""
    return {code: name for code, name in _NAMES.items() if code not in _NOT_TRANSCRIBED}


def can_transcribe(code: str) -> bool:
    return code in transcribed_languages()


def language_name(code: str) -> str:
    """The language's name in English, for a request to an engine."""
    code = normalize_language(code)
    return _NAMES.get(code, f'the language with the code "{code}"')


def names_another_language(instructions: str, code: str) -> bool:
    """Whether the instructions name a language that is not this one, as in "Write in English"."""
    text, own = _plain(instructions), normalize_language(code)
    return any(named.search(text) for other, named in _NAMED if other != own)


def agree(
    votes: Sequence[Vote], *languages: str, least: int = AGREEING_VOTES, share: float = AGREEING_SHARE
) -> bool:
    """Whether the votes agree on these languages, taken together."""
    theirs = [seconds for language, seconds in votes if language in languages]
    return len(theirs) >= least and sum(theirs) >= share * sum(s for _, s in votes)


def settle(votes: Sequence[Vote], known: Sequence[str] = (), current: str | None = None) -> str | None:
    """The language of a meeting. The model knows it for sure when the sound is good, and guesses when it is
    not, so a language that is new to the person needs more than a guess.

    known: the languages of the person's meetings, the most usual first.
    current: what the meeting has been written in so far. Changing it writes everything again."""
    if not votes:
        return current
    pick = _likeliest(votes, known)
    if current is None or pick == current or agree(votes, pick):
        return pick
    if current not in _family(pick) and agree(votes, *_family(pick)):
        return pick
    return pick if pick in known and current not in known else current


def _likeliest(votes: Sequence[Vote], known: Sequence[str]) -> str:
    heard: Counter[str] = Counter()
    families: Counter[tuple[str, ...]] = Counter()
    for language, seconds in votes:
        heard[language] += seconds
        families[_family(language)] += seconds
    family = max(families, key=lambda f: (families[f], not set(f).isdisjoint(known)))
    usual = [language for language in known if language in family]
    if known and not usual and families[family] < families.total() / 2:
        # Heard as something else each time.
        return max(known, key=lambda k: heard[k])
    # Of one family, the votes for the others say no more than that it is one of them.
    among = [(language, seconds) for language, seconds in votes if language in family]
    best = max([language for language, _ in among] + usual, key=lambda k: heard[k])
    sure = agree(among, best, least=NEIGHBOUR_VOTES, share=NEIGHBOUR_SHARE)
    if usual and best not in usual and not sure:
        return max(usual, key=lambda k: heard[k])
    return best


def _family(language: str) -> tuple[str, ...]:
    return _NORDIC if language in _NORDIC else (language,)


def is_other_language(heard: str, written: str) -> bool:
    """Whether this is no neighbour of the language, for which the model can take it."""
    return heard not in _close_to(normalize_language(written))


def second_language(
    tracks: Sequence[Mapping[int, Vote]], written: str, known: Sequence[str] = ()
) -> str | None:
    """The language besides the one the meeting is written in. One stretch in it can be a guess, so it takes
    two of a track side by side, or three wherever they are.

    tracks: the votes of each track, by the number of the stretch in it.
    known: the languages of the person's meetings, the most usual first (see settle). They choose the name
    only between the Nordic languages."""
    for family in dict.fromkeys(_close_to(code) for votes in tracks for code, _ in votes.values()):
        if not is_other_language(family[0], written):
            continue
        theirs = [{n: vote for n, vote in votes.items() if vote[0] in family} for votes in tracks]
        heard = [vote for votes in theirs for vote in votes.values()]
        pairs = [(votes[n], votes[n + 1]) for votes in theirs for n in votes if n + 1 in votes]
        long_enough = [some for some in (heard, *pairs) if sum(s for _, s in some) >= SECOND_LANGUAGE_S]
        if any(some is not heard or len(heard) >= SCATTERED_VOTES for some in long_enough):
            return _likeliest(heard, [code for code in known if code in family])
    return None


def _close_to(language: str) -> tuple[str, ...]:
    return next((group for group in _CLOSE if language in group), (language,))
