# Launcher runtime notices

The launcher uses dynamically linked Qt 6.8.3 and Qt for Python 6.8.3
(PySide6 Essentials and Shiboken) under LGPL-3.0. Keep the libraries and
plugins replaceable and retain their notices. The exact upstream source and
component notices are available here.

- [Qt 6.8.3 source release](https://download.qt.io/archive/qt/6.8/6.8.3/single/)
- [Qt for Python 6.8.3 source release](https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.8.3-src/)
- [Qt licensing and component notices](https://doc.qt.io/qt-6/licensing.html)
- [Qt for Python license terms](https://doc.qt.io/qtforpython-6/licenses.html)

The archive contains CPython and the PyInstaller bootloader. See the
included CPython license and PyInstaller's license with its distribution
exception. The packaging script copies license files provided by the
packaging dependencies. Platform support libraries retain their respective
upstream licenses.

Before redistributing a launcher archive, review the notices for all
included platform libraries, make corresponding source available to
recipients as required, and retain the license texts and upstream notices.
The setup project is distributed under the MIT license.
