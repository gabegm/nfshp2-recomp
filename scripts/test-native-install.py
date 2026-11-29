"""Exercise the production setup with an original synthetic ISO on a native host."""
from contextlib import ExitStack
import hashlib
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import time

from nfshp2 import (
    DISC_HASH, Installation, Preferences, QUICK_BUILD, load_script, settings_bytes,
    settings_revision, write_settings,
)
from setup_inventory import ROOT, stage


def fixture(folder):
    seed = Installation(env={**os.environ, "NFSHP2_DATA": str(folder / "fixture-source"),
                             "NFSHP2_UPSTREAM": str(folder / "fixture-source/upstream")})
    seed.ensure_upstream()
    maker = load_script(seed.upstream / "scripts/mkiso.py")
    elf = folder / "SLUS_203.62"
    # Minimal ELF32 with a branch to itself and its delay slot. It contains
    # no original game code. BOOT2 uses the verified revision's filename.
    data = bytearray(0x108)
    data[:7] = b"\x7fELF\x01\x01\x01"
    struct.pack_into("<HHIIIIIHHHHHH", data, 16, 2, 8, 1, 0x100000, 52, 0, 0, 52, 32, 1, 40, 0, 0)
    struct.pack_into("<8I", data, 52, 1, 0x100, 0x100000, 0, 8, 8, 5, 4)
    struct.pack_into("<2I", data, 0x100, 0x1000FFFF, 0)
    elf.write_bytes(data)
    image = folder / "試験 ゲーム.iso"
    image.write_bytes(maker.build(str(elf), []))
    return image, hashlib.sha256(data).hexdigest()


def fixture_setup(folder, checksum):
    stage(folder, graphical=True)
    shutil.copy2(ROOT / "scripts/nfshp2-launcher", folder / "nfshp2-launcher")
    for name in ("main.py", "worker.py"):
        shutil.copy2(ROOT / "launcher" / name, folder / "launcher" / name)
    setup = folder / "scripts/nfshp2.py"
    setup.write_text(setup.read_text().replace(DISC_HASH, checksum), encoding="utf-8")
    # An inert patch exercises the same profile path and upstream pnach
    # parsing. Pin the synthetic file in the disposable setup copy only.
    patch = (b"gametitle=Synthetic fixture\n[Widescreen 16:9]\npatch=0,EE,00100000,word,1000FFFF\n"
             b"[HUD fixed for widescreen]\n")
    helper = folder / "scripts/fetch-widescreen.py"
    text = helper.read_text().replace("44e4db575bf821702fc7f015fd3ba7333c58bfff8e273e4879a3ac56a2c36f46",
                                      hashlib.sha256(patch).hexdigest())
    helper.write_text(text, encoding="utf-8")
    return patch


def cli(folder, command, args, env, *, expected=0, capture=False):
    if os.name == "nt":
        comspec = Path(os.environ["SystemRoot"]) / "System32/cmd.exe"
        body = subprocess.list2cmdline([str(folder / "scripts" / (command + ".cmd")), *args])
        cmdline = f'"{comspec}" /d /s /c "{body}"'
        result = subprocess.run(cmdline, executable=str(comspec), env=env, capture_output=capture, timeout=1200)
    else:
        program = folder / "nfshp2-launcher" if command == "release" else folder / "scripts" / (command + ".sh")
        result = subprocess.run(["bash", str(program), *args], env=env, capture_output=capture, timeout=1200)
    if result.returncode != expected:
        raise RuntimeError(f"{command} returned {result.returncode}, expected {expected}\n"
                           f"{result.stdout or b''!r}\n{result.stderr or b''!r}")
    return result


def cancel_rebuild(folder, setup, options, env):
    runner = setup.executable(options)
    marker = runner.with_name(".nfshp2-build-incomplete")
    log_path = folder / "interruption.log"
    command = [sys.executable, str(folder / "launcher/main.py"), "--worker", "--supervised", "rebuild"]
    with log_path.open("wb") as log, subprocess.Popen(command, env=env, stdin=subprocess.PIPE,
                                                       stdout=log, stderr=subprocess.STDOUT) as worker:
        try:
            request = settings_revision(settings_bytes(setup.settings))
            worker.stdin.write(('{"revision": "' + request + '"}\n').encode())
            worker.stdin.flush()
            deadline = time.monotonic() + 180
            while not marker.is_file() and worker.poll() is None and time.monotonic() < deadline:
                time.sleep(0.015)
            if not marker.is_file():
                raise RuntimeError("The supervised rebuild did not reach its incomplete marker.")
            worker.stdin.close()
            if worker.wait(timeout=30) == 0 or not marker.is_file():
                raise RuntimeError("Cancellation did not leave a recoverable incomplete build.")
        finally:
            if worker.stdin and not worker.stdin.closed:
                worker.stdin.close()
            if worker.poll() is None:
                worker.wait(timeout=40)
    print("Cancelled a supervised native rebuild at its incomplete marker.", flush=True)


