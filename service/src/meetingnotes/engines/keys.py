"""API keys of the summary engines, in the credential store. Never in settings or logs."""
import logging
import os
import re
import threading

from meetingnotes import secrets
from meetingnotes.config import Settings

log = logging.getLogger(__name__)

KEY_ENGINES = ("claude_api", "openai")
# Read when no key is stored, as the official SDKs do. Not for the OpenAI-compatible engine: its key is
# bound to one address, and an OpenAI key in the environment must never go to another one.
ENV_KEYS = {"claude_api": "ANTHROPIC_API_KEY"}
MAX_KEY_CHARS = 500
# A key and what is remembered about it change together, and Windows keeps all of the app's secrets behind one
# entry that each change moves. Not held while a service is asked.
_store_lock = threading.Lock()
_KEY = re.compile(r"^[\x21-\x7e]{8,500}$")


class KeyStoreError(RuntimeError):
    """The credential store failed. Names only the exception's class: its text could hold the key."""


class NoAddressError(ValueError):
    pass


def check_key_format(key: str) -> str:
    key = key.strip()
    if not _KEY.fullmatch(key):
        # Never echo the value.
        raise ValueError("That does not look like an API key: 8 to 500 characters, no spaces.")
    return key


def secret_name(engine: str, settings: Settings) -> str:
    if engine == "claude_api":
        return "engine_key_claude_api"
    if engine == "openai":
        # Bound to scheme, host and port, so a changed address never gets the key of another one.
        from meetingnotes.engines.openai_compat import check_base_url

        if not settings.openai_base_url.strip():
            raise NoAddressError("Set the service's address before its key.")
        try:
            origin = check_base_url(settings.openai_base_url).origin
        except ValueError as exc:
            raise NoAddressError(str(exc)) from None
        return f"engine_key_openai:{origin}"
    raise ValueError(f"The {engine} engine does not use an API key")


def save_key(engine: str, settings: Settings, key: str, base_url: str | None = None) -> None:
    """`base_url` is the address the key was given for: it must be the one in the settings."""
    value = check_key_format(key)
    name = secret_name(engine, settings)
    if base_url is not None:
        try:
            given_for = secret_name(engine, Settings(openai_base_url=base_url))
        except NoAddressError:
            given_for = None
        if given_for != name:
            raise NoAddressError(
                "The service's address has changed or is not saved. Check it, and save the key again."
            )
    try:
        with _store_lock:
            secrets.delete_secret(_refused_name(name))
            secrets.set_secret(name, value)
    except Exception as exc:
        raise _store_error(engine, "stored in", exc) from None
    log.info("%s key saved", engine)


def delete_key(engine: str, settings: Settings) -> None:
    try:
        name = secret_name(engine, settings)
    except NoAddressError:
        return
    try:
        with _store_lock:
            secrets.delete_secret(_refused_name(name))
            secrets.delete_secret(name)
    except Exception as exc:
        raise _store_error(engine, "removed from", exc) from None
    log.info("%s key removed", engine)


def forget_moved_key(before: Settings, after: Settings) -> None:
    """Delete the OpenAI-compatible service's key when its address moves to another destination."""
    try:
        old = secret_name("openai", before)
    except NoAddressError:
        return
    try:
        if secret_name("openai", after) == old:
            return
    except NoAddressError:
        pass
    try:
        with _store_lock:
            secrets.delete_secret(_refused_name(old))
            secrets.delete_secret(old)
    except secrets.NoStoreError:
        return
    except Exception as exc:
        raise _store_error("openai", "removed from", exc) from None
    log.info("openai key of the old address removed")


def env_key(engine: str) -> str | None:
    var = ENV_KEYS.get(engine)
    if var is None:
        return None
    try:
        return check_key_format(os.environ.get(var, ""))
    except ValueError:
        return None


def read_key(engine: str, settings: Settings) -> str | None:
    try:
        stored = secrets.get_secret(secret_name(engine, settings))
    except Exception:
        stored = None
    return stored if stored is not None else env_key(engine)


def key_state(engine: str, settings: Settings) -> tuple[bool, str | None]:
    """Whether a key is stored, and why that cannot be known."""
    try:
        return secrets.get_secret(secret_name(engine, settings)) is not None, None
    except NoAddressError as exc:
        return False, str(exc)
    except RuntimeError as exc:
        return False, str(exc)
    except Exception as exc:
        return False, f"The credential store could not be read ({type(exc).__name__})."


def _refused_name(name: str) -> str:
    """Kept beside the key, so that it can't outlive it: that the service refused the key."""
    return f"{name}:refused"


def stored_key(engine: str, settings: Settings) -> str | None:
    """The key in the credential store; None when there is none, or it can't be read."""
    if engine not in KEY_ENGINES:
        return None
    try:
        return secrets.get_secret(secret_name(engine, settings))
    except Exception:
        return None


def note_check(engine: str, settings: Settings, key: str | None, *, works: bool) -> None:
    """Remember what a check with this stored key found. Never raises: the check has its own answer. A key
    from the environment is changed outside the app, so nothing is remembered about it."""
    if key is None:
        return
    name = secret_name(engine, settings)
    try:
        with _store_lock:
            # Another key can have been saved while the service answered.
            if secrets.get_secret(name) != key:
                return
            if works:
                secrets.delete_secret(_refused_name(name))
            else:
                secrets.set_secret(_refused_name(name), "yes")
    except Exception as exc:
        log.warning("%s key check not remembered: %s", engine, type(exc).__name__)


def was_refused(engine: str, settings: Settings) -> bool:
    try:
        return secrets.get_secret(_refused_name(secret_name(engine, settings))) is not None
    except Exception:
        return False


def _store_error(engine: str, what: str, exc: Exception) -> KeyStoreError:
    if isinstance(exc, secrets.StoreUnavailableError):
        return KeyStoreError(str(exc))
    name = type(exc).__name__
    log.warning("%s key not %s the credential store: %s", engine, what, name)
    return KeyStoreError(f"The key could not be {what} the credential store ({name}).")
