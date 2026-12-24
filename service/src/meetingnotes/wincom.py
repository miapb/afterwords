"""Calling Windows' COM objects through ctypes, by the place of a method in the object's table."""

import ctypes
from typing import Any


def call(obj: ctypes.c_void_p, index: int, argtypes: tuple, *args: Any) -> None:
    """OSError with the winerror when the method says it failed."""
    ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, *argtypes)(_table(obj)[index])(obj, *args)


def release(obj: ctypes.c_void_p) -> None:
    ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(_table(obj)[2])(obj)


def _table(obj: ctypes.c_void_p) -> Any:
    return ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
