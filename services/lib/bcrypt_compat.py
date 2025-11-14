from __future__ import annotations

import types

import bcrypt

_PATCH_FLAG = "_svarok_bcrypt_patched"
_MAX_BCRYPT_BYTES = 72
_ORIGINAL_HASH_ATTR = "_svarok_original_hashpw"
_ORIGINAL_CHECK_ATTR = "_svarok_original_checkpw"


def _ensure_bytes(value):
    if isinstance(value, str):
        return value.encode("utf-8")
    if isinstance(value, memoryview):
        return value.tobytes()
    return value


def _truncate(secret: bytes | str | memoryview | bytearray) -> bytes:
    data = _ensure_bytes(secret)
    if data is None:
        return data
    if isinstance(data, bytearray):
        data = bytes(data)
    if len(data) <= _MAX_BCRYPT_BYTES:
        return data
    return data[:_MAX_BCRYPT_BYTES]


if not hasattr(bcrypt, _ORIGINAL_HASH_ATTR):
    setattr(bcrypt, _ORIGINAL_HASH_ATTR, bcrypt.hashpw)
if not hasattr(bcrypt, _ORIGINAL_CHECK_ATTR):
    setattr(bcrypt, _ORIGINAL_CHECK_ATTR, bcrypt.checkpw)

if not getattr(bcrypt, _PATCH_FLAG, False):
    def _compat_hashpw(password, salt):
        original = getattr(bcrypt, _ORIGINAL_HASH_ATTR)
        return original(_truncate(password), salt)

    def _compat_checkpw(password, hashed):
        original = getattr(bcrypt, _ORIGINAL_CHECK_ATTR)
        return original(_truncate(password), hashed)

    bcrypt.hashpw = _compat_hashpw  # type: ignore[assignment]
    bcrypt.checkpw = _compat_checkpw  # type: ignore[assignment]

    if not hasattr(bcrypt, "__about__"):
        version = getattr(bcrypt, "__version__", "unknown")
        bcrypt.__about__ = types.SimpleNamespace(__version__=version)

    setattr(bcrypt, _PATCH_FLAG, True)
