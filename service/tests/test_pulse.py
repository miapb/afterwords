"""The Linux sources: their choices with a stand-in sound server, and a real recording where one runs."""
import ctypes
import os
import subprocess
import time
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf

from meetingnotes.calls_linux import LinuxLook
from meetingnotes.recorder import Recorder, pulse
from meetingnotes.recorder.core import TARGET_RATE, DeviceLost
from meetingnotes.recorder.pulse import Defaults, MicSource, MonitorSource, Source

MIC = Source("alsa_input.usb", "USB Microphone", None)
OTHER_MIC = Source("alsa_input.pci", "Built-in Audio", None)
SPEAKERS = Source("alsa_output.pci.monitor", "Monitor of Built-in Audio", "alsa_output.pci")
HEADSET = Source("bluez_output.monitor", "Monitor of Headset", "bluez_output")
ALL = [SPEAKERS, OTHER_MIC, MIC, HEADSET]
DEFAULTS = Defaults(MIC.name, "alsa_output.pci")


class FakeStream:
    def __init__(self, name):
        self.name, self.closed, self.blocks = name, False, []

    def read(self):
        return self.blocks.pop(0) if self.blocks else np.zeros(0, dtype=np.float32)

    def close(self):
        self.closed = True


class FakeConnection:
    def __init__(self, defaults, sources=ALL):
        self._now, self._sources = defaults, sources
        self.latest_defaults = self.latest_sources = None
        self.streams, self.asked, self.closed = [], 0, False

    def defaults(self):
        self.latest_defaults = self._now
        return self._now

    def ask_defaults(self):
        self.asked += 1

    def ask_sources(self):
        self.latest_sources = self._sources

    def sources(self):
        return self._sources

    def record(self, name):
        self.streams.append(FakeStream(name))
        return self.streams[-1]

    def close(self):
        self.closed = True


def opened(kind, name="", defaults=DEFAULTS, sources=ALL):
    connection = FakeConnection(defaults, sources)
    source = kind(name, connect=lambda: connection)
    assert source.open() == TARGET_RATE
    return source, connection


def recorded(*args, **kwargs):
    return opened(*args, **kwargs)[1].streams[0].name


def test_the_defaults_are_the_servers_microphone_and_the_monitor_of_its_output():
    assert recorded(MicSource) == MIC.name
    assert recorded(MonitorSource) == SPEAKERS.name


def test_a_configured_device_is_found_by_what_the_settings_show_by_name_or_by_a_part():
    assert recorded(MicSource, "Built-in Audio") == OTHER_MIC.name
    assert recorded(MicSource, "alsa_input.pci") == OTHER_MIC.name
    assert recorded(MicSource, "usb micro") == MIC.name
    assert recorded(MonitorSource, "Headset") == HEADSET.name


def test_two_devices_with_one_description_can_be_told_apart():
    twins = [Source("usb.1", "USB Microphone", None), Source("usb.2", "USB Microphone", None), OTHER_MIC]
    shown = list(pulse.labels(twins))
    assert shown == ["USB Microphone (usb.1)", "USB Microphone (usb.2)", "Built-in Audio"]
    assert recorded(MicSource, shown[1], sources=twins) == "usb.2"
    # Chosen when there was only one of them.
    assert recorded(MicSource, "USB Microphone", sources=twins) == "usb.1"


def test_a_configured_device_that_is_away_gives_the_default():
    assert recorded(MicSource, "Gone") == MIC.name
    assert recorded(MonitorSource, "USB Microphone") == SPEAKERS.name


def test_without_a_microphone_the_computer_sound_is_never_taken_for_one():
    # The server then names an output's monitor as its default source.
    connection = FakeConnection(Defaults(SPEAKERS.name, "alsa_output.pci"), [SPEAKERS])
    with pytest.raises(DeviceLost):
        MicSource(connect=lambda: connection).open()
    assert connection.closed and not connection.streams


def test_a_list_that_the_server_could_not_give_is_a_failure_and_not_an_empty_one():
    connection = object.__new__(pulse.Connection)
    connection._context = connection._on_source = None
    connection._lib = SimpleNamespace(pa_context_get_source_info_list=lambda *_: None)
    connection.wait = lambda _done: None
    info = ctypes.pointer(pulse._SourceInfo(name=b"usb.1", description=b"USB Microphone"))

    def answers(*ends):
        left = iter(ends)

        def start(_operation):
            connection._source_info(None, info, 0, None)
            connection._source_info(None, None, next(left), None)
        connection._start = start

    answers(-1, -1)
    with pytest.raises(DeviceLost, match="which devices"):
        connection.sources()
    # A recording that asks now and then takes it for no answer yet.
    assert connection.latest_sources is None
    answers(-1, 1)
    assert [s.name for s in connection.sources()] == ["usb.1"], "it is asked once more"
    assert connection.latest_sources == connection._sources


