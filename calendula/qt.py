"""One import point for Qt, so the UI runs on PyQt6 or PySide6.

  Linux (.deb)      PyQt6 from apt (python3-pyqt6): Ubuntu/Mint do not package PySide6
  Windows / macOS   PySide6, bundled with the app

CALENDULA_QT=pyqt6 or CALENDULA_QT=pyside6 picks one; otherwise the platform's preferred binding is tried
first and the other one second. UI code imports from here only, never from PyQt6/PySide6 directly:

  from ..qt import QtCore, QtGui, QtWidgets, Signal, Qt, flag
"""

import os
import sys

_order = ["PySide6", "PyQt6"] if sys.platform in ("win32", "darwin") else ["PyQt6", "PySide6"]
_want = os.environ.get("CALENDULA_QT", "").lower()
if _want in ("pyqt6", "pyside6"):
    _order = ["PyQt6" if _want == "pyqt6" else "PySide6"]

_errors = []
for _name in _order:
    try:
        if _name == "PyQt6":
            from PyQt6 import QtCore, QtGui, QtWidgets, QtNetwork
            Signal = QtCore.pyqtSignal
        else:
            from PySide6 import QtCore, QtGui, QtWidgets, QtNetwork
            Signal = QtCore.Signal
        BINDING = _name
        break
    except ImportError as e:
        _errors.append(f"{_name}: {e}")
else:
    raise ImportError("Calendula needs PyQt6 or PySide6 (" + "; ".join(_errors) + ")")

Qt = QtCore.Qt


def flag(*flags):
    """OR Qt flags of different enum types into the int that QPainter.drawText and friends take.
    (PyQt6 refuses to mix Qt.AlignmentFlag with Qt.TextFlag directly.)"""
    out = 0
    for f in flags:
        out |= f if isinstance(f, int) else f.value
    return out
