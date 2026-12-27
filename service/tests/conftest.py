import sqlite3
import sys
import types
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from fakes import keyring_errors, make_deps
from meetingnotes import exporter, logseq_api, modelfiles, speakers, speech_devices
from meetingnotes.db.connection import connect


@pytest.fixture(autouse=True)
def new_databases_do_not_wait_for_the_disk(monkeypatch):
    """On Windows, making a database waits for the disk after each migration, and tests that run side by
    side wait for each other. That only matters when the power goes. Files that are there already, such as
    damaged ones, are opened as in the app, and Linux keeps the wait."""
    if sys.platform != "win32":
        return
    real = sqlite3.connect

    def connect_quickly(database, *args, **kwargs):
        is_new = not str(database).startswith("file:") and not Path(database).exists()
        connection = real(database, *args, **kwargs)
        if is_new:
            connection.execute("PRAGMA synchronous = OFF")
        return connection

    monkeypatch.setattr(sqlite3, "connect", connect_quickly)


@pytest.fixture
def conn(tmp_path):
    connection = connect(tmp_path / "test.db")
    yield connection
    connection.close()


@pytest.fixture
def deps(tmp_path, monkeypatch):
    """App dependencies with fakes, on a data folder in tmp_path (also set as MEETINGNOTES_DATA_DIR)."""
    return make_deps(tmp_path, monkeypatch)


@pytest.fixture(autouse=True)
def documents(tmp_path, monkeypatch):
    """The default export folder lands here, never in the real Documents folder."""
    folder = tmp_path / "Documents"
    monkeypatch.setattr(exporter, "documents_dir", lambda: folder)
    return folder


@pytest.fixture(autouse=True)
def no_key_in_environment(monkeypatch):
    """A key in the developer's own environment would make "no key" tests pass a key."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


@pytest.fixture(autouse=True)
def no_real_speech_devices(monkeypatch):
    """Tests never ask this PC's hardware: nothing is found unless a test passes its own core."""
    real = speech_devices.detect
    monkeypatch.setattr(speech_devices, "detect", lambda core=None: real(core) if core is not None else [])


@pytest.fixture(autouse=True)
def no_removal_of_a_real_token(monkeypatch):
    """Tests that serve never touch this PC's own credential store."""
    monkeypatch.setattr(speakers, "remove_old_token", lambda: None)


@pytest.fixture(autouse=True)
def no_model_downloads(monkeypatch):
    """Model files come only through a fake transport in tests, never from the network."""
    real = modelfiles._client

    def client(transport):
        if transport is None:
            raise AssertionError("a test tried to download model files from the network")
        return real(transport)

    monkeypatch.setattr(modelfiles, "_client", client)


@pytest.fixture(autouse=True)
def no_real_logseq(monkeypatch):
    """Logseq is only ever a stand-in on a random port: a test that reaches for the real API server's
    port (or none) fails instead of sending anything."""
    real = logseq_api._http_client

    def client(url, transport):
        if transport is None and urlsplit(url).port in (None, 80, 12315):
            raise AssertionError("a test tried to reach the real Logseq API server")
        return real(url, transport)

    monkeypatch.setattr(logseq_api, "_http_client", client)


@pytest.fixture(autouse=True)
def fake_keyring(monkeypatch):
    """A keyring in memory, so no test reads or writes the real credential store."""
    saved = {}

    class PasswordDeleteError(Exception):
        pass

    def delete_password(service, name):
        if (service, name) not in saved:
            raise PasswordDeleteError(name)
        del saved[(service, name)]

    module = types.ModuleType("keyring")
    module.get_password = lambda service, name: saved.get((service, name))
    module.set_password = lambda service, name, value: saved.__setitem__((service, name), value)
    module.delete_password = delete_password
    module.errors = keyring_errors(PasswordDeleteError)
    monkeypatch.setitem(sys.modules, "keyring", module)
    return saved
