#!/bin/sh
# Build calendula_<version>_all.deb  (run from the project root)
set -e
VERSION=$(python3 -c "import re;print(re.search(r'__version__ = \"(.+?)\"', open('calendula/__init__.py').read()).group(1))")
B=build/deb
rm -rf build
mkdir -p $B/DEBIAN $B/usr/bin $B/usr/lib/calendula $B/usr/share/applications \
         $B/usr/share/icons/hicolor/scalable/apps $B/usr/share/doc/calendula

cp -r calendula $B/usr/lib/calendula/
find $B/usr/lib/calendula -name __pycache__ -prune -exec rm -rf {} +

cat > $B/usr/bin/calendula <<'EOF'
#!/usr/bin/python3
import sys
sys.path.insert(0, "/usr/lib/calendula")
from calendula.__main__ import main
sys.exit(main())
EOF
chmod 755 $B/usr/bin/calendula

cat > $B/usr/share/applications/org.calendula.Calendula.desktop <<'EOF'
[Desktop Entry]
Type=Application
Name=Calendula
GenericName=Calendar
Comment=Calendar for Infomaniak kSuite with offline sync and kMeet meetings
Exec=calendula
Icon=calendula
Terminal=false
Categories=Office;Calendar;Qt;
Keywords=calendar;agenda;infomaniak;ksuite;kmeet;meeting;
StartupNotify=true
StartupWMClass=calendula
EOF

cp packaging/calendula.svg $B/usr/share/icons/hicolor/scalable/apps/calendula.svg
cp README.md $B/usr/share/doc/calendula/README.md
cat > $B/usr/share/doc/calendula/copyright <<'EOF'
Calendula – MIT License. Uses the Infomaniak public API.
EOF

SIZE=$(du -sk $B/usr | cut -f1)
cat > $B/DEBIAN/control <<EOF
Package: calendula
Version: $VERSION
Section: gnome
Priority: optional
Architecture: all
Installed-Size: $SIZE
Depends: python3 (>= 3.10), python3-pyqt6, libqt6svg6, python3-gi, gir1.2-notify-0.7, gir1.2-secret-1, python3-dateutil, tzdata
Recommends: gnome-keyring, qt6-gtk-platformtheme
Maintainer: Calendula <calendula@localhost>
Description: Calendar for Infomaniak kSuite with offline two-way sync
 A native calendar that keeps a local copy of your Infomaniak kSuite
 calendars, works offline, syncs changes both ways, sends desktop reminders,
 manages participants and creates kMeet video meetings.
EOF

cat > $B/DEBIAN/postinst <<'EOF'
#!/bin/sh
set -e
command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q -t /usr/share/icons/hicolor || true
command -v update-desktop-database >/dev/null && update-desktop-database -q /usr/share/applications || true
exit 0
EOF
chmod 755 $B/DEBIAN/postinst
cp $B/DEBIAN/postinst $B/DEBIAN/postrm

dpkg-deb --root-owner-group --build $B "build/calendula_${VERSION}_all.deb"
echo "built build/calendula_${VERSION}_all.deb"
