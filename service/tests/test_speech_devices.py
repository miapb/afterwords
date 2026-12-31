import pytest

from meetingnotes import speech_devices
from meetingnotes.speech_devices import SpeechDevice, detect, recommended
from test_api import client_for
from test_engines_keyed import KEY


class FakeCore:
    def __init__(self, devices):
        self.devices = devices
        self.available_devices = list(devices)

    def get_property(self, device, name):
        value = self.devices[device].get(name)
        if value is None:
            raise RuntimeError("no such property")
        return value


LAPTOP = {
    "CPU": {"FULL_DEVICE_NAME": " Example CPU "},
    "GPU": {"FULL_DEVICE_NAME": "Example Graphics (iGPU)", "DEVICE_TYPE": "Type.INTEGRATED"},
    "NPU": {"FULL_DEVICE_NAME": "Example AI Boost"},
}
WITH_CARD = {
    "CPU": {"FULL_DEVICE_NAME": "Example CPU"},
    "GPU.0": {"FULL_DEVICE_NAME": "Example Graphics (iGPU)", "DEVICE_TYPE": "Type.INTEGRATED"},
    "GPU.1": {"FULL_DEVICE_NAME": "Example Arc (dGPU)", "DEVICE_TYPE": "Type.DISCRETE"},
}


def test_detect_names_each_device_and_its_kind():
    assert detect(FakeCore(LAPTOP)) == [
        SpeechDevice("CPU", "Example CPU", "cpu"),
        SpeechDevice("GPU", "Example Graphics (iGPU)", "integrated"),
    ]
    # A device that does not answer keeps its id as the name; an unknown family is "other".
    odd = detect(FakeCore({"GPU": {}, "HETERO": {"FULL_DEVICE_NAME": "x" * 500}}))
    assert odd[0] == SpeechDevice("GPU", "GPU", "integrated")
    assert odd[1].kind == "other" and len(odd[1].name) == speech_devices.MAX_NAME_CHARS


def test_detect_is_empty_when_openvino_cannot_say():
    class Broken:
        @property
        def available_devices(self):
            raise RuntimeError("driver")

    assert detect(Broken()) == []


@pytest.mark.parametrize(
    ("devices", "expected"),
    [(LAPTOP, "GPU"), (WITH_CARD, "GPU.1"), ({"CPU": {}, "NPU": {}}, "CPU"), ({}, "CPU")],
)
def test_a_graphics_card_comes_first_then_built_in_graphics_then_the_processor(devices, expected):
    assert recommended(detect(FakeCore(devices))) == expected


def test_the_api_lists_the_devices_and_the_recommended_one(deps, monkeypatch):
    with client_for(deps) as client:
        assert client.get("/speech/devices").json() == {"devices": [], "recommended": "CPU"}
        monkeypatch.setattr(speech_devices, "detect", lambda core=None: detect(FakeCore(WITH_CARD)))
        body = client.get("/speech/devices").json()
    assert body["recommended"] == "GPU.1"
    assert body["devices"][2] == {"id": "GPU.1", "name": "Example Arc (dGPU)", "kind": "discrete"}


@pytest.mark.parametrize(
    ("devices", "before", "after"),
    [
        (WITH_CARD, "GPU", "GPU.1"),
        ({"CPU": {}}, "GPU", "CPU"),
        (LAPTOP, "GPU", "GPU"),
        # Nothing found, or a device the person chose: left alone.
        ({}, "GPU", "GPU"),
        (WITH_CARD, "CPU", "CPU"),
    ],
)
def test_finishing_the_setup_sets_a_default_speech_device_to_the_one_that_suits(
    deps, monkeypatch, devices, before, after
):
    deps.settings.openvino_device = before
    deps.settings.save(deps.data_dir)
    monkeypatch.setattr(speech_devices, "detect", lambda core=None: detect(FakeCore(devices)))
    with client_for(deps) as client:
        client.put("/engines/claude_api/key", json={"key": KEY})
        assert client.post("/setup", json={"default_engine": "claude_api"}).status_code == 200
        assert client.get("/settings").json()["openvino_device"] == after
