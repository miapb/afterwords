import pytest

from meetingnotes.core.loops import can_be_said, is_repetitive, said_before_a_loop


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (", ".join(["Term1"] * 60), True),
        ("thank you " * 30, True),
        ("We want it to be original, something that people haven't thought of.", False),
        ("Okay.", False),
        ("", False),
        ("Hvis du allerede kan et romansk språk, vil det være lettere for deg å lære portugisisk.", False),
    ],
)
def test_repeated_text_is_recognised(text, expected):
    assert is_repetitive(text) is expected


@pytest.mark.parametrize(
    ("text", "before"),
    [
        # The half word goes too: it is heard again.
        ("Det var en for" + "på" * 300, "Det var en"),
        ("på" * 300, ""),
        ("Vi ser på" + " det er sånn at" * 90 + " det e", "Vi ser på det er sånn at"),
        # The words before it end with the same letters.
        ("Vi føler med" + " fugler som fortsetter med" * 70, "Vi føler med fugler som fortsetter"),
        ("le volleyball, l'écrivain," + " l'écrivain," * 60, "le volleyball, l'écrivain,"),
        # It ended, and a long line went well before that.
        ("Da er det møte i morgen klokken ti, og alle kommer dit." + " Ja da." * 12 + " Bra.",
         "Da er det møte i morgen klokken ti, og alle kommer dit. Ja da."),
        ("はい" * 200, ""),
    ],
)  # fmt: skip
def test_a_line_ends_where_its_words_come_again(text, before):
    assert said_before_a_loop(text) == before


@pytest.mark.parametrize(
    "text",
    [
        "",
        "Ja, ja, ja.",
        "Ha ha ha ha ha ha!",
        "Nummeret er 22 22 22 22.",
        "1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15",
        "Neeeeei, det går ikke.",
        "Det er det det er, og det er det det skal være.",
        "Vi må snakke om budsjettet for neste år, og om hvem som skriver referatet fra møtet i dag. " * 2,
    ],
)
def test_what_people_say_a_few_times_is_no_loop(text):
    assert said_before_a_loop(text) is None


@pytest.mark.parametrize(
    ("text", "seconds", "expected"),
    [
        ("Ja, " * 30, 8, True),
        # Without the time of its end a line can have none at all.
        ("Ja, " * 30, 0, True),
        ("Go, " * 100, 25, True),
        ("Yes, " * 220, 26, False),
        ("l'écrivain, " * 65, 26, False),
        ("Det var en for" + "på" * 90, 26, False),
    ],
)
def test_nobody_says_hundreds_of_letters_in_a_moment(text, seconds, expected):
    assert can_be_said(text, seconds) is expected
