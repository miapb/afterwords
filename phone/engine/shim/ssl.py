"""Stands in for Python's own `ssl`, which is left out of the phone app: its requests go through the phone's
own encryption (`phone_net`). The packages for web requests only need the names. Anything that would really
use it fails here."""

import enum
from typing import Any

HAS_ALPN = HAS_SNI = HAS_NEVER_CHECK_COMMON_NAME = True
OPENSSL_VERSION = "none"
OP_NO_COMPRESSION = 0
PROTOCOL_TLS_CLIENT = 16
SSL_ERROR_WANT_READ = 2
SSL_ERROR_WANT_WRITE = 3


class VerifyMode(enum.IntEnum):
    CERT_NONE = 0
    CERT_OPTIONAL = 1
    CERT_REQUIRED = 2


CERT_NONE, CERT_OPTIONAL, CERT_REQUIRED = VerifyMode


class SSLError(OSError):
    pass


class SSLWantReadError(SSLError):
    pass


class SSLWantWriteError(SSLError):
    pass


class SSLSyscallError(SSLError):
    pass


class SSLEOFError(SSLError):
    pass


class SSLZeroReturnError(SSLError):
    pass


class CertificateError(SSLError):
    pass


SSLCertVerificationError = CertificateError


class _Missing:
    def __init__(self, *_args: Any, **_kwargs: Any) -> None:
        raise SSLError("this app uses the phone's own encryption")


class SSLContext(_Missing):
    pass


class SSLSocket(_Missing):
    pass


class SSLObject(_Missing):
    pass


class MemoryBIO(_Missing):
    pass


def create_default_context(*_args: Any, **_kwargs: Any) -> SSLContext:
    return SSLContext()
