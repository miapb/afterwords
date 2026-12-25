"""The languages of meetings, by the codes that the speech model gives them."""

import re
import unicodedata
from collections.abc import Iterator

# Whisper calls Norwegian "no"; NB-Whisper and Nynorsk detection can answer "nb" or "nn".
_ALIASES = {"nb": "no", "nn": "no"}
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


def language_name(code: str) -> str:
    """The language's name in English, for a request to an engine."""
    code = normalize_language(code)
    return _NAMES.get(code, f'the language with the code "{code}"')


def names_another_language(instructions: str, code: str) -> bool:
    """Whether the instructions name a language that is not this one, as in "Write in English"."""
    text, own = _plain(instructions), normalize_language(code)
    return any(named.search(text) for other, named in _NAMED if other != own)
