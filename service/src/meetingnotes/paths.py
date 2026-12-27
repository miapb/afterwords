"""Small path and file helpers shared by the backup and the restore."""
import os
import stat
import sys
from pathlib import Path

# Only Windows has the name; elsewhere no file has a reparse tag.
_JUNCTION_TAG = getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003)


def is_link(path: str | Path) -> bool:
    """A symlink or a junction. os.path.isjunction is new in 3.12; before that a junction looks like a
    plain folder, so the reparse tag is read instead."""
    try:
        info = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(info.st_mode):
        return True
    return getattr(info, "st_reparse_tag", 0) == _JUNCTION_TAG


def keep_private(folder: Path) -> None:
    """Only this user may open the folder. On Windows the user's profile already sees to that."""
    if sys.platform != "win32" and stat.S_IMODE(folder.stat().st_mode) & 0o077:
        folder.chmod(0o700)


def within(path_key: str, folder_key: str) -> bool:
    """Strictly inside; both are normcased real paths."""
    return path_key.startswith(folder_key.rstrip(os.sep) + os.sep)


def extended(path: Path) -> str:
    """The path as Windows takes it beyond 260 characters, even without long paths turned on. Always,
    not only for long ones: the files in a folder have longer paths than the folder."""
    text = str(path)
    if sys.platform != "win32" or text.startswith("\\\\?\\"):
        return text
    text = os.path.abspath(text)
    if text.startswith("\\\\"):
        return "\\\\?\\UNC\\" + text[2:]
    return "\\\\?\\" + text


def plain(path: Path | str) -> str:
    """The path as a person knows it, without the prefix that extended() adds."""
    text = str(path)
    if text.startswith("\\\\?\\UNC\\"):
        return "\\\\" + text[8:]
    return text.removeprefix("\\\\?\\")


def scan(folder: Path) -> list[os.DirEntry]:
    try:
        return list(os.scandir(folder))
    except OSError:
        return []


def real_dir(entry: os.DirEntry) -> bool:
    return entry.is_dir(follow_symlinks=False) and not is_link(entry.path)


def regular_file(path: Path) -> bool:
    return path.is_file() and not is_link(path)


def remove_tree(folder: Path) -> None:
    """Delete a folder this app wrote. A link inside is removed itself; what it points to is not touched."""
    for entry in os.scandir(extended(folder)):
        if is_link(entry.path):
            try:
                os.unlink(entry.path)
            except (IsADirectoryError, PermissionError):
                os.rmdir(entry.path)
        elif entry.is_dir(follow_symlinks=False):
            remove_tree(Path(entry.path))
        else:
            os.unlink(entry.path)
    os.rmdir(extended(folder))
