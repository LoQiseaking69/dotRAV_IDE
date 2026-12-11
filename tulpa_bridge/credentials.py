"""Where the Tulpa AI API key lives.

Order of precedence:
1. ``TULPA_AI_API_KEY`` in the environment (CI, kiosks, managed installs) — never written anywhere.
2. The OS credential store through ``keyring`` (Windows Credential Manager, macOS Keychain,
   Secret Service on Linux).
3. Nothing persistent: if no secure store is available the key is kept for this session only.
   The key is never written to QSettings / the registry / an INI file in plain text.
"""

from __future__ import annotations

import logging
import os
from typing import Optional

logger = logging.getLogger(__name__)

SERVICE = "RAV IDE · Tulpa AI"
ACCOUNT = "api-key"
ENV = "TULPA_AI_API_KEY"

_session_key: Optional[str] = None


def _keyring():
    try:
        import keyring
        from keyring.backends import fail
        kr = keyring.get_keyring()
        if isinstance(kr, fail.Keyring) or kr.priority <= 0:
            return None
        return keyring
    except Exception:  # noqa: BLE001 - keyring missing or no usable backend
        return None


def secure_store_name() -> Optional[str]:
    kr = _keyring()
    if kr is None:
        return None
    try:
        return type(kr.get_keyring()).__name__
    except Exception:  # noqa: BLE001
        return "system keyring"


def from_env() -> bool:
    return bool(os.environ.get(ENV, "").strip())


def get_api_key() -> str:
    env = os.environ.get(ENV, "").strip()
    if env:
        return env
    kr = _keyring()
    if kr is not None:
        try:
            v = kr.get_password(SERVICE, ACCOUNT)
            if v:
                return v
        except Exception as exc:  # noqa: BLE001
            logger.warning("could not read the Tulpa AI key from the credential store: %s", type(exc).__name__)
    return _session_key or ""


def set_api_key(key: str) -> str:
    """Stores the key. Returns where it went: 'keyring' or 'session'."""
    global _session_key
    key = (key or "").strip()
    kr = _keyring()
    if kr is not None:
        try:
            if key:
                kr.set_password(SERVICE, ACCOUNT, key)
            else:
                try:
                    kr.delete_password(SERVICE, ACCOUNT)
                except Exception:  # noqa: BLE001 - nothing stored
                    pass
            _session_key = None
            return "keyring"
        except Exception as exc:  # noqa: BLE001
            logger.warning("could not save the Tulpa AI key to the credential store: %s", type(exc).__name__)
    _session_key = key or None
    return "session"


def mask(key: str) -> str:
    if not key:
        return "not set"
    return (key[:4] + "…" + key[-4:]) if len(key) > 12 else "•" * 8
