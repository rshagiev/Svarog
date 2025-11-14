from __future__ import annotations

import bcrypt


def test_bcrypt_compat_sets_about_attribute():
    import services.lib.bcrypt_compat as compat  # noqa: F401

    assert hasattr(bcrypt, "__about__")
    assert getattr(bcrypt.__about__, "__version__", None) is not None


def test_bcrypt_compat_handles_strict_backends(monkeypatch):
    import services.lib.bcrypt_compat as compat

    original_hash = getattr(bcrypt, "_svarok_original_hashpw")
    original_check = getattr(bcrypt, "_svarok_original_checkpw")

    def strict_hashpw(password, salt):  # noqa: ARG001
        if len(password) > 72:
            raise ValueError("password cannot be longer than 72 bytes")
        return b"hashed:" + password

    def strict_checkpw(password, hashed):
        if len(password) > 72:
            raise ValueError("password cannot be longer than 72 bytes")
        return hashed == b"hashed:" + password

    monkeypatch.setattr(bcrypt, "_svarok_original_hashpw", strict_hashpw, raising=False)
    monkeypatch.setattr(bcrypt, "_svarok_original_checkpw", strict_checkpw, raising=False)

    try:
        secret = b"a" * 100
        hashed = bcrypt.hashpw(secret, b"ignored-salt")
        assert hashed == b"hashed:" + (b"a" * 72)
        assert bcrypt.checkpw(secret, hashed) is True
    finally:
        monkeypatch.setattr(bcrypt, "_svarok_original_hashpw", original_hash, raising=False)
        monkeypatch.setattr(bcrypt, "_svarok_original_checkpw", original_check, raising=False)
