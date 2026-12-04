"""Start Calendula hidden at login ("calendula --background"), so reminders work.

  linux    ~/.config/autostart/calendula.desktop
  macos    ~/Library/LaunchAgents/org.calendula.Calendula.plist
  windows  HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run, value "Calendula"
"""

import os
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

from . import OS

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
LAUNCH_AGENT = "org.calendula.Calendula"
_SRC_ROOT = Path(__file__).resolve().parent.parent.parent   # folder that holds the calendula package


def launch_command(os_name=OS, frozen=None, which=shutil.which, python=None):
    """The command line that starts Calendula in the background, as a list."""
    frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    if frozen:                                    # PyInstaller / Briefcase bundle: the app is the executable
        return [sys.executable, "--background"]
    if os_name == "linux" and which("calendula"):  # installed from the .deb
        return ["calendula", "--background"]
    py = python or sys.executable
    if os_name == "windows":                      # pythonw.exe: no console window at login
        w = Path(py).with_name("pythonw.exe")
        if w.is_file():
            py = str(w)
    boot = (f"import sys; sys.path.insert(0, {str(_SRC_ROOT)!r}); "
            "from calendula.__main__ import main; sys.exit(main())")
    return [py, "-c", boot, "--background"]


# -- linux ------------------------------------------------------------------------------------
def _desktop_file(env=None, home=None):
    env = os.environ if env is None else env
    base = Path(env.get("XDG_CONFIG_HOME") or (Path(home) if home else Path.home()) / ".config")
    return base / "autostart" / "calendula.desktop"


def _linux_set(enabled, cmd, env=None, home=None):
    path = _desktop_file(env, home)
    if enabled:
        path.parent.mkdir(parents=True, exist_ok=True)
        exec_line = " ".join(cmd) if cmd[0] == "calendula" else subprocess.list2cmdline(cmd)
        path.write_text(
            "[Desktop Entry]\nType=Application\nName=Calendula\n"
            f"Exec={exec_line}\n"
            "Icon=calendula\nX-GNOME-Autostart-enabled=true\nNoDisplay=false\n"
            "Comment=Calendar reminders\n")
    elif path.exists():
        path.unlink()


# -- macos ------------------------------------------------------------------------------------
def _plist_file(home=None):
    return (Path(home) if home else Path.home()) / "Library" / "LaunchAgents" / f"{LAUNCH_AGENT}.plist"


def _macos_set(enabled, cmd, home=None):
    path = _plist_file(home)
    if enabled:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "wb") as f:
            plistlib.dump({"Label": LAUNCH_AGENT, "ProgramArguments": cmd, "RunAtLoad": True,
                           "ProcessType": "Interactive"}, f)
    elif path.exists():
        path.unlink()


# -- windows ----------------------------------------------------------------------------------
def _windows_set(enabled, cmd, winreg=None):
    if winreg is None:
        import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if enabled:
            winreg.SetValueEx(k, "Calendula", 0, winreg.REG_SZ, subprocess.list2cmdline(cmd))
        else:
            try:
                winreg.DeleteValue(k, "Calendula")
            except FileNotFoundError:
                pass


def set_autostart(enabled, os_name=OS):
    cmd = launch_command(os_name)
    if os_name == "macos":
        _macos_set(enabled, cmd)
    elif os_name == "windows":
        _windows_set(enabled, cmd)
    else:
        _linux_set(enabled, cmd)
