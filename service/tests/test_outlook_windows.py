"""Speaking to other programs through COM, tried on objects that every Windows has."""

import ctypes
import sys
from ctypes import byref, c_void_p
from datetime import UTC, date, datetime, timedelta

import pytest

if sys.platform != "win32":
    pytest.skip("COM is only on Windows", allow_module_level=True)

from meetingnotes import outlook, outlook_com
from meetingnotes.outlook_com import Com


def new(name: str) -> Com:
    outlook_com.join()
    ole32, kind, found = ctypes.OleDLL("ole32"), (ctypes.c_ubyte * 16)(), c_void_p()
    ole32.CLSIDFromProgID(ctypes.c_wchar_p(name), byref(kind))
    ole32.CoCreateInstance(byref(kind), None, 23, outlook_com._IID_DISPATCH, byref(found))
    return Com(found)


def test_texts_numbers_and_answers_go_both_ways():
    words = new("Scripting.Dictionary")
    words.put("CompareMode", 1)
    assert words.get("CompareMode") == 1
    for _ in range(200):
        words.get("RemoveAll")
        words.get("Add", "Ærø", "Weekly sync")
        assert (words.get("Count"), words.get("Item", "ÆRØ")) == (1, "Weekly sync")
    assert words.get("Exists", "Ærø") is True
    assert words.get("Exists", "") is False


def test_objects_and_moments(tmp_path):
    folder = new("Scripting.FileSystemObject").get("GetFolder", str(tmp_path))
    made = outlook._moment(folder.get("DateCreated")).replace(tzinfo=None)
    assert abs(made - datetime.now(UTC).astimezone().replace(tzinfo=None)) < timedelta(minutes=5)


def test_what_fails_says_so():
    files = new("Scripting.FileSystemObject")
    for _ in range(200):
        with pytest.raises(outlook.FailedError):
            files.get("GetFolder", r"C:\there is no such folder")
    with pytest.raises(OSError):
        files.get("NoSuchThing")


def test_a_pc_without_an_open_outlook():
    assert outlook_com.running() is None
    assert outlook_com.installed() in (True, False)
    assert outlook_com.gives_names_unasked() in (True, False)
    assert str(2027) in outlook_com.short_date(date(2027, 3, 24)) or "27" in outlook_com.short_date(
        date(2027, 3, 24)
    )
