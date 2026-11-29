"""Collect notices from exact upstream source releases used by portable builds."""
from importlib.metadata import distribution
import json
import os
from pathlib import Path
import platform
import shutil
import tarfile
import urllib.request
import zipfile

from inventory import sha256


QT_VERSION = "6.8.3"
PYTHON_VERSION = "3.13.12"
QT = f"https://download.qt.io/archive/qt/6.8/{QT_VERSION}/submodules"
PYTHON = f"https://www.python.org/ftp/python/{PYTHON_VERSION}"
PYTHON_WINDOWS = f"python-{PYTHON_VERSION}-embed-amd64.zip"
QT_MODULES = {
    "qtbase": "56001b905601bb9023d399f3ba780d7fa940f3e4861e496a7c490331f49e0b80",
    "qtimageformats": "049bfb99845e4801672aca07c3c4fc4c140f932a3a33faa899419579e33ef1c8",
    "qtsvg": "35eb516460f00f264eb504baa253432384351cf23fb9980a5857190e8deef438",
    "qttranslations": "c3c61d79c3d8fe316a20b3617c64673ce5b5519b2e45535f49bee313152fa531",
    "qtwayland": "20fe385887d21190165a3180c17dcfc8b9a0e1da4ec76865b6334bdc709994b0",
}
WINDOWS_EXTERNALS = {
    "mpdecimal-4.0.0": ("338fac3fb8cdd60f406b6326431338756f58a8af94229ffd9bf1e7c2b1ad71ca", ("COPYRIGHT.txt",)),
    "openssl-3.0.18": ("9b07560b6c1afa666bd78b8d3aa5c83fdda02149afdf048596d5b0e0dac1ee55", ("LICENSE.txt",)),
    "xz-5.2.5": ("a15c168e39e87d750c3dc766edc7f19bdda57dacf01e509678467eace91ad282", ("COPYING",)),
    "zlib-1.3.1": ("e3f3fb32564952006eb18b091ca8464740e5eca29d328cfb0b2da22768e0b638", ("LICENSE",)),
}


class SourceNotices:
    def __init__(self, work, licenses):
        self.work = work
        self.cache = Path(os.environ.get("NFSHP2_NOTICE_CACHE", work))
        self.licenses = licenses
        self.sources = []

    def fetch(self, url, digest, filename=None):
        filename = filename or url.rsplit("/", 1)[-1]
        path = self.cache / filename
        if not path.is_file():
            path = self.work / filename
            with urllib.request.urlopen(url, timeout=60) as response, path.open("wb") as file:
                shutil.copyfileobj(response, file)
        with path.open("rb") as file:
            if sha256(file) != digest:
                raise ValueError(f"Upstream source or notice checksum mismatch: {url}")
        self.sources.append({"file": filename, "source": url, "sha256": digest})
        return path

    def extract(self, archive):
        with tarfile.open(archive) as source:
            root = Path(source.next().name).parts[0]
            source.extractall(self.work, filter="data")
        return self.work / root

    def qt(self, source, component):
        target = self.licenses / component
        target.mkdir()
        shutil.copytree(source / "LICENSES", target / "LICENSES")
        attribution = []
        for file in sorted(source.rglob("qt_attribution.json")):
            relative = file.relative_to(source)
            if any(part in ("tests", "examples", "doc") for part in relative.parts):
                continue
            # Some upstream JSON strings contain literal tabs.
            info = json.loads(file.read_bytes(), strict=False)
            for item in info if isinstance(info, list) else [info]:
                row = {"attributionPath": relative.as_posix(), **item}
                text_paths = list(item.get("LicenseFiles", []))
                text_paths.extend(item[key] for key in ("LicenseFile", "CopyrightFile") if item.get(key))
                retained = []
                for name in text_paths:
                    candidate = file.parent / item.get("Path", "") / name
                    if not candidate.is_file():
                        candidate = file.parent / name
                    license_path = candidate.resolve().relative_to(source.resolve())
                    output = target / "attribution" / license_path
                    output.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(candidate, output)
                    retained.append(output.relative_to(self.licenses).as_posix())
                row["retainedNoticeFiles"] = retained
                attribution.append(row)
        (target / "attributions.json").write_text(json.dumps(attribution, indent=2, ensure_ascii=False) + "\n",
                                                  encoding="utf-8", newline="\n")

    def windows_python(self, stage):
        archive = self.fetch(f"{PYTHON}/{PYTHON_WINDOWS}",
                             "76f238f606250c87c6beac75dccd35ee99070a13490555936abb6cb64ecce3d0")
        with zipfile.ZipFile(archive) as python:
            (self.licenses / "CPython-LICENSE.txt").write_bytes(python.read("LICENSE.txt"))
            known = {name.casefold(): name for name in python.namelist()}
            matched = set()
            for path in (stage / "_internal").iterdir():
                if name := known.get(path.name.casefold()):
                    with path.open("rb") as actual, python.open(name) as expected:
                        if sha256(actual) != sha256(expected):
                            raise ValueError(f"Bundled Windows Python file differs from python.org: {name}")
                    matched.add(path.name.casefold())
            mandatory = {"python3.dll", "python313.dll", "_ssl.pyd", "libssl-3.dll", "libcrypto-3.dll", "libffi-8.dll"}
            if absent := mandatory - matched:
                raise ValueError(f"Incomplete Windows Python runtime: {', '.join(sorted(absent))}")
        sbom = self.fetch(f"{PYTHON}/{PYTHON_WINDOWS}.spdx.json",
                          "77d9c3178214fa388af16c29d64feadee7dcbc8472022f95cf00aefa6a37064a")
        shutil.copyfile(sbom, self.licenses / "CPython-Windows-upstream.spdx.json")
        for release, (digest, files) in WINDOWS_EXTERNALS.items():
            archive = self.fetch(f"https://codeload.github.com/python/cpython-source-deps/tar.gz/refs/tags/{release}",
                                 digest, f"{release}.tar.gz")
            with tarfile.open(archive) as upstream:
                for filename in files:
                    prefix = "OpenSSL-3" if release.startswith("openssl-") else release
                    with upstream.extractfile(f"cpython-source-deps-{release}/{filename}") as data:
                        (self.licenses / f"{prefix}-{filename}").write_bytes(data.read())


