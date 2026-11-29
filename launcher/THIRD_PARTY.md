# Launcher runtime notices

The launcher uses dynamically linked Qt 6.8.3 and Qt for Python 6.8.3
(PySide6 Essentials and Shiboken) under LGPL-3.0. Keep the libraries and
plugins replaceable and retain their notices. The exact upstream source and
component notices are available here.

- [Qt 6.8.3 source release](https://download.qt.io/archive/qt/6.8/6.8.3/single/)
- [Qt for Python 6.8.3 source release](https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.8.3-src/)
- [Qt licensing and component notices](https://doc.qt.io/qt-6/licensing.html)
- [Qt for Python license terms](https://doc.qt.io/qtforpython-6/licenses.html)

The archive contains CPython and the PyInstaller bootloader. The recipe
also includes the OpenSSL 3 license when preparing packages for review.
The inventory identifies the files collected by PyInstaller and records
wheel or system-package metadata where it can establish provenance. See the
included CPython license and PyInstaller's license with its distribution
exception. The packaging script copies license files provided by the
packaging dependencies. Platform support libraries retain their respective
upstream licenses.

Before redistributing a launcher archive, review the notices for all
included platform libraries, make corresponding source available to
recipients as required, and retain the license texts and upstream notices.
The setup project is distributed under the MIT license.

## Redistribution gate

`python launcher/package.py --inspect ARCHIVE` checks the archive and its
file-level inventory. Add `--require-reviewed` to require an approved exact
third-party component fingerprint. The repository currently contains no
approved Windows or Linux fingerprints.

Before approving, inspect the exact archive and document the full component
inventory, component copyright notices and licence texts, corresponding
source access, Qt library replacement and relinking, system library terms,
and the provenance and redistribution terms of the MSVC runtimes on Windows.
Host packages or wheel metadata alone may leave some of these unresolved.
Keep the evidence accessible to recipients as required by the applicable
licences. Future reviewed approvals are represented in
`launcher/redistribution-approvals.json`, keyed by platform and component
fingerprint. The evidence fields are `inventory`, `notices`, `sourceAccess`,
`qtRelinking`, `systemLibraries` and `windowsRuntime`.