def test_a_changed_default_reopens_only_a_source_that_follows_it():
    changed = Defaults(OTHER_MIC.name, "bluez_output")
    for kind in (MicSource, MonitorSource):
        source, connection = opened(kind)
        source.read()
        connection.latest_defaults = changed
        with pytest.raises(DeviceLost, match="default"):
            source.read()
    source, connection = opened(MicSource, "Built-in Audio")
    connection.latest_defaults = changed
    source.read()


def test_a_configured_device_that_comes_back_is_used_again(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(pulse.time, "monotonic", lambda: clock[0])
    connection = FakeConnection(DEFAULTS, [SPEAKERS, OTHER_MIC, MIC])
    source = MonitorSource("Monitor of Headset", connect=lambda: connection)
    source.open()
    assert connection.streams[-1].name == SPEAKERS.name
    clock[0] += pulse.DEFAULT_CHECK_S
    source.read()
    source.read()
    connection._sources = ALL
    clock[0] += pulse.DEFAULT_CHECK_S
    source.read()
    with pytest.raises(DeviceLost, match="back"):
        source.read()
    source.open()
    assert connection.streams[-1].name == HEADSET.name


def test_the_default_is_asked_for_now_and_then(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(pulse.time, "monotonic", lambda: clock[0])
    source, connection = opened(MonitorSource)
    source.read()
    assert connection.asked == 0
    clock[0] += pulse.DEFAULT_CHECK_S
    source.read()
    source.read()
    assert connection.asked == 1


def test_a_silent_microphone_is_lost_but_a_silent_output_is_not(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(pulse.time, "monotonic", lambda: clock[0])
    mic, _ = opened(MicSource)
    system, _ = opened(MonitorSource)
    clock[0] += pulse.MIC_STALL_S
    assert len(system.read()) == 0
    with pytest.raises(DeviceLost, match="no data"):
        mic.read()


def test_close_frees_the_connection_and_can_be_repeated():
    source, connection = opened(MicSource)
    source.close()
    source.close()
    assert connection.closed and connection.streams[0].closed
    with pytest.raises(DeviceLost):
        source.read()


# With a real sound server. Set AFTERWORDS_TEST_PULSE=1 to run it: it loads and unloads test devices.


def with_a_sound_server(test):
    """For every test that uses the real one: they change its defaults, so they run one at a time."""
    test = pytest.mark.skipif(
        not os.environ.get("AFTERWORDS_TEST_PULSE"), reason="needs a real sound server"
    )(test)
    return pytest.mark.xdist_group("sound-server")(test)


def pactl(*args):
    return subprocess.run(["pactl", *args], check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def test_devices():
    before = pactl("get-default-sink"), pactl("get-default-source")
    modules = [
        *(
            pactl("load-module", "module-null-sink", f"sink_name={name}", "channels=1", f"channel_map={side}")
            for name, side in (("aw_out", "front-right"), ("aw_voice", "front-left"))
        ),
        pactl(
            "load-module",
            "module-remap-source",
            "master=aw_voice.monitor",
            "source_name=aw_mic",
            "source_properties=device.description=AfterWordsMic",
        ),
        # Plays its left side in the voice and its right side in the output, at the same moment.
        pactl(
            "load-module",
            "module-combine-sink",
            "sink_name=aw_both",
            "slaves=aw_voice,aw_out",
            "channels=2",
            "channel_map=front-left,front-right",
            "remix=no",
            "adjust_time=0",
        ),
    ]
    pactl("set-default-sink", "aw_out")
    pactl("set-default-source", "aw_mic")
    yield
    for module in reversed(modules):
        subprocess.run(["pactl", "unload-module", module], capture_output=True)
    for kind, name in zip(("sink", "source"), before, strict=True):
        subprocess.run(["pactl", f"set-default-{kind}", name], capture_output=True)


def loudest_hz(path):
    data, rate = sf.read(path)
    spectrum = np.abs(np.fft.rfft(data))
    return spectrum.argmax() * rate / len(data), int(np.argmax(np.abs(data) > 0.05)) / rate


@with_a_sound_server
def test_a_real_recording_keeps_the_tracks_apart_and_in_step(tmp_path, test_devices):
    assert "AfterWordsMic" in pulse.list_devices().mic
    seconds = np.arange(48_000 * 2) / 48_000
    voice, out = (0.3 * np.sin(2 * np.pi * hz * seconds) for hz in (1000, 440))
    sf.write(tmp_path / "both.wav", np.stack([voice, out], axis=1), 48_000)
    recorder = Recorder(tmp_path / "rec", MicSource(), MonitorSource())
    recorder.start()
    time.sleep(1)
    # One player for both. An output without a device plays in blocks of up to two seconds, so a sound of its
    # own in each can start a second apart.
    subprocess.run(["paplay", "-d", "aw_both", tmp_path / "both.wav"], check=True, timeout=20)
    status = recorder.status()
    result = recorder.stop()

    assert status.mic_active and status.system_active
    (mic_hz, mic_at), (system_hz, system_at) = loudest_hz(result.mic_path), loudest_hz(result.system_path)
    assert (round(mic_hz, -1), round(system_hz, -1)) == (1000, 440)
    assert abs(mic_at - system_at) < 0.2


def read_until_lost(source):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        source.read()
        time.sleep(0.05)


@with_a_sound_server
def test_a_changed_default_and_a_removed_device_are_noticed(test_devices):
    follows, chosen = MicSource(), MicSource("AfterWordsMic")
    follows.open()
    chosen.open()
    pactl("set-default-source", "aw_voice.monitor")
    with pytest.raises(DeviceLost, match="default"):
        read_until_lost(follows)
    chosen.read()
    pactl("unload-module", "module-remap-source")
    with pytest.raises(DeviceLost):
        read_until_lost(chosen)
    follows.close()
    chosen.close()


@with_a_sound_server
def test_a_chosen_device_is_used_again_when_it_is_put_back(test_devices):
    chosen = MicSource("AfterWordsHeadset")
    chosen.open()
    pactl(
        "load-module",
        "module-remap-source",
        "master=aw_voice.monitor",
        "source_name=aw_headset",
        "source_properties=device.description=AfterWordsHeadset",
    )
    with pytest.raises(DeviceLost, match="back"):
        read_until_lost(chosen)
    chosen.open()
    pactl("set-default-source", "aw_voice.monitor")
    time.sleep(pulse.DEFAULT_CHECK_S)
    chosen.read()
    chosen.close()


@pytest.fixture
def program(test_devices):
    """Starts something that records or plays, as if it were the program with this file name."""
    running = []

    def start(tool, device, binary, **properties):
        named = {"application.process.binary": binary, "media.name": "Secret page title", **properties}
        options = [f"--property={key}={value}" for key, value in named.items()]
        with open("/dev/zero") as silence:
            command = [tool, "--raw", f"--device={device}", *options]
            running.append(subprocess.Popen(command, stdin=silence, stdout=subprocess.DEVNULL))
        return running[-1]

    yield start
    for process in running:
        process.kill()
        process.wait()


def soon(ask, wanted):
    deadline = time.monotonic() + 5
    while (now := ask()) != wanted and time.monotonic() < deadline:
        time.sleep(0.05)
    assert now == wanted


@with_a_sound_server
def test_who_uses_the_microphone_and_who_plays(program):
    look = LinuxLook()
    try:
        assert look.on_microphone() == set()
        zoom = program("parec", "aw_mic", "zoom")
        soon(look.on_microphone, {"Zoom"})
        assert look.playing() == set()
        # The computer's sound is no microphone, the sound settings are no call, and neither is AfterWords.
        program("parec", "aw_out.monitor", "firefox")
        program("parec", "aw_mic", "pavucontrol")
        program("parec", "aw_mic", "python3", **{"application.process.id": str(os.getpid())})
        program("parec", "aw_mic", "chrome")
        soon(look.on_microphone, {"Zoom", "Google Chrome"})
        zoom.kill()
        soon(look.on_microphone, {"Google Chrome"})
        player = program("pacat", "aw_out", "ms-teams")
        soon(look.playing, {"Microsoft Teams"})
        player.kill()
        soon(look.playing, set())
        recorder = MicSource()
        recorder.open()
        time.sleep(0.5)
        assert look.on_microphone() == {"Google Chrome"}
        recorder.close()
    finally:
        look.close()
