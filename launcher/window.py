"""Qt Widgets interface for setup, settings and local process diagnostics."""
import json
from pathlib import Path
import shutil
import sys
import time

from PySide6.QtCore import QProcess, QProcessEnvironment, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QFontDatabase
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
    QFrame, QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMessageBox,
    QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QTabWidget,
    QVBoxLayout, QWidget,
)

from nfshp2 import (
    DISC_SERIAL, MANAGED_ENV, Preferences, SettingsError, parse_settings, profile,
    settings_bytes, settings_revision, split_display, validate_runner_args, write_settings,
)

THEME = """
QWidget { color: #e8e8ea; background: #17181b; font-size: 14px; }
QLabel#title { font-size: 27px; font-weight: 700; }
QLabel#subtitle { color: #ffad58; font-weight: 600; font-size: 14px; }
QLabel#hint { color: #b8b9bf; }
QLabel#status { color: #ffad58; font-weight: 600; }
QLabel#error { color: #ffad9d; font-weight: 600; }
QFrame#separator { background: #37383d; max-height: 1px; }
QTabWidget::pane { border: 1px solid #3b3c41; }
QTabBar::tab { background: #222328; border-bottom: 2px solid transparent; padding: 8px 12px; }
QTabBar::tab:selected { border-bottom-color: #ffad58; color: #ffbf7d; }
QTabBar::tab:!selected:hover { background: #2f3036; }
QPushButton, QComboBox, QLineEdit, QPlainTextEdit {
    border: 1px solid #505158; border-radius: 5px; background: #232429; padding: 5px 9px;
}
QPushButton { min-height: 24px; font-weight: 600; }
QPushButton:hover { background: #33343a; }
QPushButton#play { background: #ffad58; color: #23180e; min-width: 115px; font-size: 16px; }
QPushButton#play:hover { background: #ffc184; }
QPushButton:disabled, QPushButton#play:disabled { background: #222328; color: #929298; }
QPushButton:focus, QComboBox:focus, QLineEdit:focus { border-color: #ffbd7b; }
QCheckBox { padding: 2px; spacing: 8px; }
QProgressBar { min-height: 4px; max-height: 4px; border: 0; background: #35363b; }
QProgressBar::chunk { background: #ffad58; }
"""


def label(text="", style=""):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setWordWrap(True)
    if style:
        widget.setObjectName(style)
    return widget


def button(text, callback):
    widget = QPushButton(text)
    widget.clicked.connect(callback)
    return widget


