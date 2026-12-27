import shutil
import sys
import threading
from pathlib import Path

import numpy as np
import pytest

from meetingnotes import media_decode
from meetingnotes.media_decode import MediaDecodeError

MEDIA = Path(__file__).parent / "media"

# Windows brings its own decoder; on Linux the test needs ffmpeg, as the app does.
needs_decoder = pytest.mark.skipif(
    sys.platform != "win32" and shutil.which("ffmpeg") is None, reason="ffmpeg is not installed"
)
linux_only = pytest.mark.skipif(sys.platform == "win32", reason="Windows does not use ffmpeg")


def decode(path):
    """(all samples as mono, rate)"""
    blocks = list(media_decode.blocks(path))
    rates = {rate for _, rate in blocks}
    assert len(rates) == 1
    assert all(block.dtype == np.float32 and block.ndim == 2 for block, _ in blocks)
    return np.concatenate([block.mean(axis=1) for block, _ in blocks]), rates.pop()


def pitch(samples, rate):
    spectrum = np.abs(np.fft.rfft(samples * np.hanning(len(samples))))
    return np.argmax(spectrum) * rate / len(samples)


@needs_decoder
@pytest.mark.parametrize(
    "name, seconds, level", [("tone.m4a", 2, 0.185), ("tone.mp4", 2, 0.141), ("lossless.m4a", 0.2, 0.2)]
)
def test_gives_the_sound_at_its_right_speed_and_level(name, seconds, level):
    samples, rate = decode(MEDIA / name)
    assert len(samples) / rate == pytest.approx(seconds, abs=0.15)
    assert pitch(samples, rate) == pytest.approx(440, abs=6)
    assert np.abs(samples).max() == pytest.approx(level, abs=0.02)


@needs_decoder
def test_reads_a_name_with_signs_that_mean_something_in_an_address(tmp_path):
    path = tmp_path / "møte #2 100%20 & co's.m4a"
    shutil.copyfile(MEDIA / "tone.m4a", path)
    assert len(decode(path)[0])


def test_says_when_a_film_has_no_sound():
    with pytest.raises(MediaDecodeError, match="holds no audio"):
        list(media_decode.blocks(MEDIA / "silent.mp4"))


# tone.m4a has its index at the end, tone.mp4 at the front, where a decoder could start all the same.
@pytest.mark.parametrize(
    "content, sentence",
    [
        (b"", "could not be read as audio"),
        (b"not audio", "could not be read as audio"),
        ((MEDIA / "tone.m4a").read_bytes()[:6000], "is not complete"),
        ((MEDIA / "tone.mp4").read_bytes()[:6000], "is not complete"),
    ],
)
def test_refuses_an_empty_a_wrong_and_a_cut_off_file(tmp_path, content, sentence):
    path = tmp_path / "call.m4a"
    path.write_bytes(content)
    with pytest.raises(MediaDecodeError, match=sentence) as caught:
        list(media_decode.blocks(path))
    assert str(tmp_path) not in str(caught.value)


@needs_decoder
def test_a_bad_stretch_in_the_middle_never_makes_a_meeting_that_is_too_short(tmp_path):
    whole = (MEDIA / "tone.m4a").read_bytes()
    path = tmp_path / "call.m4a"
    path.write_bytes(whole[:6000] + bytes(6000) + whole[12_000:])
    try:
        samples, rate = decode(path)
    except MediaDecodeError as exc:
        assert "is damaged" in str(exc) or "as audio" in str(exc)
    else:
        # A decoder may put silence in its place; then nothing moves.
        assert len(samples) / rate > 1.8


def test_refuses_sound_that_ends_long_before_the_index_says(monkeypatch):
    silence = np.zeros((24_000, 1), dtype=np.float32)
    decoder = "_windows_blocks" if sys.platform == "win32" else "_ffmpeg_blocks"
    monkeypatch.setattr(media_decode, decoder, lambda path: (block for block in [(silence, 16_000)]))
    with pytest.raises(MediaDecodeError, match="is damaged"):
        list(media_decode.blocks(MEDIA / "tone.m4a"))


def test_a_renamed_playlist_reaches_no_decoder(tmp_path, monkeypatch):
    """A decoder would open what the list names: other files, or an address on the network."""
    for decoder in ("_windows_blocks", "_ffmpeg_blocks"):
        monkeypatch.setattr(media_decode, decoder, lambda path: pytest.fail("a decoder saw the file"))
    playlist = tmp_path / "call.m4a"
    playlist.write_text("#EXTM3U\n#EXT-X-TARGETDURATION:2\n#EXTINF:2,\nsecret.m4a\n#EXT-X-ENDLIST\n")
    with pytest.raises(MediaDecodeError, match="could not be read as audio"):
        list(media_decode.blocks(playlist))


@needs_decoder
def test_can_be_stopped_halfway_and_used_again_on_another_thread(monkeypatch):
    monkeypatch.setattr(media_decode, "_BLOCK_S", 1)
    reading = media_decode.blocks(MEDIA / "tone.m4a")
    assert len(next(reading)[0])
    reading.close()

    found = []
    thread = threading.Thread(target=lambda: found.append(decode(MEDIA / "tone.mp4")))
    thread.start()
    thread.join(timeout=30)
    assert len(found) == 1 and len(found[0][0])


@linux_only
def test_linux_without_ffmpeg_says_what_to_install(monkeypatch):
    monkeypatch.setattr(media_decode.shutil, "which", lambda name: None)
    with pytest.raises(MediaDecodeError, match="Install the ffmpeg package"):
        list(media_decode.blocks(MEDIA / "tone.m4a"))


@pytest.mark.parametrize("bits", [16, 24, 32])
def test_whole_number_samples_become_minus_one_to_one(bits):
    top = 1 << (bits - 1)
    values = [0, top // 2, -top, top - 1]
    data = b"".join(v.to_bytes(bits // 8, "little", signed=True) for v in values)
    # The last, half frame of a stereo file is dropped.
    samples = media_decode._samples(data + b"\0" * (bits // 8), 2, bits)
    assert samples.dtype == np.float32
    np.testing.assert_allclose(samples, [[0, 0.5], [-1, 1]], atol=1e-4)
