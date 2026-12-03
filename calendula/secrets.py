"""Store the Infomaniak API token in the desktop keyring (libsecret).

Falls back to a file readable only by the user if no keyring is available.
"""

import logging
import os

from .config import CONFIG_DIR

log = logging.getLogger(__name__)
_FALLBACK = CONFIG_DIR / "token"
_ATTRS = {"account": "default"}

try:
    import gi
    gi.require_version("Secret", "1")
    from gi.repository import Secret
    _SCHEMA = Secret.Schema.new(
        "org.calendula.Token", Secret.SchemaFlags.NONE,
        {"account": Secret.SchemaAttributeType.STRING})
except (ImportError, ValueError):  # libsecret bindings missing
    Secret = None
    _SCHEMA = None


def get_token():
    env = os.environ.get("CALENDULA_TOKEN")
    if env:
        return env
    if Secret is not None:
        try:
            tok = Secret.password_lookup_sync(_SCHEMA, _ATTRS, None)
            if tok:
                return tok
        except Exception as e:  # keyring locked / not running
            log.warning("Keyring lookup failed: %s", e)
    try:
        return _FALLBACK.read_text().strip() or None
    except OSError:
        return None


def set_token(token):
    """Returns 'keyring' or 'file' depending on where the token was stored."""
    if Secret is not None:
        try:
            ok = Secret.password_store_sync(
                _SCHEMA, _ATTRS, Secret.COLLECTION_DEFAULT,
                "Calendula – Infomaniak API token", token, None)
            if ok:
                if _FALLBACK.exists():
                    _FALLBACK.unlink()
                return "keyring"
        except Exception as e:
            log.warning("Keyring store failed, using file fallback: %s", e)
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    fd = os.open(_FALLBACK, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(token)
    return "file"


def clear_token():
    if Secret is not None:
        try:
            Secret.password_clear_sync(_SCHEMA, _ATTRS, None)
        except Exception:
            pass
    if _FALLBACK.exists():
        _FALLBACK.unlink()