class Launcher(QMainWindow):
    def __init__(self, setup):
        super().__init__()
        self.setup = setup
        self.prefs = Preferences()
        self.snapshot = b""
        self.ready_state = False
        self.config_valid = True
        self.validated = False
        self.loading = False
        self.pending_image = None
        self.action = None
        self.phase = None
        self.process = None
        self.buffer = b""
        self.cancelled = False
        self.closing = False
        self.account = setup.data / "ra-credentials"
        self.checks = {}
        self.selectors = {}
        self.setWindowTitle("Hot Pursuit 2 Recomp")
        self.setStyleSheet(THEME)
        self.resize(830, 710)
        self.setMinimumSize(710, 520)
        self.create_widgets()
        self.reload()

    def create_widgets(self):
        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(20, 14, 20, 14)
        layout.setSpacing(10)
        layout.addWidget(label("Hot Pursuit 2", "title"))
        layout.addWidget(label("PS2 Recompilation", "subtitle"))
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 3)
        self.general_tab()
        self.graphics_tab()
        self.controls_tab()
        self.gameplay_tab()
        self.achievements_tab()
        self.advanced_tab()

        status_row = QHBoxLayout()
        self.message = label("", "status")
        self.cancel_button = button("Cancel", self.stop)
        status_row.addWidget(self.message, 1)
        status_row.addWidget(self.cancel_button)
        layout.addLayout(status_row)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        layout.addWidget(self.progress)

        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        self.output.setPlaceholderText("Build and game output appear here.")
        self.output.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.output.document().setMaximumBlockCount(3000)
        self.output.setMinimumHeight(86)
        layout.addWidget(self.output, 2)

        footer = QHBoxLayout()
        self.build_hint = label("", "hint")
        self.build_button = button("Build", lambda: self.start("build"))
        self.play_button = button("Play", lambda: self.start("play"))
        self.play_button.setObjectName("play")
        footer.addWidget(self.build_hint, 1)
        footer.addWidget(self.build_button)
        footer.addWidget(self.play_button)
        layout.addLayout(footer)

    def form(self, name):
        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        page = QWidget()
        form = QFormLayout(page)
        form.setContentsMargins(16, 13, 16, 13)
        form.setHorizontalSpacing(17)
        form.setVerticalSpacing(9)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        scroll.setWidget(page)
        self.tabs.addTab(scroll, name)
        return form

    def general_tab(self):
        form = self.form("Setup")
        self.image_path = label("No disc selected")
        self.image_path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.disc_revision = label("Waiting for a disc image")
        form.addRow("Original PS2 ISO", self.image_path)
        form.addRow("", button("Choose ISO…", self.choose_image))
        form.addRow("Disc revision", self.disc_revision)
        self.profile_name = label()
        form.addRow("Build profile", self.profile_name)
        self.boolean(form, "multilanguage", "Unlock the language menu", "Builds a profile with the original in-game language choices.")
        form.addRow("Data folder", label(str(self.setup.data), "hint"))

    def graphics_tab(self):
        form = self.form("Graphics")
        self.display = QComboBox()
        self.display.addItem("Windowed", False)
        self.display.addItem("Borderless fullscreen", True)
        self.display.currentIndexChanged.connect(self.display_changed)
        form.addRow("Display", self.display)
        renderer = [("Automatic", ""), ("Vulkan", "vulkan")]
        if self.setup.windows:
            renderer.append(("Direct3D 12", "dx12"))
        self.selector(form, "PS2_GPU_BACKEND", "Graphics API", renderer)
        self.selector(form, "PS2_SCALE", "Internal resolution", [
            ("Use in-game setting", ""), ("1×", "1"), ("2×", "2"), ("3×", "3"), ("4×", "4"),
        ])
        self.boolean(form, "widescreen", "Widescreen (16:9)", "Applies the widescreen and HUD patches at build time.")
        self.boolean(form, "performance", "Reduce graphics workload")

    def controls_tab(self):
        form = self.form("Controls")
        self.boolean(form, "modern_controls", "Add analog trigger layouts", "Builds controller setups E–H. Select a layout in the game’s Controller menu.")
        self.keyboard = QCheckBox("Allow keyboard input while a gamepad is connected")
        self.keyboard.toggled.connect(lambda enabled: self.store_env("PS2_KEYBOARD_WITH_PAD", "1" if enabled else "0"))
        form.addRow(self.keyboard)
        wheel = "Use an SDL mapping for your wheel if its axes or buttons differ."
        if self.setup.windows:
            wheel = "Use a custom SDL wheel mapping on Windows. Built-in mappings require PS2_WHEEL_PREVIEW=1."
        form.addRow(label("Connect an SDL-compatible controller before playing. " + wheel, "hint"))

    def gameplay_tab(self):
        form = self.form("Gameplay")
        self.boolean(form, "nointro", "Skip startup movies")
        self.boolean(form, "no_catchup", "Disable opponent catchup")
        self.boolean(form, "speed_boost", "Enable speed boost for all cars")
        form.addRow(label("The optional gameplay patches use separate memory cards and disable RetroAchievements.", "hint"))

    def achievements_tab(self):
        form = self.form("Achievements")
        if self.setup.windows:
            form.addRow(label("RetroAchievements is available in the Linux runner.", "hint"))
            return
        self.boolean(form, "achievements", "Enable casual achievements")
        self.account_status = label()
        form.addRow("Account", self.account_status)
        form.addRow("", button("Sign in…", self.sign_in))

    def advanced_tab(self):
        form = self.form("Advanced")
        self.argument_box = QPlainTextEdit()
        self.argument_box.setPlaceholderText("One argument or value per line")
        self.argument_box.setFixedHeight(84)
        form.addRow("Runner arguments", self.argument_box)
        form.addRow("", button("Save arguments", self.save_arguments))
        paths = QHBoxLayout()
        paths.addWidget(button("Open data folder", lambda: self.open_folder(self.setup.data)))
        paths.addWidget(button("Open runner logs", self.open_run_logs))
        form.addRow(paths)
        controls = QHBoxLayout()
        self.rebuild_button = button("Rebuild profile", lambda: self.start("rebuild"))
        controls.addWidget(self.rebuild_button)
        controls.addWidget(button("Reload settings", self.reload))
        controls.addWidget(button("Reset settings…", self.reset))
        form.addRow(controls)

    def boolean(self, form, key, text, hint=None):
        check = QCheckBox(text)
        check.toggled.connect(lambda on: self.store_option(key, on))
        self.checks[key] = check
        form.addRow(check)
        if hint:
            form.addRow(label(hint, "hint"))

    def selector(self, form, key, title, items):
        combo = QComboBox()
        for title_text, value in items:
            combo.addItem(title_text, value)
        combo.currentIndexChanged.connect(lambda: self.store_env(key, combo.currentData()))
        self.selectors[key] = combo
        form.addRow(title, combo)

    def set_message(self, message, error=False):
        self.message.setText(message)
        self.message.setObjectName("error" if error else "status")
        self.message.style().unpolish(self.message)
        self.message.style().polish(self.message)

    def reload(self):
        try:
            path = self.setup.settings
            self.snapshot = settings_bytes(path)
            self.prefs = parse_settings(self.snapshot.decode("utf-8-sig"), path)
            self.config_valid = True
        except (SettingsError, OSError, UnicodeError) as error:
            self.config_valid = False
            self.validated = False
            self.set_message(str(error) + " Fix the file and reload, or reset settings in Advanced.", error=True)
            self.refresh()
            return
        self.load_controls()
        self.validated = False
        self.ready_state = False
        self.set_message("Choose your original US PS2 disc image.")
        self.refresh()
        if self.prefs.image:
            self.inspect(self.prefs.image)

    def load_controls(self):
        self.loading = True
        for key, check in self.checks.items():
            check.setChecked(self.prefs.options[key])
        for key, combo in self.selectors.items():
            current = self.prefs.variables.get(key, "").lower()
            if current == "d3d12":
                current = "dx12"
            combo.setCurrentIndex(max(0, combo.findData(current)))
        self.keyboard.setChecked(self.prefs.variables.get("PS2_KEYBOARD_WITH_PAD") == "1")
        try:
            display, arguments = split_display(self.prefs.arguments)
        except SettingsError:
            display, arguments = [], self.prefs.arguments
        self.display.setCurrentIndex(int("--fullscreen" in display))
        self.argument_box.setPlainText("\n".join(arguments))
        self.loading = False

    def persist(self):
        if self.loading or not self.config_valid:
            return False
        try:
            path = self.setup.settings
            validate_runner_args(self.prefs.arguments)
            self.snapshot = write_settings(path, self.prefs, expected=settings_revision(self.snapshot))
        except (SettingsError, OSError) as error:
            self.set_message(str(error), error=True)
            return False
        self.refresh()
        return True

    def store_option(self, key, value):
        if not self.loading:
            old = self.prefs.options[key]
            self.prefs.options[key] = value
            if not self.persist():
                self.prefs.options[key] = old
                self.load_controls()
            elif profile(self.prefs.options) != self.profile_before_change(key, old):
                self.ready_state = False
                self.refresh()
                if self.validated:
                    self.start("probe")

    def profile_before_change(self, key, old):
        return profile({**self.prefs.options, key: old})

    def store_env(self, key, value):
        if not self.loading:
            if value not in MANAGED_ENV[key]:
                self.set_message(f"Unsupported value for {key}.", error=True)
                return
            old = self.prefs.variables.copy()
            if value:
                self.prefs.variables[key] = value
            else:
                self.prefs.variables.pop(key, None)
            if not self.persist():
                self.prefs.variables = old
                self.load_controls()

    def display_changed(self):
        if self.loading:
            return
        old = self.prefs.arguments
        try:
            _, self.prefs.arguments = split_display(old)
        except SettingsError as error:
            self.set_message(str(error), error=True)
            return
        if self.display.currentData():
            self.prefs.arguments.insert(0, "--fullscreen")
        if not self.persist():
            self.prefs.arguments = old
            self.load_controls()

    def save_arguments(self):
        old = self.prefs.arguments
        args = [line.strip() for line in self.argument_box.toPlainText().splitlines() if line.strip()]
        try:
            display, _ = split_display(old)
            display_in_editor, _ = split_display(args)
            if display_in_editor:
                raise SettingsError("Choose the display mode on the Graphics tab.")
            validate_runner_args(args)
        except SettingsError as error:
            self.set_message(str(error), error=True)
            return False
        self.prefs.arguments = display + args
        if self.prefs.arguments == old:
            return True
        if self.persist():
            self.set_message("Runner arguments saved.")
            return True
        self.prefs.arguments = old
        return False

    def reset(self):
        if QMessageBox.question(self, "Reset play settings", "Reset settings to their defaults? A copy of play.conf will be kept.") != QMessageBox.StandardButton.Yes:
            return
        path = self.setup.settings
        try:
            if path.exists():
                shutil.copy2(path, path.with_name(f"play.conf.backup-{time.time_ns()}"))
            self.snapshot = settings_bytes(path)
            self.prefs = Preferences(image=self.prefs.image if self.config_valid else None)
            self.config_valid = True
            if self.persist():
                self.load_controls()
                self.ready_state = False
                self.set_message("Settings reset. Save games are in the data folder.")
        except OSError as error:
            self.set_message(str(error), error=True)
        self.refresh()

    def choose_image(self):
        start = str(self.prefs.image.parent) if self.prefs.image else str(Path.home())
        path, _ = QFileDialog.getOpenFileName(self, "Choose your PS2 disc image", start, "PS2 disc images (*.iso *.ISO)")
        if path:
            self.inspect(Path(path))

    def inspect(self, path):
        self.pending_image = path
        self.start("inspect", str(path))

    def refresh(self):
        busy = self.process is not None
        ready = self.config_valid and self.validated and self.ready_state
        self.tabs.setEnabled(not busy)
        for name in ("Setup", "Graphics", "Controls", "Gameplay", "Achievements"):
            index = next(i for i in range(self.tabs.count()) if self.tabs.tabText(i) == name)
            self.tabs.setTabEnabled(index, self.config_valid)
        if not self.config_valid:
            self.tabs.setCurrentIndex(self.tabs.count() - 1)
        self.image_path.setText(str(self.prefs.image) if self.prefs.image else "No disc selected")
        self.disc_revision.setText(f"{DISC_SERIAL} · US · CRC 1D2818AF" if self.validated else "Waiting for a verified disc")
        self.profile_name.setText(profile(self.prefs.options))
        self.build_hint.setText("Ready to play" if ready else "Build required" if self.validated else "Original US PS2 ISO required")
        self.play_button.setEnabled(self.config_valid and self.validated and not busy)
        self.build_button.setEnabled(self.config_valid and self.validated and not ready and not busy)
        self.rebuild_button.setEnabled(self.config_valid and self.validated and not busy)
        self.cancel_button.setVisible(busy and self.phase != "running")
        self.progress.setVisible(busy and self.phase != "running")
        if not self.setup.windows:
            self.account_status.setText("Signed in" if self.account.is_file() else "Signed out")

    def start(self, action, *arguments, secret=None):
        if self.process:
            return
        if action in ("play", "build", "rebuild") and not self.save_arguments():
            return
        self.action, self.phase = action, None
        self.buffer = b""
        self.operation_error = None
        self.cancelled = False
        if action in ("build", "rebuild"):
            self.ready_state = False
        if action != "probe":
            self.output.clear()
        self.set_message({
            "inspect": "Validating the disc…", "login": "Signing in…",
            "build": "Preparing build…", "rebuild": "Preparing rebuild…", "play": "Preparing game…",
            "probe": "Checking the installed profile…",
        }[action])
        self.process = process = QProcess(self)
        process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        environment = QProcessEnvironment.systemEnvironment()
        environment.insert("NFSHP2_DATA", str(self.setup.data))
        environment.insert("NFSHP2_UPSTREAM", str(self.setup.upstream))
        process.setProcessEnvironment(environment)
        process.readyReadStandardOutput.connect(self.read_output)
        process.finished.connect(self.finished)
        process.errorOccurred.connect(self.process_error)
        process.started.connect(lambda: self.send_request(process, secret))
        python_args = [] if getattr(sys, "frozen", False) else [str(Path(__file__).with_name("main.py"))]
        process.start(sys.executable, [*python_args, "--worker", "--supervised", action, *arguments])
        self.refresh()

    def send_request(self, process, secret):
        request = {"revision": settings_revision(self.snapshot)}
        if secret is not None:
            request["credentials"] = secret
        process.write((json.dumps(request) + "\n").encode("utf-8"))
        if secret is not None:
            secret.clear()

    def sign_in(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Sign in to RetroAchievements")
        form = QFormLayout(dialog)
        username, password = QLineEdit(), QLineEdit()
        password.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("Username", username)
        form.addRow("Password", password)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            secret = [username.text(), password.text()]
            password.clear()
            self.start("login", secret=secret)

    def read_output(self):
        process = self.process
        chunk = bytes(process.read(256 * 1024))
        lines = (self.buffer + chunk).split(b"\n")
        self.buffer = lines.pop()[-16 * 1024:]
        ordinary = []

        def flush():
            if ordinary:
                self.output.appendPlainText("\n".join(ordinary))
                ordinary.clear()

        for index, line in enumerate(lines):
            if line.startswith((b"@nfshp2 ", b"== ")):
                flush()
                self.handle_line(line)
            elif len(lines) - index <= 2000:
                ordinary.append(line[-16 * 1024:].decode("utf-8", errors="replace").rstrip("\r"))
        flush()
        if process.bytesAvailable():
            QTimer.singleShot(0, lambda: self.read_output() if self.process is process else None)

    def handle_line(self, raw):
        line = raw.decode("utf-8", errors="replace").rstrip("\r")
        details = None
        if line.startswith("@nfshp2 "):
            try:
                message = json.loads(line.removeprefix("@nfshp2 "))
                if isinstance(message, dict) and isinstance(message.get("phase"), str):
                    details = message
            except ValueError:
                pass
        if details:
            if details["phase"] == "readiness":
                self.ready_state = bool(details.get("ready"))
                self.refresh()
                return
            self.phase = details["phase"]
            if self.phase == "running":
                self.set_message("Game is running. Quit from the game to return here.")
            elif self.phase == "building":
                self.ready_state = False
                self.set_message("Building the selected profile…")
            elif self.phase == "error":
                self.operation_error = str(details.get("message", "The launcher worker reported an error."))
                self.output.appendPlainText(self.operation_error)
            self.refresh()
        else:
            self.output.appendPlainText(line)
            if self.phase == "building" and line.startswith("== "):
                self.set_message(line[3:])

    def process_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.operation_error = self.process.errorString()
            self.finished(1, QProcess.ExitStatus.CrashExit)

    def finished(self, exit_code, exit_status):
        # Drain the remaining chunks while retaining a bounded display buffer.
        while self.process.bytesAvailable():
            self.read_output()
        if self.buffer:
            self.handle_line(self.buffer)
        self.process.deleteLater()
        self.process = None
        if self.cancelled:
            self.set_message("Operation cancelled. You can try again.")
        elif exit_code or exit_status == QProcess.ExitStatus.CrashExit:
            self.set_message(self.operation_error or f"{self.action.title()} exited with code {exit_code}. See the output.", error=True)
        elif self.action == "inspect" and self.phase == "validated":
            previous = self.prefs.image
            self.prefs.image = self.pending_image
            if self.prefs.image == previous or self.persist():
                self.validated = True
                self.ready_state = False
                self.set_message("Disc verified. Review your settings, then choose Play.")
            else:
                self.prefs.image = previous
        elif self.action == "probe":
            self.set_message("Ready to play." if self.ready_state else "Build the selected profile or choose Play.")
        elif self.action == "login":
            self.set_message("Signed in to RetroAchievements.")
        elif self.action == "play":
            self.set_message("Game closed.")
        else:
            self.set_message("Build complete. Ready to play.")
        self.refresh()
        if self.closing:
            QTimer.singleShot(0, self.close)
        elif self.action == "inspect" and self.validated and not exit_code and not self.cancelled:
            QTimer.singleShot(0, lambda: self.start("probe"))

    def stop(self):
        if self.process and self.phase != "running":
            self.cancelled = True
            self.process.closeWriteChannel()

    def open_folder(self, path):
        if not path.is_dir():
            self.set_message("That folder will be created during setup or play.", error=True)
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def open_run_logs(self):
        self.open_folder(self.setup.game_dir(self.prefs.options) / "logs")

    def closeEvent(self, event):
        if self.process:
            event.ignore()
            if self.phase == "running":
                self.set_message("Quit from the game before closing the launcher.")
            else:
                self.closing = True
                self.stop()
        else:
            event.accept()
