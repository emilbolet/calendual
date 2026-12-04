"""The OS credential store, behind one small interface.

  linux    libsecret (GNOME Keyring / KWallet through the Secret Service), via PyGObject
  macos    the login Keychain, via /usr/bin/security (no extra packages)
  windows  Credential Manager, via ctypes on advapi32 (no extra packages)

A backend raises KeyringError when the store is missing, locked or refuses; calendula.secrets then falls
back to a private file. get() returns None when there simply is no token yet.
"""

import logging
import subprocess

from . import OS

log = logging.getLogger(__name__)

SERVICE = "org.calendula.Token"   # also the libsecret schema name
ACCOUNT = "default"
LABEL = "Calendula – Infomaniak API token"


class KeyringError(Exception):
    pass


class LibSecret:
    where = "your desktop keyring (the same place as your Wi-Fi passwords)"

    def __init__(self):
        try:
            import gi
            gi.require_version("Secret", "1")
            from gi.repository import Secret
        except (ImportError, ValueError) as e:
            raise KeyringError(f"libsecret bindings missing: {e}")
        self._s = Secret
        self._schema = Secret.Schema.new(SERVICE, Secret.SchemaFlags.NONE,
                                         {"account": Secret.SchemaAttributeType.STRING})
        self._attrs = {"account": ACCOUNT}

    def get(self):
        try:
            return self._s.password_lookup_sync(self._schema, self._attrs, None) or None
        except Exception as e:   # keyring locked / not running
            raise KeyringError(str(e))

    def set(self, token):
        try:
            ok = self._s.password_store_sync(self._schema, self._attrs, self._s.COLLECTION_DEFAULT,
                                             LABEL, token, None)
        except Exception as e:
            raise KeyringError(str(e))
        if not ok:
            raise KeyringError("keyring refused the token")

    def clear(self):
        try:
            self._s.password_clear_sync(self._schema, self._attrs, None)
        except Exception as e:
            raise KeyringError(str(e))


class MacKeychain:
    """Uses the `security` tool. The token goes in on stdin (`security -i`), hex encoded, so it never
    shows up in a process list and needs no quoting."""
    where = "your macOS Keychain"
    NOT_FOUND = 44   # errSecItemNotFound as security's exit status

    def __init__(self, run=subprocess.run, tool="/usr/bin/security"):
        self._run = run
        self._tool = tool

    def _call(self, args, stdin=None):
        try:
            return self._run([self._tool, *args], input=stdin, capture_output=True, text=True, timeout=20)
        except (OSError, subprocess.SubprocessError) as e:
            raise KeyringError(str(e))

    def get(self):
        r = self._call(["find-generic-password", "-s", SERVICE, "-a", ACCOUNT, "-w"])
        if r.returncode == self.NOT_FOUND:
            return None
        if r.returncode != 0:
            raise KeyringError(f"security find-generic-password failed ({r.returncode})")
        return r.stdout.rstrip("\n") or None

    def set(self, token):
        hexed = token.encode("utf-8").hex()
        label = LABEL.replace("–", "-")   # plain ASCII for security's command parser
        line = f'add-generic-password -U -s {SERVICE} -a {ACCOUNT} -l "{label}" -X {hexed}\n'
        r = self._call(["-i"], stdin=line)
        if r.returncode != 0 or "error" in (r.stderr or "").lower():
            raise KeyringError(f"security add-generic-password failed ({r.returncode})")

    def clear(self):
        r = self._call(["delete-generic-password", "-s", SERVICE, "-a", ACCOUNT])
        if r.returncode not in (0, self.NOT_FOUND):
            raise KeyringError(f"security delete-generic-password failed ({r.returncode})")


class WindowsCredentials:
    """A generic credential named "org.calendula.Token" in Windows Credential Manager."""
    where = "Windows Credential Manager"
    CRED_TYPE_GENERIC = 1
    CRED_PERSIST_LOCAL_MACHINE = 2
    ERROR_NOT_FOUND = 1168

    def __init__(self):
        try:
            import ctypes
            from ctypes import wintypes
            advapi = ctypes.WinDLL("advapi32", use_last_error=True)
        except (ImportError, OSError, AttributeError) as e:
            raise KeyringError(f"Credential Manager unavailable: {e}")

        class FILETIME(ctypes.Structure):
            _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]

        class CREDENTIAL(ctypes.Structure):
            _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR),
                        ("Comment", wintypes.LPWSTR), ("LastWritten", FILETIME),
                        ("CredentialBlobSize", wintypes.DWORD),
                        ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)), ("Persist", wintypes.DWORD),
                        ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
                        ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR)]

        PCRED = ctypes.POINTER(CREDENTIAL)
        advapi.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(PCRED)]
        advapi.CredReadW.restype = wintypes.BOOL
        advapi.CredWriteW.argtypes = [PCRED, wintypes.DWORD]
        advapi.CredWriteW.restype = wintypes.BOOL
        advapi.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
        advapi.CredDeleteW.restype = wintypes.BOOL
        advapi.CredFree.argtypes = [ctypes.c_void_p]
        advapi.CredFree.restype = None
        self._c, self._api, self._CRED, self._PCRED = ctypes, advapi, CREDENTIAL, PCRED

    def _fail(self, what):
        err = self._c.get_last_error()
        if err == self.ERROR_NOT_FOUND:
            return None
        raise KeyringError(f"{what} failed (Windows error {err})")

    def get(self):
        p = self._PCRED()
        if not self._api.CredReadW(SERVICE, self.CRED_TYPE_GENERIC, 0, self._c.byref(p)):
            return self._fail("CredRead")
        try:
            blob = self._c.string_at(p.contents.CredentialBlob, p.contents.CredentialBlobSize)
            return blob.decode("utf-16-le") or None
        finally:
            self._api.CredFree(p)

    def set(self, token):
        blob = token.encode("utf-16-le")
        buf = (self._c.c_ubyte * len(blob)).from_buffer_copy(blob)
        cred = self._CRED()
        cred.Type = self.CRED_TYPE_GENERIC
        cred.TargetName = SERVICE
        cred.Comment = LABEL
        cred.CredentialBlobSize = len(blob)
        cred.CredentialBlob = self._c.cast(buf, self._c.POINTER(self._c.c_ubyte))
        cred.Persist = self.CRED_PERSIST_LOCAL_MACHINE
        cred.UserName = ACCOUNT
        if not self._api.CredWriteW(self._c.byref(cred), 0):
            self._fail("CredWrite")
            raise KeyringError("CredWrite failed")

    def clear(self):
        if not self._api.CredDeleteW(SERVICE, self.CRED_TYPE_GENERIC, 0):
            self._fail("CredDelete")


_BACKENDS = {"linux": LibSecret, "macos": MacKeychain, "windows": WindowsCredentials}
_cached = {}


def backend(os_name=OS):
    """The credential store for this OS, or None if it cannot be used at all."""
    if os_name not in _cached:
        try:
            _cached[os_name] = _BACKENDS[os_name]()
        except KeyringError as e:
            log.warning("No credential store: %s", e)
            _cached[os_name] = None
    return _cached[os_name]
