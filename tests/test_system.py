"""Tests for calendula.system: every OS variant, run on whatever OS the tests run on.

Run: python3 -m unittest tests.test_system -v   (from the project root)
"""

import os
import plistlib
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from calendula.system import detect, paths, timezone, keyring, autostart   # noqa: E402


class DetectTests(unittest.TestCase):
    def test_platforms(self):
        self.assertEqual(detect("linux"), "linux")
        self.assertEqual(detect("darwin"), "macos")
        self.assertEqual(detect("win32"), "windows")
        self.assertEqual(detect("freebsd14"), "linux")


class PathTests(unittest.TestCase):
    HOME = Path("/home/u")

    def test_linux_defaults_and_xdg(self):
        self.assertEqual(paths.config_dir("linux", {}, self.HOME), self.HOME / ".config/calendula")
        self.assertEqual(paths.data_dir("linux", {}, self.HOME), self.HOME / ".local/share/calendula")
        env = {"XDG_CONFIG_HOME": "/x/c", "XDG_DATA_HOME": "/x/d"}
        self.assertEqual(paths.config_dir("linux", env, self.HOME), Path("/x/c/calendula"))
        self.assertEqual(paths.data_dir("linux", env, self.HOME), Path("/x/d/calendula"))

    def test_macos(self):
        support = self.HOME / "Library/Application Support/Calendula"
        self.assertEqual(paths.config_dir("macos", {}, self.HOME), support)
        self.assertEqual(paths.data_dir("macos", {}, self.HOME), support)

    def test_windows(self):
        env = {"APPDATA": "C:/Users/u/AppData/Roaming", "LOCALAPPDATA": "C:/Users/u/AppData/Local"}
        self.assertEqual(paths.config_dir("windows", env, self.HOME), Path(env["APPDATA"]) / "Calendula")
        self.assertEqual(paths.data_dir("windows", env, self.HOME), Path(env["LOCALAPPDATA"]) / "Calendula")
        self.assertEqual(paths.data_dir("windows", {}, self.HOME), self.HOME / "AppData/Local/Calendula")

    def test_xdg_override_works_everywhere(self):
        # run-mock and the tests rely on this to keep real data untouched
        for os_name in ("macos", "windows"):
            self.assertEqual(paths.config_dir(os_name, {"XDG_CONFIG_HOME": "/t"}, self.HOME), Path("/t/calendula"))


class TimezoneTests(unittest.TestCase):
    def test_tz_env_wins(self):
        for os_name in ("linux", "macos", "windows"):
            self.assertEqual(timezone.local_tz_name(os_name, {"TZ": ":Europe/Zurich"}), "Europe/Zurich")

    def test_localtime_link(self):
        with tempfile.TemporaryDirectory() as d:
            link = Path(d) / "localtime"
            link.symlink_to("/var/db/timezone/zoneinfo/Europe/Zurich")   # macOS layout
            self.assertEqual(timezone._from_localtime_link(str(link)), "Europe/Zurich")
            self.assertIsNone(timezone._from_localtime_link(str(Path(d) / "missing")))

    def test_windows_registry_mapping(self):
        self.assertEqual(timezone._from_windows(lambda: "Romance Standard Time"), "Europe/Paris")
        self.assertEqual(timezone._from_windows(lambda: "W. Europe Standard Time"), "Europe/Berlin")
        self.assertIsNone(timezone._from_windows(lambda: "Nowhere Standard Time"))

        def broken():
            raise OSError("no registry")
        self.assertIsNone(timezone._from_windows(broken))

    def test_windows_table_names_are_valid_iana(self):
        for win, iana in timezone.WINDOWS_TO_IANA.items():
            with self.subTest(win=win):
                ZoneInfo(iana)


class FakeRun:
    """Stands in for subprocess.run when testing the macOS Keychain backend."""

    def __init__(self):
        self.items = {}
        self.calls = []

    def __call__(self, argv, input=None, **kw):
        self.calls.append((argv, input))
        args = argv[1:]
        if args == ["-i"]:
            words = input.split()
            assert words[0] == "add-generic-password"
            self.items[words[words.index("-s") + 1]] = bytes.fromhex(words[words.index("-X") + 1]).decode()
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        svc = args[args.index("-s") + 1]
        if args[0] == "find-generic-password":
            if svc not in self.items:
                return SimpleNamespace(returncode=44, stdout="", stderr="not found")
            return SimpleNamespace(returncode=0, stdout=self.items[svc] + "\n", stderr="")
        if args[0] == "delete-generic-password":
            return SimpleNamespace(returncode=0 if self.items.pop(svc, None) else 44, stdout="", stderr="")
        raise AssertionError(args)


