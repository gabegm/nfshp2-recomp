"""Shared local build and launch commands for NFSHP2."""
from contextlib import contextmanager
from dataclasses import dataclass, field
import hashlib
import ast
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

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_state import atomic_write, dependency_files, digest, ensure_dependency, native_image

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
    "retroachievements-state", "wheel-input", "runtime-data-directory", "windows-wheel-opt-in",
)
BUILD_ENV = ("CXX", "CC", "CXXFLAGS", "CFLAGS", "LDFLAGS", "CMAKE_PREFIX_PATH",
             "PKG_CONFIG_PATH", "PS2_AVX2", "PS2_SHARED_RUNTIME")
RUNNER_VALUES = frozenset(("--arg", "--frames", "--misses", "--language", "--patches",
                           "--disc", "--game-dir", "--memcard", "--frames-dir", "--frame-at",
                           "--press", "--axis", "--frame-every", "--save-state", "--load-state",
                           "--record", "--replay", "--rtc", "--quick-dir"))
RESERVED = frozenset(("--disc", "--game-dir", "--memcard", "--quick-dir", "--patches", "--widescreen"))
DISPLAY_FLAGS = frozenset(("--window", "--fullscreen"))


def runner_options(arguments):
    index = 0
    while index < len(arguments):
        name = arguments[index]
        end = index + (2 if name in RUNNER_VALUES else 1)
        if end > len(arguments):
            raise SettingsError(f"{name} requires a value.")
        yield arguments[index:end]
        index = end


def validate_runner_args(arguments):
    for option in runner_options(arguments):
        if option[0].partition("=")[0] in RESERVED:
            raise SettingsError(f"{option[0]} is managed by the installation.")


def split_display(arguments):
    display, remaining = [], []
    for option in runner_options(arguments):
        (display if option[0] in DISPLAY_FLAGS else remaining).extend(option)
    return display, remaining


def settings_bytes(path):
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return b""


def settings_revision(content):
    return hashlib.sha256(content).hexdigest()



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
            prefs.variables.setdefault(key, value)
        elif key.startswith("PS2_"):
            raise SettingsError(f"{location}: invalid environment variable {key}")
        else:
            raise SettingsError(f"{location}: unknown setting {key}")
    return prefs


def read_settings(path, expected=None):
    snapshot = settings_bytes(path)
    if expected is not None and settings_revision(snapshot) != expected:
        raise SettingsError("play.conf changed outside the launcher. Reload settings in Advanced.")
    try:
        return parse_settings(snapshot.decode("utf-8-sig"), path)
    except UnicodeError as error:
        raise SettingsError(f"{path} could not be decoded as UTF-8.") from error


def write_settings(path, prefs, expected=None):
    validate_runner_args(prefs.arguments)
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
    encoded = content.encode("utf-8")
    with operation_lock(path.with_name(path.name + ".lock")):
        if expected is not None and settings_revision(settings_bytes(path)) != expected:
            raise SettingsError("play.conf changed outside the launcher. Reload settings in Advanced.")
        atomic_write(path, encoded)
    return encoded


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
    index = 0
    while index < len(args):
        arg = args[index]
        index += 1
        if keys is DEFAULTS and arg in RUNNER_VALUES:
            remaining.extend(args[index - 1:index + 1])
            index += 1
            continue
        if arg in enabling:
            settings[enabling[arg]] = True
        elif arg in disabling:
            settings[disabling[arg]] = False
        elif arg == "--" and keys is DEFAULTS:
            remaining.extend(args[index:])
            break
        else:
            remaining.append(arg)
    return remaining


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
        yield lock


