"""Operating-system services, so the rest of Calendula does not care where it runs.

Everything in here is free of GTK (and of any UI toolkit):

  paths      where settings, the database and the log live
  timezone   the local IANA time zone name
  keyring    the API token in the OS credential store
  autostart  "start at login"

Each module picks its implementation from OS ("linux", "macos" or "windows"). Functions take the
OS name (and environment, home folder, ...) as optional arguments so tests can run every variant
on any machine.
"""

import sys


def detect(platform=None):
    p = platform or sys.platform
    if p.startswith("win"):
        return "windows"
    if p == "darwin":
        return "macos"
    return "linux"   # Linux and the BSDs: freedesktop conventions


OS = detect()