def write_notices(stage, work):
    if (platform.python_version() != PYTHON_VERSION or distribution("PySide6-Essentials").version != QT_VERSION
            or distribution("shiboken6").version != QT_VERSION):
        raise ValueError(f"Use Python {PYTHON_VERSION} and the hash-locked Qt {QT_VERSION} wheels for packaging.")
    licenses = stage / "licenses"
    licenses.mkdir()
    work.mkdir()
    notices = SourceNotices(work, licenses)
    for name, digest in QT_MODULES.items():
        if name == "qtwayland" and os.name == "nt":
            continue
        archive = notices.fetch(f"{QT}/{name}-everywhere-src-{QT_VERSION}.tar.xz", digest)
        notices.qt(notices.extract(archive), name)
    pyside = notices.fetch(
        f"https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-{QT_VERSION}-src/"
        f"pyside-setup-everywhere-src-{QT_VERSION}.tar.xz",
        "d2c896f7f1a6a7ea4c9f98cfe317272fd139703ddf612b86999f09e48aeef0e6")
    notices.qt(notices.extract(pyside), "pyside-shiboken")
    for name in ("LGPL-3.0-only.txt", "GPL-3.0-only.txt"):
        shutil.copyfile(licenses / "qtbase" / "LICENSES" / name, licenses / name)
    cpython = notices.fetch(f"{PYTHON}/Python-{PYTHON_VERSION}.tgz",
                            "12e7cb170ad2d1a69aee96a1cc7fc8de5b1e97a2bdac51683a3db016ec9a2996")
    with tarfile.open(cpython) as upstream:
        for filename, origin in (("CPython-LICENSE.txt", "LICENSE"), ("Expat-COPYING.txt", "Modules/expat/COPYING")):
            with upstream.extractfile(f"Python-{PYTHON_VERSION}/{origin}") as data:
                (licenses / filename).write_bytes(data.read())
        for filename, origin in (("HACL-MIT.txt", "Modules/_hacl/Hacl_Hash_SHA2.c"),
                                 ("BLAKE2-notice.txt", "Modules/_blake2/impl/blake2b-ref.c"),
                                 ("mpdecimal-BSD.txt", "Modules/_decimal/libmpdec/mpdecimal.c")):
            with upstream.extractfile(f"Python-{PYTHON_VERSION}/{origin}") as data:
                header, close, _ = data.read().partition(b"*/")
                if not close or b"Copyright" not in header:
                    raise ValueError(f"Missing license header in CPython source: {origin}")
                (licenses / filename).write_bytes(header + close + b"\n")
    if os.name == "nt":
        notices.windows_python(stage)
    else:
        icu = notices.fetch("https://raw.githubusercontent.com/unicode-org/icu/release-73-2/icu4c/LICENSE",
                            "f3005e195ff74d8812cc1f182a1c446fab678d70a10e3dada497585befee5416", "ICU-73.2-LICENSE.txt")
        shutil.copyfile(icu, licenses / icu.name)
        notices.sources.append({"component": "ICU 73.2", "source": "https://github.com/unicode-org/icu/releases/tag/release-73-2"})
    for name in ("PyInstaller", "pyinstaller-hooks-contrib"):
        installed = distribution(name)
        for path in installed.files or []:
            if path.name.upper().startswith(("COPYING", "LICENSE")) and any(
                    parent.name.endswith(".dist-info") for parent in path.parents):
                shutil.copyfile(path.locate(), licenses / f"{name}-{path.name}")
        notices.sources.append({"component": name, "version": installed.version,
                                "source": f"https://pypi.org/project/{name}/{installed.version}/#files"})
    (licenses / "upstream-sources.json").write_text(json.dumps(notices.sources, indent=2) + "\n",
                                                   encoding="utf-8", newline="\n")
