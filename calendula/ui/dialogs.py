"""Account (API token) and preferences dialogs."""

import threading

from .. import secrets
from ..api import InfomaniakAPI, ApiError, AuthError, NetworkError
from ..config import MANAGER_URL, TOKEN_HELP, TOKEN_SCOPES
from ..qt import QtCore, QtWidgets, Qt, Signal
from ..system.autostart import set_autostart
from .editor import REMINDERS, Combo
from .common import open_url, error_style


class AccountDialog(QtWidgets.QDialog):
    _checked = Signal(str, bool, str)   # token, ok, message: from the check thread to the UI thread

    def __init__(self, parent, on_connected):
        super().__init__(parent)
        self.setWindowTitle("Connect Infomaniak")
        self.setModal(True)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.on_connected = on_connected
        self.resize(560, 10)
        box = QtWidgets.QVBoxLayout(self)
        box.setContentsMargins(20, 20, 20, 16)
        box.setSpacing(12)
        intro = QtWidgets.QLabel(
            "Calendula talks to your kSuite calendar through the Infomaniak API. "
            "It needs a personal <b>API token</b>, which you create once:<br><br>"
            "1.&nbsp;&nbsp;Open the Infomaniak Manager and go to the <b>API tokens</b> page "
            "(in the Developer section).<br>"
            "2.&nbsp;&nbsp;Click <b>Create a token</b> and tick these scopes:<br>"
            f"&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;<tt>{TOKEN_SCOPES}</tt><br>"
            "3.&nbsp;&nbsp;Confirm with your password, then copy the token and paste it below.<br><br>"
            f"The token is kept in {secrets.where()}.")
        intro.setTextFormat(Qt.TextFormat.RichText)
        intro.setWordWrap(True)
        box.addWidget(intro)
        links = QtWidgets.QHBoxLayout()
        for label, url in (("Open Infomaniak Manager", MANAGER_URL), ("Infomaniak's guide to tokens", TOKEN_HELP)):
            b = QtWidgets.QPushButton(label)
            b.setAutoDefault(False)
            b.clicked.connect(lambda checked=False, u=url: open_url(u))
            links.addWidget(b)
        links.addStretch(1)
        box.addLayout(links)
        self.entry = QtWidgets.QLineEdit()
        self.entry.setEchoMode(QtWidgets.QLineEdit.EchoMode.Password)
        self.entry.setPlaceholderText("A token is already saved – paste a new one to replace it"
                                      if secrets.get_token() else "Paste your API token here")
        reveal = self.entry.addAction(self.style().standardIcon(QtWidgets.QStyle.StandardPixmap.SP_FileDialogContentsView),
                                      QtWidgets.QLineEdit.ActionPosition.TrailingPosition)
        reveal.setToolTip("Show / hide the token")
        reveal.triggered.connect(lambda: self.entry.setEchoMode(
            QtWidgets.QLineEdit.EchoMode.Normal if self.entry.echoMode() == QtWidgets.QLineEdit.EchoMode.Password
            else QtWidgets.QLineEdit.EchoMode.Password))
        box.addWidget(self.entry)
        srow = QtWidgets.QHBoxLayout()
        self.spinner = QtWidgets.QProgressBar()
        self.spinner.setRange(0, 0)          # busy indicator
        self.spinner.setFixedWidth(60)
        self.spinner.setTextVisible(False)
        self.spinner.hide()
        self.status = QtWidgets.QLabel("")
        self.status.setWordWrap(True)
        srow.addWidget(self.spinner)
        srow.addWidget(self.status, 1)
        box.addLayout(srow)
        bb = QtWidgets.QDialogButtonBox()
        self.connect_btn = bb.addButton("Connect", QtWidgets.QDialogButtonBox.ButtonRole.AcceptRole)
        self.connect_btn.setDefault(True)
        bb.addButton("Cancel", QtWidgets.QDialogButtonBox.ButtonRole.RejectRole)
        bb.accepted.connect(self._connect)
        bb.rejected.connect(self.reject)
        box.addWidget(bb)
        self._checked.connect(self._done)
        self.show()

    def _connect(self):
        token = self.entry.text().strip()
        if not token:
            self.status.setText("Please paste a token first.")
            return
        self.connect_btn.setEnabled(False)
        self.spinner.show()
        self.status.setText("Checking the token with Infomaniak…")
        threading.Thread(target=self._check, args=(token,), daemon=True).start()

    def _check(self, token):
        api = InfomaniakAPI(token)
        try:
            prof = api.profile()
            cals = api.calendars()
            msg, ok = f"Connected as {prof.get('email') or prof.get('display_name')}: {len(cals)} calendar(s) found.", True
        except AuthError as e:
            msg, ok = f"Infomaniak refused this token. Check that it has the scopes {TOKEN_SCOPES}. ({e})", False
        except NetworkError as e:
            msg, ok = f"Could not reach Infomaniak – are you online? ({e})", False
        except ApiError as e:
            msg, ok = f"Unexpected answer: {e}", False
        self._checked.emit(token, ok, msg)

    def _done(self, token, ok, msg):
        self.spinner.hide()
        self.connect_btn.setEnabled(True)
        self.status.setText(msg)
        if ok:
            where = secrets.set_token(token)
            if where == "file":
                self.status.setText(msg + "\n(No keyring found – the token was saved in a private file.)")
            self.on_connected()
            QtCore.QTimer.singleShot(1200, self.accept)


