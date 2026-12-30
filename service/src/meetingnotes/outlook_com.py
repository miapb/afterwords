"""Reading classic Outlook on Windows through COM, by the names of its properties (IDispatch)."""

import ctypes
import os
import time
import uuid
import winreg
from ctypes import POINTER, byref, c_int, c_long, c_uint, c_uint16, c_uint32, c_void_p, wintypes
from datetime import date
from typing import Any

from meetingnotes import wincom
from meetingnotes.outlook import FailedError, RefusedError

_APP_PATH = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\OUTLOOK.EXE"
_ANTIVIRUS, _GOOD = 4, 0
_SHORT_DATE = 1
_USER_LOCALE = 0x400

_VT_EMPTY, _VT_I4, _VT_DATE, _VT_BSTR, _VT_DISPATCH, _VT_BOOL = 0, 3, 7, 8, 9, 11
_GET, _PUT = 1 | 2, 4
_PROPERTY_PUT = -3
# IDispatch::GetIDsOfNames and Invoke
_IDS_OF_NAMES, _INVOKE = 5, 6

# Outlook is in the middle of something: it asks to call again.
_CALL_REJECTED, _RETRY_LATER = -2147418111, -2147417846
_BUSY = frozenset({_CALL_REJECTED, _RETRY_LATER})
# DISP_E_EXCEPTION: Outlook answered, and what went wrong is in _Fault.
_WENT_WRONG = -2147352567
# E_ABORT, when the person said no to Outlook's question, and E_ACCESSDENIED
_REFUSED = frozenset({-2147467260, -2147024891})
# Together well below outlook.ASKED_S, or a busy Outlook would seem to ask the person.
_TRIES, _TRY_AGAIN_S = 4, 0.3


def _guid(text: str) -> Any:
    return (ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID(text).bytes_le)


_CLSID_OUTLOOK = _guid("0006F03A-0000-0000-C000-000000000046")
_IID_DISPATCH = _guid("00020400-0000-0000-C000-000000000046")
_IID_NULL = _guid("00000000-0000-0000-0000-000000000000")


class _Value(ctypes.Union):
    _fields_ = [
        ("number", c_long),
        ("truth", ctypes.c_short),
        ("moment", ctypes.c_double),
        ("pointer", c_void_p),
        # Windows' own is as large as two pointers.
        ("room", c_void_p * 2),
    ]


class _Variant(ctypes.Structure):
    """VARIANT"""

    _anonymous_ = ("value",)
    _fields_ = [("kind", c_uint16), ("reserved", c_uint16 * 3), ("value", _Value)]


class _Params(ctypes.Structure):
    """DISPPARAMS"""

    _fields_ = [
        ("args", POINTER(_Variant)),
        ("names", POINTER(c_long)),
        ("arg_count", c_uint),
        ("name_count", c_uint),
    ]


class _Fault(ctypes.Structure):
    """EXCEPINFO"""

    _fields_ = [
        ("code", c_uint16),
        ("reserved", c_uint16),
        ("source", c_void_p),
        ("description", c_void_p),
        ("help_file", c_void_p),
        ("help_context", c_uint32),
        ("reserved_pointer", c_void_p),
        ("fill_in", c_void_p),
        ("scode", c_long),
    ]


class Com:
    """An object of another program, released when it is no longer used. FailedError when the program could
    not give something, and OSError when it cannot be reached."""

    def __init__(self, pointer: c_void_p) -> None:
        self._pointer = pointer
        self._ids: dict[str, int] = {}

    def __del__(self) -> None:
        wincom.release(self._pointer)

    def get(self, name: str, *args: int | str) -> Any:
        """A property, or what a method gives."""
        return self._invoke(name, _GET, args)

    def put(self, name: str, value: int | str | bool) -> None:
        self._invoke(name, _PUT, (value,))

    def _id(self, name: str) -> int:
        if name not in self._ids:
            names, found = (ctypes.c_wchar_p * 1)(name), c_long()
            _patiently(
                self._pointer,
                _IDS_OF_NAMES,
                (c_void_p, c_void_p, c_uint, c_uint32, POINTER(c_long)),
                *(_IID_NULL, names, 1, _USER_LOCALE, byref(found)),
            )
            self._ids[name] = found.value
        return self._ids[name]

    def _invoke(self, name: str, how: int, args: tuple) -> Any:
        member, oleaut32 = self._id(name), _oleaut32()
        # The last one first.
        given = (_Variant * max(1, len(args)))()
        result, fault = _Variant(), _Fault()
        try:
            for place, arg in zip(given, reversed(args), strict=False):
                _fill(place, arg)
            put = c_long(_PROPERTY_PUT)
            params = _Params(given, ctypes.pointer(put), len(args), 1) if how == _PUT else _Params(
                given, None, len(args), 0
            )  # fmt: skip
            _patiently(
                self._pointer,
                _INVOKE,
                (c_long, c_void_p, c_uint32, c_uint16, c_void_p, c_void_p, c_void_p, c_void_p),
                *(member, _IID_NULL, _USER_LOCALE, how, byref(params)),
                *(None if how == _PUT else byref(result), byref(fault), None),
            )
            return _taken(result)
        except OSError as exc:
            if exc.winerror in _REFUSED or (exc.winerror == _WENT_WRONG and fault.scode in _REFUSED):
                raise RefusedError from None
            if exc.winerror == _WENT_WRONG:
                raise FailedError from None
            raise
        finally:
            for text in (fault.source, fault.description, fault.help_file):
                oleaut32.SysFreeString(text)
            for variant in (*given, result):
                oleaut32.VariantClear(byref(variant))