class MacKeychainTests(unittest.TestCase):
    def test_round_trip_and_token_never_in_argv(self):
        run = FakeRun()
        kc = keyring.MacKeychain(run=run)
        self.assertIsNone(kc.get())
        token = "s3cr3t-Tok_en/with \"quotes\""
        kc.set(token)
        self.assertEqual(kc.get(), token)
        for argv, _stdin in run.calls:
            self.assertFalse(any(token in a for a in argv))
        kc.clear()
        self.assertIsNone(kc.get())
        kc.clear()   # deleting a missing item is fine

    def test_failure_raises(self):
        kc = keyring.MacKeychain(run=lambda *a, **k: SimpleNamespace(returncode=51, stdout="", stderr="denied"))
        with self.assertRaises(keyring.KeyringError):
            kc.get()
        with self.assertRaises(keyring.KeyringError):
            kc.set("x")


class FakeWinreg:
    HKEY_CURRENT_USER = "HKCU"
    KEY_SET_VALUE = 2
    REG_SZ = 1

    def __init__(self):
        self.values = {}

    def OpenKey(self, root, key, reserved, access):
        assert (root, key) == ("HKCU", autostart.RUN_KEY)
        fake = self

        class Key:
            def __enter__(self):
                return fake

            def __exit__(self, *a):
                return False
        return Key()

    def SetValueEx(self, k, name, reserved, kind, value):
        self.values[name] = value

    def DeleteValue(self, k, name):
        if name not in self.values:
            raise FileNotFoundError(name)
        del self.values[name]


class AutostartTests(unittest.TestCase):
    def test_launch_command(self):
        self.assertEqual(autostart.launch_command("linux", frozen=False, which=lambda n: "/usr/bin/calendula"),
                         ["calendula", "--background"])
        cmd = autostart.launch_command("macos", frozen=False, which=lambda n: None, python="/usr/bin/python3")
        self.assertEqual(cmd[0], "/usr/bin/python3")
        self.assertEqual(cmd[-1], "--background")
        self.assertIn("calendula.__main__", cmd[2])
        self.assertEqual(autostart.launch_command("windows", frozen=True)[1:], ["--background"])

    def test_linux_desktop_file(self):
        with tempfile.TemporaryDirectory() as d:
            env = {"XDG_CONFIG_HOME": d}
            autostart._linux_set(True, ["calendula", "--background"], env)
            f = Path(d) / "autostart/calendula.desktop"
            self.assertIn("Exec=calendula --background\n", f.read_text())
            autostart._linux_set(False, ["calendula", "--background"], env)
            self.assertFalse(f.exists())

    def test_macos_launch_agent(self):
        with tempfile.TemporaryDirectory() as d:
            cmd = ["/Applications/Calendula.app/Contents/MacOS/Calendula", "--background"]
            autostart._macos_set(True, cmd, home=d)
            f = Path(d) / "Library/LaunchAgents/org.calendula.Calendula.plist"
            with open(f, "rb") as fh:
                data = plistlib.load(fh)
            self.assertEqual(data["ProgramArguments"], cmd)
            self.assertTrue(data["RunAtLoad"])
            autostart._macos_set(False, cmd, home=d)
            self.assertFalse(f.exists())

    def test_windows_run_key(self):
        reg = FakeWinreg()
        autostart._windows_set(True, [r"C:\Program Files\Calendula\Calendula.exe", "--background"], reg)
        self.assertEqual(reg.values["Calendula"], r'"C:\Program Files\Calendula\Calendula.exe" --background')
        autostart._windows_set(False, [], reg)
        self.assertNotIn("Calendula", reg.values)
        autostart._windows_set(False, [], reg)   # already gone: no error


if __name__ == "__main__":
    unittest.main()