class PreferencesDialog(QtWidgets.QDialog):
    def __init__(self, win):
        super().__init__(win)
        self.setWindowTitle("Preferences")
        self.setModal(True)
        self.win = win
        s = win.settings
        self.resize(480, 10)
        form = QtWidgets.QFormLayout()
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(12)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)

        rem = Combo()
        for val, text in REMINDERS[1:]:
            rem.append(str(val), text)
        rem.set_active_id(str(s.get("default_reminder")))
        rem.currentIndexChanged.connect(
            lambda *a: (s.set("default_reminder", int(rem.active_id())), win.reminders_changed()))
        form.addRow("Default reminder", rem)

        ws = Combo()
        ws.append("0", "Monday")
        ws.append("6", "Sunday")
        ws.set_active_id(str(s.get("week_start")))
        ws.currentIndexChanged.connect(lambda *a: (s.set("week_start", int(ws.active_id())), win.week_start_changed()))
        form.addRow("Week starts on", ws)

        dh = QtWidgets.QSpinBox()
        dh.setRange(0, 12)
        dh.setValue(s.get("day_start_hour"))
        dh.valueChanged.connect(lambda v: s.set("day_start_hour", v))
        form.addRow("Scroll day view to (hour)", dh)

        si = QtWidgets.QSpinBox()
        si.setRange(1, 60)
        si.setValue(s.get("sync_interval"))
        si.valueChanged.connect(lambda v: s.set("sync_interval", v))
        form.addRow("Sync every (minutes)", si)

        bg = QtWidgets.QCheckBox("Keep running when closed (for reminders)")
        bg.setChecked(bool(s.get("run_in_background")))
        bg.toggled.connect(win.set_background)
        form.addRow("", bg)

        al = QtWidgets.QCheckBox("Start at login")
        al.setChecked(bool(s.get("start_at_login")))
        al.toggled.connect(self._autostart)
        form.addRow("", al)
        self.autostart_error = error_style(QtWidgets.QLabel(""))
        self.autostart_error.hide()
        form.addRow("", self.autostart_error)

        acc = QtWidgets.QPushButton("Change Infomaniak token…")
        acc.setAutoDefault(False)
        acc.clicked.connect(win.show_account)
        reset = QtWidgets.QPushButton("Re-download everything")
        reset.setAutoDefault(False)
        reset.setToolTip("Clears the local copy and fetches all calendars again. "
                         "Changes that have not been synced yet are lost.")
        reset.clicked.connect(self._reset)
        bb = QtWidgets.QHBoxLayout()
        bb.addWidget(acc)
        bb.addWidget(reset)
        bb.addStretch(1)
        close = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(self.reject)

        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(20, 20, 20, 16)
        outer.addLayout(form)
        line = QtWidgets.QFrame()
        line.setFrameShape(QtWidgets.QFrame.Shape.HLine)
        line.setFrameShadow(QtWidgets.QFrame.Shadow.Sunken)
        outer.addWidget(line)
        outer.addLayout(bb)
        outer.addWidget(close)

    def _autostart(self, on):
        try:
            set_autostart(on)
            self.win.settings.set("start_at_login", on)
            self.autostart_error.hide()
        except OSError as e:
            self.autostart_error.setText(f"Could not change the login item: {e}")
            self.autostart_error.show()

    def _reset(self, *a):
        pending = self.win.store.pending_count()
        msg = "Delete the local copy and download your calendars again?"
        if pending:
            msg += f"\n\n{pending} change(s) not synced yet will be lost."
        MB = QtWidgets.QMessageBox
        if MB.warning(self, "Re-download everything", msg, MB.StandardButton.Ok | MB.StandardButton.Cancel) \
                == MB.StandardButton.Ok:
            self.win.store.clear_all()
            self.win.data_changed()
            self.win.engine.request()
