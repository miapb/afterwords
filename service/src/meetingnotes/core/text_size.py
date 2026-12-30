"""How much of a model's room a text takes."""
import re

# The engines' limits count about three characters for each token, which holds for the Latin and Cyrillic
# alphabets. In other scripts one character can be a token of its own. Measured with the tokenizers of six
# open models: Japanese 0.9 to 2.2 characters for each token, Greek 1.0 to 2.5, Hindi 1.0 to 4.1.
OTHER_SCRIPT = 3
# All but Latin (with its accents and the letters of Vietnamese), Cyrillic, and common marks and arrows.
_OTHER = re.compile(r"[^\u0000-\u036f\u0400-\u052f\u1e00-\u1eff\u2000-\u2bff]")


def text_size(*texts: str) -> int:
    """The texts' size in the unit of max_input_chars: a character of Latin or Cyrillic script counts one,
    a character of any other script three."""
    return sum(len(text) + (OTHER_SCRIPT - 1) * len(_OTHER.findall(text)) for text in texts)


def cut(text: str, room: int) -> str:
    """The longest start of the text that takes no more than room."""
    if text_size(text) <= room:
        return text
    used = 0
    for end, char in enumerate(text):
        used += text_size(char)
        if used > room:
            return text[:end]
    return text