def _patiently(pointer: c_void_p, index: int, argtypes: tuple, *args: Any) -> None:
    for left in reversed(range(_TRIES)):
        try:
            return wincom.call(pointer, index, argtypes, *args)
        except OSError as exc:
            if exc.winerror not in _BUSY or not left:
                raise
            time.sleep(_TRY_AGAIN_S)


def _fill(place: _Variant, arg: int | str | bool) -> None:
    if isinstance(arg, bool):
        place.kind, place.truth = _VT_BOOL, -1 if arg else 0
    elif isinstance(arg, int):
        place.kind, place.number = _VT_I4, arg
    else:
        place.pointer = _oleaut32().SysAllocString(arg)
        place.kind = _VT_BSTR


def _taken(result: _Variant) -> Any:
    if result.kind == _VT_BSTR:
        return ctypes.wstring_at(result.pointer) if result.pointer else ""
    if result.kind == _VT_DISPATCH:
        # The object is ours now, so VariantClear must not release it.
        result.kind = _VT_EMPTY
        return Com(c_void_p(result.pointer)) if result.pointer else None
    if result.kind == _VT_I4:
        return result.number
    if result.kind == _VT_BOOL:
        return result.truth != 0
    # Days since the end of 1899.
    return result.moment if result.kind == _VT_DATE else None


def _oleaut32() -> Any:
    library = ctypes.WinDLL("oleaut32")
    library.SysAllocString.argtypes, library.SysAllocString.restype = (ctypes.c_wchar_p,), c_void_p
    library.SysFreeString.argtypes, library.SysFreeString.restype = (c_void_p,), None
    library.VariantClear.argtypes = (c_void_p,)
    return library


def join() -> None:
    """Each thread that uses COM says so first. It fails harmlessly when the thread already has. Nobody says
    when they are done: that costs a few bytes, and COM never ends while an object is still in use."""
    ole32 = ctypes.WinDLL("ole32")
    ole32.CoInitializeEx(None, 0)


def running() -> Com | None:
    """The Outlook that is open. This never starts one."""
    join()
    oleaut32 = ctypes.WinDLL("oleaut32")
    unknown, found = c_void_p(), c_void_p()
    if oleaut32.GetActiveObject(_CLSID_OUTLOOK, None, byref(unknown)) != 0 or not unknown:
        return None
    try:
        # IUnknown::QueryInterface
        wincom.call(unknown, 0, (c_void_p, POINTER(c_void_p)), _IID_DISPATCH, byref(found))
    finally:
        wincom.release(unknown)
    return Com(found)


def installed() -> bool:
    for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            path = winreg.QueryValue(root, _APP_PATH)
        except OSError:
            continue
        if os.path.isfile(path.strip('" ')):
            return True
    return False


def gives_names_unasked() -> bool:
    """Outlook asks the person before another program gets names, unless Windows says that the antivirus is
    on and up to date."""
    health = c_int(-1)
    try:
        answer = ctypes.WinDLL("wscapi").WscGetSecurityProviderHealth(_ANTIVIRUS, byref(health))
    except (OSError, AttributeError):
        return False
    return answer == 0 and health.value == _GOOD


def short_date(day: date) -> str:
    """As Outlook reads a date in a filter: in the way that this PC writes one."""
    moment = wintypes.WORD * 8
    text = ctypes.create_unicode_buffer(80)
    kernel32 = ctypes.WinDLL("kernel32")
    parts = moment(day.year, day.month, 0, day.day, 0, 0, 0, 0)
    if not kernel32.GetDateFormatEx(None, _SHORT_DATE, byref(parts), None, text, len(text), None):
        raise ctypes.WinError()
    return text.value
