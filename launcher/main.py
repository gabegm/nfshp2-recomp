"""Hot Pursuit 2 desktop launcher entry point."""
import os
from pathlib import Path
import tempfile
import sys

ROOT = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(Path(__file__).resolve().parent)]

import worker


def main():
    if sys.argv[1:2] == ["--worker"]:
        return worker.main(ROOT, sys.argv[2:])
    from PySide6.QtCore import QLockFile, QTimer
    from PySide6.QtWidgets import QApplication, QMessageBox
    from nfshp2 import Installation
    from window import Launcher
    from version_info import VERSION_FILE, read_metadata

    app = QApplication([sys.argv[0]])
    app.setApplicationName("Hot Pursuit 2 Recomp")
    app.setStyle("Fusion")
    try:
        smoke = sys.argv[1:] == ["--smoke-test"]
        if smoke:
            import ssl

            context = ssl.create_default_context()
            if not context.get_ciphers():
                return 1
            temporary = tempfile.TemporaryDirectory(prefix="nfshp2-launcher-smoke-")
            setup = Installation(root=ROOT, env={**os.environ, "NFSHP2_DATA": temporary.name})
        else:
            setup = Installation(root=ROOT)
            setup.data.mkdir(parents=True, exist_ok=True)
            lock = QLockFile(str(setup.data / "graphical-launcher.lock"))
            lock.setStaleLockTime(0)
            if not lock.tryLock(0):
                QMessageBox.warning(None, app.applicationName(), "The launcher is already open or the data folder is locked.")
                return 1
        window = Launcher(setup)
        metadata = read_metadata(ROOT / VERSION_FILE)
        version = metadata["version"]
        commit = metadata["commit"]
        caption = f"{version} ({commit[:12]})" if commit else version
        app.setApplicationVersion(version)
        window.setWindowTitle(f"Hot Pursuit 2 Recomp · {caption}")
        window.show()
        if smoke:
            # Exercise the worker pipes too, even in the frozen Windows build.
            window.inspect(setup.data / "missing disc é.iso")

            def smoke_result():
                if window.process is not None:
                    return
                message = window.operation_error or ""
                if window.action == "inspect" and "unpacked PS2 .iso" in message:
                    window.start("build")
                elif window.action == "build" and "Choose and validate an ISO" in message:
                    app.exit(0)
                else:
                    app.exit(1)

            timer = QTimer()
            timer.timeout.connect(smoke_result)
            timer.start(50)
            QTimer.singleShot(12000, lambda: app.exit(1))
        return app.exec()
    except OSError as error:
        QMessageBox.critical(None, app.applicationName(), str(error))
        return 1


if __name__ == "__main__":
    sys.exit(main())