def load_script(filename, verified=None):
    spec = importlib.util.spec_from_file_location(filename.stem, filename)
    module = importlib.util.module_from_spec(spec)
    if verified is None:
        spec.loader.exec_module(module)
    else:
        exec(compile(verified, str(filename), "exec"), module.__dict__)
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
        self.developer = self.env.get("NFSHP2_DEVELOPER") == "1"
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
        self.windows_path_added = False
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
        if self.windows_path_added:
            return
        self.windows_path_added = True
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

    @contextmanager
    def verified_reader(self):
        cached = self.data / "disc-reader" / REVISION
        sources = {}
        for name, expected in DISC_READER_HASHES.items():
            target = cached / name
            candidates = (target, self.upstream / "scripts" / name)
            for candidate in candidates:
                if candidate.is_file():
                    content = candidate.read_bytes().replace(b"\r\n", b"\n")
                    if hashlib.sha256(content).hexdigest() == expected:
                        break
            else:
                url = f"https://raw.githubusercontent.com/exoteric33/ps2-native-recomp/{REVISION}/scripts/{name}"
                try:
                    with urllib.request.urlopen(url, timeout=30) as response:
                        content = response.read(1 << 20).replace(b"\r\n", b"\n")
                except OSError as error:
                    raise SetupError("Could not download the pinned disc reader. Check your connection and retry.") from error
                if hashlib.sha256(content).hexdigest() != expected:
                    raise SetupError(f"The pinned disc reader failed its checksum: {name}")
            if not target.is_file() or target.read_bytes() != content:
                atomic_write(target, content)
            sources[name] = content
        # Upstream loads disc.py by filename. Give its import machinery a fresh,
        # private directory so an old bytecode cache cannot override verified text.
        with tempfile.TemporaryDirectory(prefix="disc-reader-", dir=cached) as temporary:
            folder = Path(temporary)
            for name, content in sources.items():
                (folder / name).write_bytes(content)
            reader = load_script(folder / "pnach.py", sources["pnach.py"])
            yield reader

    def inspect_disc(self, image):
        return self.verified_program(image, DISC_HASH)[0]

    def verified_program(self, image, expected_hash):
        if image.suffix.lower() != ".iso" or not image.is_file():
            raise SettingsError("Select an existing, unpacked PS2 .iso disc image.")
        with self.verified_reader() as reader:
            try:
                serial, program, data = reader.read_program(str(image.resolve()))
            except reader.Problem as error:
                raise SettingsError(str(error)) from error
        if serial != DISC_SERIAL or hashlib.sha256(data).hexdigest() != expected_hash:
            raise SettingsError("Unsupported disc. Use the verified US PS2 SLUS-20362 revision (CRC 1D2818AF).")
        return program, data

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
        info = image.stat()
        return {"path": str(image), "size": info.st_size, "mtime_ns": info.st_mtime_ns}

    def disc_record(self, game):
        try:
            record = json.loads((game / ".nfshp2-disc.json").read_bytes())
            return record if isinstance(record, dict) else {}
        except (OSError, ValueError):
            return {}

    def disc_matches(self, image, game):
        stored = game / "disc.iso"
        if not stored.is_file() or not image.is_file():
            return False
        if image.samefile(stored):
            return True
        record = self.disc_record(game)
        return record.get("source") == self.disc_identity(image) and record.get("stored") == self.disc_identity(stored)

    def bind_disc(self, image, game):
        image = image.resolve()
        game.mkdir(parents=True, exist_ok=True)
        stored = game / "disc.iso"
        filename = game / ".nfshp2-disc.json"
        record = self.disc_record(game)
        if (self.disc_matches(image, game) and record.get("source") == self.disc_identity(image)
                and record.get("stored") == self.disc_identity(stored) and record.get("sha256")):
            return record["sha256"]
        source = self.disc_identity(image)
        print("== Verifying disc content", flush=True)
        checksum = digest(image)
        if record.get("sha256") and record["sha256"] != checksum:
            raise SetupError("This profile is bound to different disc content. Use a separate data directory.")
        if stored.is_file() and not image.samefile(stored):
            if digest(stored) != checksum:
                raise SetupError("This profile is bound to different disc content. Use a separate data directory.")
        elif stored.is_symlink() and not stored.exists() and record.get("sha256") != checksum:
            raise SetupError("Cannot verify the old disc behind the broken link. Restore it first or use a separate data directory.")
        if not stored.is_file() or (stored.is_symlink() and not image.samefile(stored)):
            temporary = game / ".disc.iso.copy"
            temporary.unlink(missing_ok=True)
            try:
                if self.windows:
                    try:
                        os.link(image, temporary)
                    except OSError:
                        print("== Copying the disc to local storage (hardlink unavailable)", flush=True)
                        shutil.copyfile(image, temporary)
                        if digest(temporary) != checksum:
                            raise SetupError("The disc changed during copying. Retry with a stable image.")
                else:
                    temporary.symlink_to(image)
                if self.disc_identity(image) != source:
                    raise SetupError("The selected disc changed during verification.")
                temporary.replace(stored)
            finally:
                temporary.unlink(missing_ok=True)
        if self.disc_identity(image) != source:
            raise SetupError("The selected disc changed during verification.")
        atomic_write(filename, json.dumps({
            "source": source, "stored": self.disc_identity(stored), "sha256": checksum,
        }).encode())
        return checksum

    def toolchain_stamp(self, runner):
        cache = runner.with_name("CMakeCache.txt").read_text(encoding="utf-8")
        entries = dict(re.findall(r"^(CMAKE_(?:CXX_COMPILER|C_COMPILER|MAKE_PROGRAM)):[^=]+=(.*)$", cache, re.M))
        if not {"CMAKE_CXX_COMPILER", "CMAKE_MAKE_PROGRAM"} <= entries.keys():
            raise SetupError("The compiler or build tool is missing from the build record.")
        return {name: [value, digest(Path(value))] for name, value in entries.items()}

    def avx2_support(self):
        if os.name == "nt":
            import ctypes
            # PF_AVX2_INSTRUCTIONS_AVAILABLE, including OS support for AVX state.
            return bool(ctypes.windll.kernel32.IsProcessorFeaturePresent(40))
        try:
            for line in Path("/proc/cpuinfo").read_text().splitlines():
                if line.startswith("flags"):
                    return "avx2" in line.split()
        except OSError:
            pass
        return None

    def dependency_stamp(self):
        parent = self.upstream / "third_party"
        receipts = ["wgpu-native"] + (["sdl2", "dxc"] if self.windows else [])
        verified = {}
        for name in receipts:
            receipt = parent / f".nfshp2-{name}.json"
            if not receipt.is_file() and name == "dxc":
                continue
            expected = json.loads(receipt.read_bytes())
            if expected != dependency_files(parent / name):
                raise SetupError(f"{name} installation changed. Rebuild to repair it.")
            verified[name] = digest(receipt)
        return verified

    def stamp(self, image, settings, port_args):
        files = [self.root / "patches" / (name + ".patch") for name in RUNTIME_PATCHES]
        files.extend(self.root / "src" / name for name in ("retroachievements.cpp", "retroachievements.hpp"))
        files.extend(self.root / "scripts" / name for name in (
            "apply-runtime-patches.py", "fetch-widescreen.py", "fetch-cheat.py", "multilanguage.py", "build_state.py"))
        # The active build recipe excludes configuration and launch functions.
        source = (self.root / "scripts/nfshp2.py").read_text(encoding="utf-8")
        module = ast.parse(source)
        cls = next(node for node in module.body if isinstance(node, ast.ClassDef) and node.name == "Installation")
        methods = {"build", "patch_args", "prepare_dependencies", "windows_tools", "bind_disc"}
        recipe = "\n".join(ast.get_source_segment(source, member) for member in cls.body
                           if getattr(member, "name", "") in methods)
        runner = self.executable(settings)
        return {
            "schema": 2, "disc": self.disc_identity(image), "revision": REVISION,
            "machine": platform.machine().lower(), "windows": self.windows,
            "cpu": platform.processor(), "avx2": self.avx2_support(),
            "profile": profile(settings), "args": list(port_args),
            "env": self.build_environment, "recipe": hashlib.sha256(recipe.encode()).hexdigest(),
            "tools": self.toolchain_stamp(runner), "dependencies": self.dependency_stamp(),
            "sources": {path.name: digest(path) for path in files},
        }

    def runner_valid(self, runner):
        if not self.windows and not os.access(runner, os.X_OK):
            return False
        if self.developer and runner.is_file() and not self.windows:
            return True
        return native_image(runner, self.windows) and (
            not self.windows or native_image(runner.with_name("SDL2.dll"), True, library=True))

    def ready(self, image, settings, port_args=None):
        runner = self.executable(settings)
        game = self.game_dir(settings)
        try:
            record = json.loads(runner.with_name(".nfshp2-build.json").read_text(encoding="utf-8"))
            program = record["program"]
            if not re.fullmatch(r"[A-Za-z0-9_.]+", program) or program in (".", ".."):
                return False
            args = record["build"]["args"] if port_args is None else port_args
            if (runner.with_name(".nfshp2-build-incomplete").exists() or not self.runner_valid(runner)
                    or not self.disc_matches(image, game)):
                return False
            artifacts = self.artifacts(runner, game, settings, program)
            if record["artifacts"] != artifacts or record["build"] != self.stamp(image, settings, args):
                return False
            self.check_upstream()
            self.apply_patches(check=True)
            return True
        except (OSError, ValueError, KeyError, TypeError, SetupError, subprocess.CalledProcessError):
            return False

    def artifacts(self, runner, game, settings, program):
        patched = profile(settings) != "nfshp2"
        files = [runner, game / "disc/SYSTEM.CNF", game / "disc" / program]
        if patched:
            files.extend((game / "patched" / program, game / "patches.txt"))
        if self.windows:
            files.append(runner.with_name("SDL2.dll"))
        for name in ("dxcompiler.dll", "dxil.dll"):
            if runner.with_name(name).exists():
                files.append(runner.with_name(name))
        return {str(path.relative_to(self.upstream)): digest(path) for path in files}

    @contextmanager
    def lock(self):
        with operation_lock(self.data / "operation.lock") as data, operation_lock(
                self.upstream.with_name(self.upstream.name + ".lock")) as upstream:
            if not self.windows:
                (self.data / ".ra-credentials.pending").unlink(missing_ok=True)
            yield (data, upstream)

    def prepare_dependencies(self):
        parent = self.upstream / "third_party"
        ensure_dependency(parent, "wgpu-native", ("lib/libwgpu_native.a", "include/webgpu/webgpu.h"),
                          lambda: self.bash("fetch_wgpu.sh"))
        if self.windows:
            ensure_dependency(parent, "sdl2", ("lib/libSDL2.dll.a", "bin/SDL2.dll", "include/SDL2/SDL.h"),
                              lambda: self.bash("fetch_sdl2.sh"))
            try:
                ensure_dependency(parent, "dxc", ("dxcompiler.dll", "dxil.dll"), lambda: self.bash("fetch_dxc.sh"))
            except (OSError, subprocess.CalledProcessError):
                print("DXC unavailable. Direct3D 12 can use the system shader compiler.", file=sys.stderr)

    def check_upstream(self):
        if self.windows:
            self.windows_tools()
        head = self.run([self.tool("git"), "-C", str(self.upstream), "rev-parse", "HEAD"], capture_output=True).stdout
        if head.decode().strip() != REVISION:
            raise SetupError(f"The upstream checkout must be pinned to {REVISION}.")

    def build(self, image, settings, port_args, *, reuse=False, held=False):
        if not held:
            with self.lock():
                return self.build(image, settings, port_args, reuse=reuse, held=True)
        if reuse and self.ready(image, settings, port_args):
            return
        if self.windows:
            self.windows_tools(provision=True)
        else:
            self.linux_dependencies(build=True)
        self.ensure_upstream()
        program = self.inspect_disc(image)
        if not self.windows:
            self.checkout(self.data / "rcheevos", "https://github.com/RetroAchievements/rcheevos.git", RA_REVISION)
            if not self.developer:
                ra = self.run([self.tool("git"), "-C", str(self.data / "rcheevos"), "status",
                               "--porcelain", "--untracked-files=all"], capture_output=True).stdout
                if ra:
                    raise SetupError("Unexpected local changes in the pinned rcheevos checkout.")
        if "--help" in port_args or "-h" in port_args:
            self.bash("port.sh", profile(settings), image.resolve().as_posix(), "--help")
            return
        game = self.game_dir(settings)
        self.bind_disc(image, game)
        source = self.disc_identity(image)
        runner = self.executable(settings)
        marker = runner.with_name(".nfshp2-build.json")
        incomplete = runner.with_name(".nfshp2-build-incomplete")
        atomic_write(incomplete, b"")
        marker.unlink(missing_ok=True)
        self.apply_patches()
        arguments = list(port_args) + self.patch_args(image, settings)
        self.prepare_dependencies()
        runner.with_name(".port-config").unlink(missing_ok=True)
        self.env.setdefault("PS2_JOBS", "4")
        self.env.setdefault("CCACHE_DIR", str(self.data / "ccache"))
        self.bash("setup.sh", "--native-only")
        self.bash("port.sh", profile(settings), image.resolve().as_posix(), "--native-only", *arguments)
        if not self.runner_valid(runner):
            raise SetupError("Compilation did not produce a compatible native runner and its dependencies.")
        if self.disc_identity(image) != source or not self.disc_matches(image, game):
            raise SetupError("Build inputs changed during compilation. Retry the build.")
        record = {"build": self.stamp(image, settings, port_args), "program": program,
                  "artifacts": self.artifacts(runner, game, settings, program)}
        atomic_write(marker, json.dumps(record).encode())
        incomplete.unlink()

    def apply_patches(self, *, check=False):
        if check and self.developer:
            return
        flags = [] if self.developer else ["--verify"]
        if check:
            flags.append("--check")
        self.helper("apply-runtime-patches.py", self.upstream, *flags,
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

    def launch_command(self, settings, args, variables, *, unmanaged=False):
        if not unmanaged:
            validate_runner_args(args)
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
        if settings["nointro"] and not any(option[0] in ("--load-state", "--replay") for option in runner_options(args)):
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

    def play(self, settings, args, variables, *, replace=False, locks=None, unmanaged=False, checked=False, **io):
        if locks is None:
            with self.lock() as held:
                return self.play(settings, args, variables, replace=replace, locks=held, unmanaged=unmanaged, checked=checked, **io)
        runner = self.executable(settings)
        if not checked and runner.with_name(".nfshp2-build.json").is_file():
            try:
                record = json.loads(runner.with_name(".nfshp2-build.json").read_bytes())
                image = Path(record["build"]["disc"]["path"])
            except (OSError, ValueError, KeyError, TypeError) as error:
                raise SetupError("The build record is unreadable. Rebuild the selected profile.") from error
            if not self.ready(image, settings):
                raise SetupError("This build is invalid or outdated. Rebuild the selected profile.")
        elif not checked and not self.developer:
            raise SetupError("Build this profile first. Legacy builds need a one-time rebuild.")
        command = self.launch_command(settings, args, variables, unmanaged=unmanaged)
        if replace and not self.windows:
            for lock in locks:
                os.set_inheritable(lock.fileno(), True)
            os.chdir(self.upstream)
            os.execve(command[0], command, self.env)
        result = subprocess.run(command, cwd=self.upstream, env=self.env, **{**self.child_options, **io})
        return result.returncode

    def release_launcher(self, args):
        mode = args.pop(0) if args and args[0] in ("--prepare", "--play") else "auto"
        if not args or args[0] in ("--help", "-h"):
            print("Usage: nfshp2-launcher [--prepare|--play] DISC.iso [runner arguments]")
            return 0 if args else 2
        image = Path(args.pop(0)).absolute()
        if image.suffix.lower() != ".iso" or not image.is_file() or (mode == "--prepare" and args):
            raise SettingsError("Select an existing US PS2 ISO and provide runner arguments only when playing.")
        with self.lock() as locks:
            if self.settings.exists():
                prefs = read_settings(self.settings)
            else:
                prefs = Preferences(options={**DEFAULTS, "widescreen": True, "multilanguage": True,
                                             "modern_controls": True, "nointro": True}, arguments=["--fullscreen"])
                write_settings(self.settings, prefs, expected=settings_revision(b""))
            prefs.arguments.extend(flag_overrides(prefs.options, args, DEFAULTS))
            validate_runner_args(prefs.arguments)
            if mode != "--play":
                self.build(image, prefs.options, QUICK_BUILD, reuse=mode == "auto", held=True)
            if mode == "--prepare":
                return 0
            if not self.ready(image, prefs.options, QUICK_BUILD):
                raise SetupError("Run nfshp2-launcher --prepare with this disc and profile first.")
            return self.play(prefs.options, prefs.arguments, prefs.variables, replace=True, locks=locks, checked=True)


def main(args):
    installation = Installation()
    if args and args[0] == "release-launcher":
        return installation.release_launcher(args[1:])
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
            with installation.lock():
                return subprocess.call([sys.executable, str(ROOT / "scripts/ra-login.py"), str(installation.data / "ra-credentials")])
        prefs = read_settings(installation.settings)
        unmanaged = args[1:2] == ["--unmanaged-runner-args"]
        prefs.arguments.extend(flag_overrides(prefs.options, args[2:] if unmanaged else args[1:], DEFAULTS))
        return installation.play(prefs.options, prefs.arguments, prefs.variables, replace=True, unmanaged=unmanaged)
    raise SettingsError("Usage: nfshp2.py {build|play} [arguments]")


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (OSError, ValueError, SetupError, subprocess.CalledProcessError) as error:
        print(error, file=sys.stderr)
        sys.exit(2 if isinstance(error, SettingsError) else 1)
