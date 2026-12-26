"""Which language a meeting is taken to be in, from what the speech model heard in some stretches of it."""
import pytest

from meetingnotes.core.language import settle


@pytest.mark.parametrize(
    ("votes", "known", "language"),
    [
        # Good sound: every stretch says the same, also for a language that is new to the person.
        ("sv sv sv", ["no"], "sv"),
        ("fr fr", ["no", "en"], "fr"),
        # Poor sound: the stretches differ, so it is the one the person speaks.
        ("sv no en", ["no"], "no"),
        ("sv en is", ["no"], "no"),
        ("it en ko", ["no", "en"], "en"),
        ("sv", ["no"], "no"),
        # Norwegian heard as its neighbours is still one of them.
        ("no sv en no", ["en"], "no"),
        # The speech model says Icelandic for the others when it is unsure.
        ("is is is", ["no"], "no"),
        ("is is sv", [], "sv"),
        # Unless the person has such meetings, or no meetings yet.
        ("is no is", ["is"], "is"),
        ("is is is", [], "is"),
        # A first meeting: the one with the most sound.
        ("no no sv", [], "no"),
    ],
)
def test_a_new_language_needs_more_than_a_guess(votes, known, language):
    assert settle([(vote, 10.0) for vote in votes.split()], known) == language


def test_longer_stretches_count_for_more():
    assert settle([("en", 5.0), ("no", 25.0), ("en", 5.0)]) == "no"


@pytest.mark.parametrize(
    ("votes", "current", "language"),
    [
        # Found wrong from the first words, and most of what came after is in the person's own.
        ("no no sv en", "sv", "no"),
        ("sv sv sv", "no", "sv"),
        # Not worth writing everything again for.
        ("sv no", "no", "no"),
        ("en no en no en", "no", "no"),
        ("en en en no", "no", "en"),
        # Not English, whichever of its neighbours the Norwegian was heard as.
        ("no sv is", "en", "no"),
        ("", "no", "no"),
    ],
)
def test_the_language_changes_only_when_the_meeting_sounds_like_another(votes, current, language):
    assert settle([(vote, 10.0) for vote in votes.split()], ["no", "en"], current) == language


def test_no_speech_has_no_language():
    assert settle([], ["no"]) is None
