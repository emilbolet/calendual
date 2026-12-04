"""The local time zone as an IANA name ("Europe/Zurich"), which the Infomaniak API wants.

  any OS   $TZ when it holds an IANA name
  linux    /etc/localtime symlink, then /etc/timezone
  macos    /etc/localtime symlink (-> /var/db/timezone/zoneinfo/Europe/Zurich)
  windows  the tzlocal package if it is bundled, else the registry's Windows zone name mapped to IANA

Python on Windows has no zone database: bundle the `tzdata` package there, or ZoneInfo() fails.
"""

import os
from pathlib import Path

from . import OS

# Windows zone id -> IANA, from CLDR windowsZones.xml (territory "001"), but with current canonical names
# (Europe/Kyiv, not Europe/Kiev): Ubuntu 24.04 moved the old aliases to tzdata-legacy. Covers the zones
# people actually use; an unknown one falls back to UTC. Windows only names a region ("Romance Standard
# Time"), so a user in Copenhagen gets Europe/Paris: same rules, different city.
WINDOWS_TO_IANA = {
    "UTC": "Etc/UTC",
    "GMT Standard Time": "Europe/London",
    "Greenwich Standard Time": "Atlantic/Reykjavik",
    "W. Europe Standard Time": "Europe/Berlin",
    "Central Europe Standard Time": "Europe/Budapest",
    "Romance Standard Time": "Europe/Paris",
    "Central European Standard Time": "Europe/Warsaw",
    "E. Europe Standard Time": "Europe/Chisinau",
    "FLE Standard Time": "Europe/Kyiv",
    "GTB Standard Time": "Europe/Bucharest",
    "Belarus Standard Time": "Europe/Minsk",
    "Kaliningrad Standard Time": "Europe/Kaliningrad",
    "Russian Standard Time": "Europe/Moscow",
    "Russia Time Zone 3": "Europe/Samara",
    "Turkey Standard Time": "Europe/Istanbul",
    "Azores Standard Time": "Atlantic/Azores",
    "Cape Verde Standard Time": "Atlantic/Cape_Verde",
    "Morocco Standard Time": "Africa/Casablanca",
    "W. Central Africa Standard Time": "Africa/Lagos",
    "South Africa Standard Time": "Africa/Johannesburg",
    "Egypt Standard Time": "Africa/Cairo",
    "E. Africa Standard Time": "Africa/Nairobi",
    "Israel Standard Time": "Asia/Jerusalem",
    "Jordan Standard Time": "Asia/Amman",
    "Middle East Standard Time": "Asia/Beirut",
    "Arab Standard Time": "Asia/Riyadh",
    "Arabian Standard Time": "Asia/Dubai",
    "Iran Standard Time": "Asia/Tehran",
    "Caucasus Standard Time": "Asia/Yerevan",
    "Georgian Standard Time": "Asia/Tbilisi",
    "Azerbaijan Standard Time": "Asia/Baku",
    "Afghanistan Standard Time": "Asia/Kabul",
    "West Asia Standard Time": "Asia/Tashkent",
    "Ekaterinburg Standard Time": "Asia/Yekaterinburg",
    "Pakistan Standard Time": "Asia/Karachi",
    "India Standard Time": "Asia/Kolkata",
    "Sri Lanka Standard Time": "Asia/Colombo",
    "Nepal Standard Time": "Asia/Kathmandu",
    "Bangladesh Standard Time": "Asia/Dhaka",
    "Myanmar Standard Time": "Asia/Yangon",
    "SE Asia Standard Time": "Asia/Bangkok",
    "Singapore Standard Time": "Asia/Singapore",
    "China Standard Time": "Asia/Shanghai",
    "Taipei Standard Time": "Asia/Taipei",
    "North Asia East Standard Time": "Asia/Irkutsk",
    "Korea Standard Time": "Asia/Seoul",
    "Tokyo Standard Time": "Asia/Tokyo",
    "W. Australia Standard Time": "Australia/Perth",
    "Cen. Australia Standard Time": "Australia/Adelaide",
    "E. Australia Standard Time": "Australia/Brisbane",
    "AUS Eastern Standard Time": "Australia/Sydney",
    "New Zealand Standard Time": "Pacific/Auckland",
    "Hawaiian Standard Time": "Pacific/Honolulu",
    "Alaskan Standard Time": "America/Anchorage",
    "Pacific Standard Time": "America/Los_Angeles",
    "US Mountain Standard Time": "America/Phoenix",
    "Mountain Standard Time": "America/Denver",
    "Central Standard Time": "America/Chicago",
    "Central Standard Time (Mexico)": "America/Mexico_City",
    "Eastern Standard Time": "America/New_York",
    "SA Pacific Standard Time": "America/Bogota",
    "Atlantic Standard Time": "America/Halifax",
    "Newfoundland Standard Time": "America/St_Johns",
    "Pacific SA Standard Time": "America/Santiago",
    "Argentina Standard Time": "America/Argentina/Buenos_Aires",
    "E. South America Standard Time": "America/Sao_Paulo",
}


def _from_env(env):
    tz = env.get("TZ", "").lstrip(":")
    return tz if tz and "/" in tz else None


def _from_localtime_link(path="/etc/localtime"):
    try:
        link = os.readlink(path)
    except OSError:
        return None
    i = link.find("zoneinfo/")
    return link[i + len("zoneinfo/"):] if i >= 0 else None


def _from_etc_timezone(path="/etc/timezone"):
    try:
        return Path(path).read_text().strip() or None
    except OSError:
        return None


def _windows_zone_id():
    import winreg
    key = r"SYSTEM\CurrentControlSet\Control\TimeZoneInformation"
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as k:
        return winreg.QueryValueEx(k, "TimeZoneKeyName")[0]


def _from_tzlocal():
    try:
        import tzlocal   # optional, only if the Windows build bundles it
        return tzlocal.get_localzone_name() or None
    except Exception:
        return None


def _from_windows(zone_id_reader=_windows_zone_id):
    try:
        return WINDOWS_TO_IANA.get((zone_id_reader() or "").strip())
    except OSError:
        return None


def local_tz_name(os_name=OS, env=None):
    env = os.environ if env is None else env
    found = _from_env(env)
    if found:
        return found
    if os_name == "windows":
        return _from_tzlocal() or _from_windows() or "UTC"
    return _from_localtime_link() or (_from_etc_timezone() if os_name == "linux" else None) or "UTC"
