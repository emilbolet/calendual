"""Store the Infomaniak API token in the OS credential store (see system/keyring.py).

Falls back to a file readable only by the user if no credential store is available.
"""

import logging
import os

from .config import CONFIG_DIR
from .system import keyring

log = logging.getLogger(__name__)
_FALLBACK = CONFIG_DIR / "token"


def where():
    """Where a saved token ends up, in words for the account dialog."""
    kr = keyring.backend()
    return kr.where if kr else "a private file in your settings folder"


def get_token():
    env = os.environ.get("CALENDULA_TOKEN")
    if env:
        return env
    kr = keyring.backend()
    if kr is not None:
        try:
            tok = kr.get()
            if tok:
                return tok
        except keyring.KeyringError as e:  # keyring locked / not running
            log.warning("Keyring lookup failed: %s", e)
    try:
        return _FALLBACK.read_text().strip() or None
    except OSError:
        return None


def set_token(token):
    """Returns 'keyring' or 'file' depending on where the token was stored."""
    kr = keyring.backend()
    if kr is not None:
        try:
            kr.set(token)
            if _FALLBACK.exists():
                _FALLBACK.unlink()
            return "keyring"
        except keyring.KeyringError as e:
            log.warning("Keyring store failed, using file fallback: %s", e)
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    # 0600 on Linux/macOS; on Windows the mode is ignored but the profile folder is private to the user
    fd = os.open(_FALLBACK, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(token)
    return "file"


def clear_token():
    kr = keyring.backend()
    if kr is not None:
        try:
            kr.clear()
        except keyring.KeyringError:
            pass
    if _FALLBACK.exists():
        _FALLBACK.unlink()
