"""Shared local build and launch commands for NFSHP2."""
from contextlib import contextmanager
from dataclasses import dataclass, field
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
REVISION = "998cbc152292d63a8d93c21bb449c5c8103f12ff"
UPSTREAM_URL = "https://github.com/exoteric33/ps2-native-recomp"
PORTABLE_HASH = "e7c27f50767b82e80936dd106b282300f69984a8338ca4ad6b69cd7ecafd8100"
RA_REVISION = "2ad0b8672f68a48148620164510b963039e49eb1"
DISC_HASH = "7335b8ed479481082c648958f4b5be4da65b74d042d0ab2f5237df801eafacc2"
DISC_SERIAL = "SLUS-20362"
DISC_READER_HASHES = {
    "disc.py": "d73e665c36fa104d5faf9760cda24c863f8fa1a4850c36b45b3bf2a65edc0716",
    "pnach.py": "5d62e3bb5c527207822f9771ab40dd335759378c77f34dfd8e1049d26a3769d5",
}
MANAGED_ENV = {
    "PS2_GPU_BACKEND": ("", "vulkan", "dx12", "d3d12"),
    "PS2_SCALE": ("", "1", "2", "3", "4"),
    "PS2_KEYBOARD_WITH_PAD": ("", "0", "1"),
}
QUICK_BUILD = ("--no-explore",)
PROFILES = {
    "widescreen": "wide",
    "multilanguage": "lang",
    "modern_controls": "modern",
    "no_catchup": "nocatchup",
    "speed_boost": "boost",
}
DEFAULTS = dict.fromkeys((*PROFILES, "nointro", "performance"), False)
DEFAULTS["achievements"] = True
RUNTIME_PATCHES = (
    "runtime-compatibility", "controller-input", "controller-menu",
    "controller-menu-input", "controller-disconnect", "retroachievements",
    "retroachievements-state", "wheel-input", "runtime-data-directory",
)
BUILD_ENV = ("CXX", "CC", "CXXFLAGS", "PS2_AVX2", "PS2_SHARED_RUNTIME")


class SetupError(Exception):
    pass


class SettingsError(SetupError):
    pass


@dataclass
class Preferences:
    options: dict = field(default_factory=DEFAULTS.copy)
    arguments: list = field(default_factory=list)
    variables: dict = field(default_factory=dict)
    image: Path | None = None