def main():
    with ExitStack() as cleanup:
        folder = Path(cleanup.enter_context(tempfile.TemporaryDirectory(prefix="nfshp2 試験 ")))
        image, checksum = fixture(folder)
        cross_volume = False
        if os.name == "nt":
            account_temp = Path(os.environ["LOCALAPPDATA"]) / "Temp"
            if account_temp.is_dir() and account_temp.drive.lower() != folder.drive.lower():
                alternate = Path(cleanup.enter_context(tempfile.TemporaryDirectory(dir=account_temp, prefix="試験 ")))
                image = Path(shutil.copy2(image, alternate / image.name))
                cross_volume = True
            else:
                print("SKIP cross-volume ISO copy: a second writable volume is unavailable.", flush=True)
        source = folder / "local setup"
        patch = fixture_setup(source, checksum)
        data = folder / "private data"
        cache = data / "widescreen/SLUS-20362_1D2818AF.pnach"
        cache.parent.mkdir(parents=True)
        cache.write_bytes(patch)
        env = {**os.environ, "NFSHP2_DATA": str(data), "NFSHP2_UPSTREAM": str(data / "upstream"),
               "PS2_JOBS": "2", "PS2_WHEEL_PREVIEW": "1", "SDL_AUDIODRIVER": "dummy"}
        env.pop("NFSHP2_DEVELOPER", None)
        if os.name == "nt":
            # Before the build the PATH contains Windows and the caller's
            # Python only. The native toolchain must come from provisioning.
            system = Path(env["SystemRoot"])
            env["PATH"] = os.pathsep.join(map(str, (Path(sys.executable).parent, system / "System32", system)))
            for key in ("CC", "CXX", "CFLAGS", "CXXFLAGS", "LDFLAGS", "CMAKE_PREFIX_PATH", "MSYSTEM", "MSYS"):
                env.pop(key, None)
        elif prefix := env.get("NFSHP2_TEST_PREFIX"):
            (data / "deps").symlink_to(Path(prefix).resolve(), target_is_directory=True)
        opts = Preferences(image=image, options={"widescreen": True, "multilanguage": False,
            "modern_controls": False, "no_catchup": False, "speed_boost": False,
            "nointro": False, "performance": False, "achievements": False})
        installation = Installation(root=source, env=env)
        write_settings(installation.settings, opts)
        cli(source, "build", ["--configured"], env)
        if not installation.ready(image, opts.options, QUICK_BUILD):
            raise RuntimeError("Synthetic widescreen build did not produce a matching native completion record.")
        if cross_volume:
            bound = installation.game_dir(opts.options) / "disc.iso"
            if image.samefile(bound) or bound.read_bytes() != image.read_bytes():
                raise RuntimeError("The cross-volume ISO was not retained as a verified copy.")
        launch = cli(source, "play", ["--language", "invalid-language"], env, expected=2, capture=True)
        if b"usage: ps2run" not in launch.stderr + launch.stdout:
            raise RuntimeError("Managed play did not start the synthetic profile runner.")
        if os.name != "nt":
            cli(source, "release", ["--play", str(image), "--language", "invalid-language"], env, expected=2)
        cancel_rebuild(source, installation, opts.options, env)
        cli(source, "build", ["--configured"], env)
        if not installation.ready(image, opts.options, QUICK_BUILD):
            raise RuntimeError("Retry did not recover the cancelled build.")
        if not installation.windows:
            installation.linux_dependencies(build=True)
        runner = installation.executable(opts.options)
        installation.run([installation.tool("ninja"), "-C", str(runner.parent), "-j2", "ps2padtest"], timeout=600)
        padtest = runner.with_name("ps2padtest.exe" if installation.windows else "ps2padtest")
        installation.run([str(padtest)], cwd=runner.parent, timeout=90)
        print("Native build, profile launch, cancellation, retry and virtual controllers passed.", flush=True)


if __name__ == "__main__":
    main()