def parse_settings(content, path):
    prefs = Preferences()
    for number, line in enumerate(content.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, delimiter, value = line.partition("=")
        key, value = key.strip(), value.strip()
        location = f"{path}:{number}"
        if not delimiter:
            raise SettingsError(f"{location}: expected key=value")
        if "\0" in value:
            raise SettingsError(f"{location}: values cannot contain NUL")
        if key in prefs.options:
            if value in ("1", "true", "yes", "on"):
                prefs.options[key] = True
            elif value in ("0", "false", "no", "off"):
                prefs.options[key] = False
            else:
                raise SettingsError(f"{location}: {key} must be true or false")
        elif key == "arg":
            if not value:
                raise SettingsError(f"{location}: arg cannot be empty")
            prefs.arguments.append(value)
        elif key == "iso":
            if value:
                image = Path(value)
                if not image.is_absolute() or image.suffix.lower() != ".iso":
                    raise SettingsError(f"{location}: iso must be an absolute path to an .iso file")
                prefs.image = image
        elif re.fullmatch(r"PS2_[A-Z0-9_]+", key):
            if key in MANAGED_ENV and value.lower() not in MANAGED_ENV[key]:
                choices = ", ".join(MANAGED_ENV[key][1:])
                raise SettingsError(f"{location}: {key} must be blank or one of {choices}")
            prefs.variables.setdefault(key, value)
        elif key.startswith("PS2_"):
            raise SettingsError(f"{location}: invalid environment variable {key}")
        else:
            raise SettingsError(f"{location}: unknown setting {key}")
    return prefs


def read_settings(path):
    if not path.exists():
        return Preferences()
    try:
        return parse_settings(path.read_text(encoding="utf-8-sig"), path)
    except UnicodeError as error:
        raise SettingsError(f"{path} could not be decoded as UTF-8.") from error


def write_settings(path, prefs):
    entries = [("iso", str(prefs.image))] if prefs.image else []
    if set(prefs.options) != set(DEFAULTS) or any(type(on) is not bool for on in prefs.options.values()):
        raise SettingsError("Expected the supported boolean play options.")
    if any(not re.fullmatch(r"PS2_[A-Z0-9_]+", key) for key in prefs.variables):
        raise SettingsError("Expected PS2_ environment options.")
    entries.extend((key, "true" if prefs.options[key] else "false") for key in DEFAULTS)
    entries.extend(prefs.variables.items())
    entries.extend(("arg", arg) for arg in prefs.arguments)
    for _, value in entries:
        if not isinstance(value, str) or re.search(r"[\r\n\v\f\x1c-\x1e\x85\u2028\u2029]", value):
            raise SettingsError("Settings must fit on a single line.")
    content = "".join(f"{key} = {value}\n" for key, value in entries)
    parse_settings(content, path)
    atomic_write(path, content.encode("utf-8"))


def profile(settings):
    return "-".join(["nfshp2", *(suffix for key, suffix in PROFILES.items() if settings[key])])


def profile_flags(settings):
    return ["--" + key.replace("_", "-") for key in PROFILES if settings[key]]


def flag_overrides(settings, args, keys):
    enabling = {"--" + key.replace("_", "-"): key for key in keys}
    disabling = {"--no-" + key.replace("_", "-"): key for key in keys}
    if "no_catchup" in keys:
        disabling["--with-catchup"] = "no_catchup"
    remaining = []
    for index, arg in enumerate(args):
        if arg in enabling:
            settings[enabling[arg]] = True
        elif arg in disabling:
            settings[disabling[arg]] = False
        elif arg == "--" and keys is DEFAULTS:
            remaining.extend(args[index + 1:])
            break
        else:
            remaining.append(arg)
    return remaining


def atomic_write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as output:
        temporary = Path(output.name)
    try:
        temporary.write_bytes(content)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


@contextmanager
def operation_lock(path):
    """The OS releases the lock if the process exits or is cancelled."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise SetupError("This installation is busy. Wait for the current operation to finish.") from error
        yield


def load_script(filename):
    spec = importlib.util.spec_from_file_location(filename.stem, filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Installation:
    def __init__(self, root=ROOT, windows=None, env=None, hide_console=False):
        self.root = root
        self.windows = os.name == "nt" if windows is None else windows
        self.child_options = {}
        if os.name == "nt" and hide_console:
            self.child_options = {
                "creationflags": subprocess.CREATE_NO_WINDOW, "stdin": subprocess.DEVNULL,
                "stdout": sys.stdout, "stderr": sys.stderr,
            }
        self.env = (os.environ if env is None else env).copy()
        self.build_environment = {key: self.env.get(key) for key in BUILD_ENV}
        default = root / ".local"
        if not default.exists():
            if self.windows and self.env.get("LOCALAPPDATA"):
                default = Path(self.env["LOCALAPPDATA"]) / "NFSHP2 Recomp"
            elif not self.windows and (root / "NFSHP2-Launcher").is_file():
                default = Path(self.env.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "nfshp2-recomp"
        # Preserve the existing Linux installation symlink in runtime settings.
        self.data = Path(self.env["NFSHP2_DATA"]).expanduser().resolve() if "NFSHP2_DATA" in self.env else default
        self.upstream = Path(self.env.get("NFSHP2_UPSTREAM", self.data / "ps2-native-recomp")).resolve()
        self.portable = self.data / "toolchain"
        self.settings = self.data / "play.conf"
        self.env.update(
            NFSHP2_DATA=self.data.as_posix(), NFSHP2_UPSTREAM=self.upstream.as_posix(),
            NFSHP2_REPO_ROOT=root.as_posix(), PYTHONUTF8="1",
        )

    def executable(self, settings):
        name = "ps2run.exe" if self.windows else "ps2run"
        return self.upstream / "build" / f"native-{profile(settings)}" / name

    def game_dir(self, settings):
        return self.upstream / "games" / profile(settings)

    def prepend(self, key, *paths):
        values = [str(path) for path in paths]
        if self.env.get(key):
            values.append(self.env[key])
        self.env[key] = os.pathsep.join(values)

    def tool(self, name):
        path = shutil.which(name, path=self.env.get("PATH", ""))
        if not path:
            raise SetupError(f"{name} is required. See the {('Windows' if self.windows else 'Linux')} prerequisites in README.md.")
        return path

    def run(self, command, **kwargs):
        if kwargs.get("capture_output"):
            kwargs.update(stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            del kwargs["capture_output"]
        return subprocess.run(command, env=self.env, check=True, **{**self.child_options, **kwargs})

    def windows_tools(self, provision=False):
        if not self.windows:
            return
        if platform.machine().lower() not in ("amd64", "x86_64"):
            raise SetupError("The portable Windows toolchain requires Windows x86-64.")
        bootstrap = self.data / "portable.ps1"
        if provision:
            print("== Preparing the Windows toolchain", flush=True)
            if not bootstrap.exists():
                url = f"https://raw.githubusercontent.com/exoteric33/ps2-native-recomp/{REVISION}/scripts/portable.ps1"
                with urllib.request.urlopen(url, timeout=30) as response:
                    body = response.read(1 << 20)
                body = body.replace(b"\r\n", b"\n")
                if hashlib.sha256(body).hexdigest() != PORTABLE_HASH:
                    raise SetupError("The pinned upstream toolchain script failed its checksum.")
                atomic_write(bootstrap, body)
            if hashlib.sha256(bootstrap.read_bytes()).hexdigest() != PORTABLE_HASH:
                raise SetupError(f"The toolchain script failed its checksum. Remove {bootstrap} and retry.")
            self.run([self.tool("powershell.exe"), "-NoProfile", "-ExecutionPolicy", "Bypass",
                      "-File", str(bootstrap), "-Dir", str(self.portable)])
        self.prepend("PATH", *(self.portable / entry for entry in (
            "llvm-mingw/bin", "cmake/bin", "ninja", "python",
            "mingit/cmd", "mingit/usr/bin", "busybox",
        )))
        self.prepend("PATH", self.upstream / "third_party/sdl2/bin")
        compiler = self.portable / "llvm-mingw/bin/clang++.exe"
        if compiler.exists():
            self.env.setdefault("CXX", compiler.as_posix())
            self.env.setdefault("PS2_VU_CXX", compiler.as_posix())

    def checkout(self, target, url, revision):
        git = self.tool("git")
        if not (target / ".git").exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            # A failed fetch never leaves an apparently configured checkout.
            with tempfile.TemporaryDirectory(dir=target.parent, prefix="checkout-") as folder:
                self.run([git, "init", "-q", folder])
                self.run([git, "-C", folder, "fetch", "--depth", "1", url, revision])
                self.run([git, "-C", folder, "-c", "core.autocrlf=false", "checkout", "--detach", "FETCH_HEAD"])
                Path(folder).replace(target)
        head = self.run([git, "-C", str(target), "rev-parse", "HEAD"], capture_output=True).stdout
        if head.decode().strip() != revision:
            raise SetupError(f"Expected revision {revision} in {target}. Back up the checkout and its saves before using a fresh one.")

    def ensure_upstream(self):
        self.checkout(self.upstream, UPSTREAM_URL + ".git", REVISION)

    def disc_reader(self):
        upstream_reader = self.upstream / "scripts/pnach.py"
        if upstream_reader.is_file():
            return upstream_reader
        cached = self.data / "disc-reader" / REVISION
        for name, digest in DISC_READER_HASHES.items():
            target = cached / name
            if target.is_file() and hashlib.sha256(target.read_bytes()).hexdigest() == digest:
                continue
            url = f"https://raw.githubusercontent.com/exoteric33/ps2-native-recomp/{REVISION}/scripts/{name}"
            try:
                with urllib.request.urlopen(url, timeout=30) as response:
                    content = response.read(1 << 20).replace(b"\r\n", b"\n")
            except OSError as error:
                raise SetupError("Could not download the pinned disc reader. Check your connection and retry.") from error
            if hashlib.sha256(content).hexdigest() != digest:
                raise SetupError("The pinned disc reader failed its checksum.")
            atomic_write(target, content)
        return cached / "pnach.py"

    def inspect_disc(self, image):
        image = image.resolve()
        if image.suffix.lower() != ".iso" or not image.is_file():
            raise SettingsError("Select an existing, unpacked PS2 .iso disc image.")
        reader = load_script(self.disc_reader())
        try:
            serial, program, data = reader.read_program(str(image))
        except reader.Problem as error:
            raise SettingsError(str(error)) from error
        if serial != DISC_SERIAL or hashlib.sha256(data).hexdigest() != DISC_HASH:
            raise SettingsError("Unsupported disc. Use the verified US PS2 SLUS-20362 revision (CRC 1D2818AF).")
        return program

    def helper(self, file, *args, cwd=None):
        python = self.tool("python.exe") if self.windows else shutil.which("python3", path=self.env["PATH"])
        if not python:
            raise SetupError("Python 3 is required to run the setup helpers.")
        result = self.run([python, "-X", "utf8", str(self.root / "scripts" / file), *map(str, args)],
                          stdout=subprocess.PIPE, cwd=cwd)
        return Path(result.stdout.decode("utf-8").strip())

    def bash(self, script, *args):
        # Launch Git's MSYS shell directly. Forward-slash drive paths are accepted
        # by both Bash and native Python; no argument goes through shell evaluation.
        shell = self.tool("bash.exe" if self.windows else "bash")
        self.run([shell, "scripts/" + script, *args], cwd=self.upstream)

    def linux_dependencies(self, build=False):
        deps = self.data / "deps"
        if not build or deps.is_dir():
            self.prepend("LD_LIBRARY_PATH", deps / "lib64", deps / "lib")
        if build:
            if deps.is_dir():
                self.prepend("CMAKE_PREFIX_PATH", deps)
                self.prepend("PKG_CONFIG_PATH", deps / "lib64/pkgconfig", deps / "lib/pkgconfig")
                self.prepend("CPLUS_INCLUDE_PATH", deps / "include")
            for tool in ("bash", "git", "python3", "cmake", "ninja", "curl", "unzip"):
                self.tool(tool)
            pkg = self.tool("pkg-config")
            if subprocess.run([pkg, "--exists", "sdl2"], env=self.env).returncode:
                raise SetupError("SDL2 development files are required (on Fedora/Bazzite use SDL2-devel or a local .local/deps installation).")
            if subprocess.run([pkg, "--exists", "x11"], env=self.env).returncode == 0:
                x11 = self.run([pkg, "--variable=includedir", "x11"], capture_output=True).stdout.decode().strip()
                if x11:
                    self.prepend("CPLUS_INCLUDE_PATH", x11)

    def disc_identity(self, image):
        image = image.resolve()
        stat = image.stat()
        return {"path": str(image), "size": stat.st_size, "mtime_ns": stat.st_mtime_ns}

    def disc_matches(self, image, game):
        stored = game / "disc.iso"
        if not stored.is_file():
            return False
        if image.samefile(stored):
            return True
        try:
            record = json.loads((game / ".nfshp2-disc.json").read_text(encoding="utf-8"))
            return record == [self.disc_identity(image), self.disc_identity(stored)]
        except (OSError, ValueError):
            return False

    def bind_windows_disc(self, image, game):
        """Upstream's Windows hardlink otherwise fails across drives."""
        if not self.windows or (game / "disc.iso").exists():
            return
        game.mkdir(parents=True, exist_ok=True)
        stored = game / "disc.iso"
        try:
            os.link(image, stored)
        except OSError:
            print("== Copying the disc to local storage (hardlink unavailable)", flush=True)
            temporary = game / ".disc.iso.copy"
            original = self.disc_identity(image)
            try:
                shutil.copyfile(image, temporary)
                if self.disc_identity(image) != original:
                    raise SetupError("The selected disc changed during copying. Select a stable image and retry.")
                copy = self.disc_identity(temporary)
                copy["path"] = str(stored.resolve())
                atomic_write(game / ".nfshp2-disc.json", json.dumps([original, copy]).encode())
                temporary.replace(stored)
            finally:
                temporary.unlink(missing_ok=True)

    def stamp(self, image, settings, port_args):
        files = [self.root / "patches" / (name + ".patch") for name in RUNTIME_PATCHES]
        files.extend(self.root / "src" / name for name in ("retroachievements.cpp", "retroachievements.hpp"))
        files.extend(self.root / "scripts" / name for name in (
            "nfshp2.py", "apply-runtime-patches.py", "fetch-widescreen.py", "fetch-cheat.py", "multilanguage.py"))
        return {
            "disc": self.disc_identity(image), "revision": REVISION, "platform": "windows" if self.windows else "linux",
            "profile": profile(settings), "args": list(port_args),
            "env": self.build_environment,
            "sources": {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in files},
        }

    def ready(self, image, settings, port_args):
        runner = self.executable(settings)
        game = self.game_dir(settings)
        try:
            stamp = json.loads(runner.with_name(".nfshp2-build.json").read_text(encoding="utf-8"))
            program = stamp["program"]
            return (not runner.with_name(".nfshp2-build-incomplete").exists()
                    and runner.is_file() and (self.windows or os.access(runner, os.X_OK))
                    and (not self.windows or runner.with_name("SDL2.dll").is_file())
                    and self.disc_matches(image, game)
                    and (game / "disc" / "SYSTEM.CNF").is_file()
                    and (game / ("disc" if profile(settings) == "nfshp2" else "patched") / program).is_file()
                    and (profile(settings) == "nfshp2" or (game / "patches.txt").is_file())
                    and stamp["build"] == self.stamp(image, settings, port_args))
        except (OSError, ValueError, KeyError, TypeError):
            return False

    @contextmanager
    def lock(self):
        with operation_lock(self.data / "operation.lock"), operation_lock(self.upstream.with_name(self.upstream.name + ".lock")):
            yield

    def build(self, image, settings, port_args, *, reuse=False):
        image = image.resolve()
        with self.lock():
            if reuse and self.ready(image, settings, port_args):
                return
            if self.windows:
                self.windows_tools(provision=True)
            else:
                self.linux_dependencies(build=True)
            self.ensure_upstream()
            program = self.inspect_disc(image)
            stamp = self.stamp(image, settings, port_args)
            if not self.windows:
                self.checkout(self.data / "rcheevos", "https://github.com/RetroAchievements/rcheevos.git", RA_REVISION)
            game = self.game_dir(settings)
            if (game / "disc.iso").exists() and not self.disc_matches(image, game):
                raise SetupError("A different image is already configured. Select the original image or use a separate NFSHP2_DATA directory.")
            if "--help" in port_args or "-h" in port_args:
                self.bash("port.sh", profile(settings), image.as_posix(), "--help")
                return
            self.bind_windows_disc(image, game)
            runner = self.executable(settings)
            marker = runner.with_name(".nfshp2-build.json")
            incomplete = runner.with_name(".nfshp2-build-incomplete")
            atomic_write(incomplete, b"")
            marker.unlink(missing_ok=True)
            self.apply_patches()
            arguments = list(port_args) + self.patch_args(image, settings)
            runner.with_name(".port-config").unlink(missing_ok=True)
            self.env.setdefault("PS2_JOBS", "4")
            self.env.setdefault("CCACHE_DIR", str(self.data / "ccache"))
            self.bash("setup.sh", "--native-only")
            self.bash("port.sh", profile(settings), image.as_posix(), "--native-only", *arguments)
            if not runner.is_file() or (self.windows and not runner.with_name("SDL2.dll").is_file()):
                raise SetupError("Compilation did not produce the native runner and its required SDL2 library.")
            if not self.disc_matches(image, game) or self.stamp(image, settings, port_args) != stamp:
                raise SetupError("Build inputs changed during compilation. Retry the build.")
            atomic_write(marker, json.dumps({"build": stamp, "program": program}).encode())
            incomplete.unlink()

    def apply_patches(self):
        self.helper("apply-runtime-patches.py", self.upstream,
                    *(self.root / "patches" / (name + ".patch") for name in RUNTIME_PATCHES))

    def patch_args(self, image, settings):
        args = []
        if settings["widescreen"] or settings["modern_controls"]:
            patch = self.helper("fetch-widescreen.py", image)
            args += ["--pnach", patch.as_posix()]
        if settings["widescreen"]:
            args += ["--widescreen", "--pnach-section", "Widescreen 16:9", "--pnach-section", "HUD fixed for widescreen"]
            vu = self.game_dir(settings) / "vu1"
            vu.mkdir(parents=True, exist_ok=True)
            for program in (self.upstream / "games/nfshp2/vu1").glob("*.bin"):
                if not (vu / program.name).exists():
                    shutil.copyfile(program, vu / program.name)
        if settings["modern_controls"]:
            args += ["--pnach-section", "Trigger control mappings"]
        for key, script, extra, section in (
            ("multilanguage", "multilanguage.py", [], "Unlock multilanguage for USA"),
            ("no_catchup", "fetch-cheat.py", ["no-catchup"], "Disable Catchup"),
            ("speed_boost", "fetch-cheat.py", ["speed-boost"], "Speed Boost for all cars"),
        ):
            if settings[key]:
                patch = self.helper(script, *extra, image)
                args += ["--pnach", patch.as_posix(), "--pnach-section", section]
        return args

    def launch_command(self, settings, args, variables):
        if self.windows:
            self.windows_tools()
        else:
            self.linux_dependencies()
        for key, value in variables.items():
            self.env.setdefault(key, value)
        if settings["performance"]:
            self.env.setdefault("PS2_DECODE", "0")
            self.env.setdefault("PS2_TILE", "4")
        self.env.pop("NFSHP2_RA_CREDENTIALS", None)
        cheat = settings["no_catchup"] or settings["speed_boost"]
        credentials = self.data / "ra-credentials"
        if settings["achievements"]:
            if cheat:
                print("RetroAchievements disabled for gameplay cheat profiles.", file=sys.stderr)
            elif not self.windows:
                if credentials.is_file():
                    self.env["NFSHP2_RA_CREDENTIALS"] = str(credentials)
                else:
                    print("RetroAchievements: sign in once with bash scripts/play.sh --ra-login to enable casual achievements.", file=sys.stderr)
        game = Path("games") / profile(settings)
        runner = self.executable(settings)
        patched = profile(settings) != "nfshp2"
        if runner.with_name(".nfshp2-build-incomplete").exists() or not runner.is_file() or (
                not self.windows and not os.access(runner, os.X_OK)) or (
                self.windows and not runner.with_name("SDL2.dll").is_file()) or (
                patched and not (self.upstream / game / "patches.txt").is_file()):
            flags = " ".join(profile_flags(settings))
            command = "scripts\\build.cmd" if self.windows else "bash scripts/build.sh"
            raise SetupError(f'Build this profile first: {command} "/path/to/disc.iso" {flags}'.rstrip())
        cnf = (self.upstream / game / "disc/SYSTEM.CNF").read_text(encoding="utf-8-sig", errors="replace")
        boot = re.search(r"^\s*BOOT2\s*=\s*(\S+)", cnf, re.M | re.I)
        program = re.fullmatch(r"(?:\w+:)?[\\/]*([\w.]+)(?:;\d+)?", boot[1]) if boot else None
        if not program:
            raise SetupError(f"Invalid BOOT2 entry in {game.as_posix()}/disc/SYSTEM.CNF.")
        original = game / "disc" / program[1]
        elf = game / ("patched" if patched else "disc") / program[1]
        memcard = Path("games/nfshp2/player.ps2")
        (self.upstream / memcard.parent).mkdir(parents=True, exist_ok=True)
        extra = []
        if patched:
            self.env.setdefault("PS2_KEYS", (self.upstream / "games/nfshp2/keys.ini").as_posix())
            if settings["widescreen"]:
                extra.append("--widescreen")
            extra.extend(("--patches", (game / "patches.txt").as_posix(), "--quick-dir", game.as_posix()))
        if settings["nointro"] and not {"--load-state", "--replay"}.intersection(args):
            patch = self.helper("nointro.py", original.as_posix(), cwd=self.upstream)
            extra.extend(("--patches", patch.as_posix()))
        if settings["modern_controls"]:
            print("Trigger layouts: Options > Controller > Configuration, press left/right to choose Setup E-H; then Options > Save/Load > Save. Setups A-D use face buttons.", file=sys.stderr)
        if cheat:
            target = game / "player.ps2"
            if not (self.upstream / target).exists() and (self.upstream / memcard).is_file():
                shutil.copy2(self.upstream / memcard, self.upstream / target)
                print(f"Copied the normal memory card to {target.as_posix()} for the cheat profile.", file=sys.stderr)
            memcard = target
        return [str(runner), elf.as_posix(), "--disc", (game / "disc.iso").as_posix(),
                "--window", "--memcard", memcard.as_posix(), *extra, *args]

    def play(self, settings, args, variables, *, replace=False):
        command = self.launch_command(settings, args, variables)
        if replace and not self.windows:
            os.chdir(self.upstream)
            os.execve(command[0], command, self.env)
        return subprocess.run(command, cwd=self.upstream, env=self.env, **self.child_options).returncode


def main(args):
    installation = Installation()
    if args == ["build", "--configured"]:
        prefs = read_settings(installation.settings)
        if not prefs.image:
            raise SettingsError(f"Select an ISO in the launcher or set iso in {installation.settings}.")
        installation.build(prefs.image, prefs.options, QUICK_BUILD, reuse=True)
        return 0
    if args and args[0] == "build":
        if len(args) < 2 or not Path(args[1]).is_file() or Path(args[1]).suffix.lower() != ".iso":
            raise SettingsError('Usage: build "/absolute/path/to/disc.iso" [profile flags] [port.sh options]')
        settings = DEFAULTS.copy()
        port_args = flag_overrides(settings, args[2:], PROFILES)
        installation.build(Path(args[1]), settings, port_args)
        if profile_flags(settings):
            command = "scripts\\play.cmd" if installation.windows else "bash scripts/play.sh"
            print(f"From the setup directory, play with: {command} {' '.join(profile_flags(settings))}")
        return 0
    if args and args[0] == "play":
        if args[1:2] == ["--ra-login"]:
            if installation.windows:
                raise SetupError("RetroAchievements is available in the Linux runner. Windows play works without an account.")
            return subprocess.call([sys.executable, str(ROOT / "scripts/ra-login.py"), str(installation.data / "ra-credentials")])
        prefs = read_settings(installation.settings)
        prefs.arguments.extend(flag_overrides(prefs.options, args[1:], DEFAULTS))
        return installation.play(prefs.options, prefs.arguments, prefs.variables, replace=True)
    raise SettingsError("Usage: nfshp2.py {build|play} [arguments]")


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (OSError, ValueError, SetupError, subprocess.CalledProcessError) as error:
        print(error, file=sys.stderr)
        sys.exit(2 if isinstance(error, SettingsError) else 1)
