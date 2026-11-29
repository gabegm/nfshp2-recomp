# Hot Pursuit 2 PS2 recompilation setup

Experimental local build setup for the PS2 edition of Need for Speed: Hot
Pursuit 2 using [ps2-native-recomp](https://github.com/exoteric33/ps2-native-recomp).
The US disc (`SLUS_203.62`, executable CRC `1D2818AF`) boots with the included
runtime patch. The upgraded native runner passed a short launch test and a
several-minute race; a full playthrough and other disc revisions remain unverified.

## Supported builds

This setup targets locally built **Linux x86-64** and **Windows 10/11
x86-64** runners. Linux has been tested on Fedora-based systems. Steam Deck
desktop mode uses the Linux instructions. macOS is outside the scope of this
setup. You supply your own PS2 disc image and build the runner locally.

### Standalone graphical launcher

Extract the platform archive created by the packaging instructions below.
On Windows open `NFSHP2-Launcher.exe`. On Linux, including Bazzite and Steam
Deck desktop mode, open `NFSHP2-Launcher` from the file manager. Keep the
executable, `_internal` folder and setup files together. The archive includes
the GUI runtime. Linux still needs the [build prerequisites](#build-locally)
to compile the game. Windows provisions its local toolchain on the first
build.

1. In **Setup**, choose your original US PS2 ISO. The launcher checks the
   serial and executable hash and displays the verified disc revision.
   First-time validation may download the pinned disc reader.
2. Choose settings across the tabs. Widescreen, the language-menu unlock,
   analog trigger layouts and the optional gameplay patches select a build
   profile. Display mode, graphics API, resolution, input priority,
   intro skipping and casual achievements apply at runtime. Select
   an unlocked language or trigger layout in the game.
3. Choose **Play** to build the selected profile if required, then start the
   game. **Build** compiles without starting it. The progress indicator follows
   setup and compilation stages. Details from the build and runner appear
   beneath the settings. Use **Cancel** during validation or compilation.
   While the game is running, quit inside the game so it can save normally.
4. Use **Advanced** to rebuild the current profile, enter supported runner
   arguments one per line, reload or reset settings, and open the data and
   runner log folders. A reset makes a backup of `play.conf`. Linux users
   can sign in on the **Achievements** tab. The password is sent over HTTPS,
   and only the returned login token is kept in the private data folder.

The launcher shares `play.conf` with the command line. `iso =` identifies
the selected disc and can be used with `bash scripts/build.sh --configured`
or `scripts\build.cmd --configured`. These commands use the same profile
and build defaults as **Play**. A source checkout uses the existing `.local/`
location on Linux. A standalone Linux archive defaults to
`$XDG_DATA_HOME/nfshp2-recomp` or `~/.local/share/nfshp2-recomp`, and Windows
uses `%LOCALAPPDATA%\NFSHP2 Recomp`. An existing `.local/` beside the launcher
takes precedence. Use `NFSHP2_DATA` to share a specific installation with
another checkout or to use a different drive.

The first build reuses upstream setup and compilation with `--no-explore`.
The launcher checks the completed build against the selected disc, profile,
build options and setup sources. Profiles built before the build record was
introduced may need a one-time rebuild. Runtime changes keep a matching
build valid. Standard profiles use the existing memory card and controller
settings. The cheat profiles still have separate cards.

For a failed build, start with the last stage and compiler error in the
output panel. On Bazzite and Steam Deck, use a local toolchain and SDL2
development prefix if the host lacks development headers. If the Linux
launcher cannot initialize Qt's platform plugin, check Wayland or X11
support and the host XCB libraries, including `libxcb-cursor`.
If a profile is bound to a different disc image, select the original image
or use a separate data directory. The **Reload settings** action is useful
after editing the shared file externally.

The shared installation lock covers builds, repair and game execution. If a
build is interrupted, retry **Build**. The setup verifies runtime source files
and dependency receipts before reuse. Replaced dependency trees are kept in
private `third_party/.nfshp2-*-previous-*` directories for inspection. A legacy
runner needs one local rebuild to record its toolchain and output hashes.
For a moved disc, choose the new location and build once to rebind the profile.
The setup compares disc contents and leaves memory cards and quick saves in place.
A broken link created by an older version may require restoring the original
location once so the setup can record its content hash.

Windowed games keep running if the launcher exits unexpectedly. Diagnostic
output from that run is saved as `launcher-run.log` in the data directory,
and the launcher shows its tail after the game exits. Closing the launcher
during a build stops the supervised build process tree.

Developers intentionally testing modified upstream code can set
`NFSHP2_DEVELOPER=1` for an isolated checkout. This bypasses the runtime patch
baseline and build record requirement for developer runners. Normal disc
validation still uses the pinned reader. CLI users who intentionally supply
their own disc, patch, or save-path runner arguments can use
`play.sh --unmanaged-runner-args` or the equivalent `play.cmd` option as the
first argument. The graphical launcher and RecompLauncher protect these values.

#### Build the launcher and package it locally

Use Python 3.13 x86-64 on the platform you want to package. Install the pinned
launcher dependencies in a virtual environment. You can run the Qt UI from
source without a game disc or the game compiler. Packaging downloads the
upstream license texts and includes them alongside the runtime. Each archive
contains a file-level component inventory and redistribution review status.
The current packages are for local testing while redistribution review is open. See the
[launcher runtime notices](launcher/THIRD_PARTY.md) before redistribution.

Linux:

```sh
python3.13 -m venv /tmp/nfshp2-launcher-env
/tmp/nfshp2-launcher-env/bin/python -m pip install -r launcher/requirements.txt
/tmp/nfshp2-launcher-env/bin/python launcher/main.py
/tmp/nfshp2-launcher-env/bin/python launcher/package.py --output ./dist
```

Windows PowerShell:

```powershell
py -3.13 -m venv .launcher-venv
.\.launcher-venv\Scripts\python.exe -m pip install -r launcher/requirements.txt
.\.launcher-venv\Scripts\python.exe launcher/main.py
.\.launcher-venv\Scripts\python.exe launcher/package.py --output ./dist
```

The recipe produces `NFSHP2-Launcher-Windows-x64.zip` or
`NFSHP2-Launcher-Linux-x64.tar.gz`. Build Linux packages on a distribution with
a glibc version compatible with the target systems. Use a Linux filesystem
that preserves the symlinks in the extracted archive.

With the same Python environment, run
`python -m unittest discover -s tests -p 'test_launcher.py'` and
`python launcher/main.py --smoke-test`. Set `QT_QPA_PLATFORM=offscreen` on a
headless host. To verify the full setup manually, select a US ISO whose path
contains spaces and non-ASCII characters, build a profile, launch twice with a
runtime-only setting changed, then change a build-time setting and verify the
new profile is built. Check controller disconnect/reconnect, a short race,
and memory card persistence after quitting. Repeat on native Windows with
both Direct3D 12 and Vulkan, and on the target Steam Deck hardware.

### Continuous integration

Cross-platform CI runs on branch pushes, pull requests into `main`, and
manual dispatch. It runs on Ubuntu 24.04 x86-64 and Windows Server 2025
x86-64 with Python 3.13.12. A newer run supersedes earlier validation for
the same event and ref. Ubuntu 24.04 is the package build baseline
(glibc 2.39). Compatibility with older Linux userspace is unverified.

Both jobs run the applicable unit suite, exercise native setup with an
original synthetic disc, and smoke-test the extracted launcher with Qt
offscreen. The Windows test starts from a controlled PATH and uses CJK
characters and spaces in the setup and ISO paths. It checks cross-volume
copying when a second writable volume is available. The managed launch
test exercises the native executable and its argument handling. Virtual
controller tests run separately from the disc fixture.

From a Python 3.13 environment with the host build requirements and the
GUI wheels from `launcher/requirements.txt`, the equivalent commands are:

```sh
python -m unittest discover -s tests -v
python scripts/test-native-install.py
python launcher/check_package.py --output dist
```

Open the successful run in the GitHub **Actions** tab and download
`reports-linux-x86_64` or `reports-windows-x86_64` for the test logs, inventory,
notices, and checksums. Matching `launcher-*` archives are available as
14-day workflow artifacts once their exact bundled components pass
redistribution review. CI creates no GitHub Release on branch pushes
or pull requests. Native file dialogs, GPU rendering, physical wheel
behaviour, real saves, and gameplay require desktop or hardware testing
with a user-provided disc.

### Maintainer releases

The release workflow accepts `vMAJOR.MINOR.PATCH` tags. A tag push builds the
tagged commit on both native CI target runners. Manual dispatch accepts an
existing tag and defaults to preparation. Set `draft=true` to request a draft
from a manual run. When both packages pass the same tests and match reviewed
redistribution evidence, a separate job verifies the assets and creates one
draft GitHub Release with the built-in workflow token. It refuses an existing
release or draft and leaves promotion to the maintainer.

The redistribution check currently blocks draft creation for both targets.
Review the per-platform reports and resolve the outstanding obligations
described in [launcher/THIRD_PARTY.md](launcher/THIRD_PARTY.md) before requesting
a draft. Preparation still builds and checks both archives. Workflow reports
are available even while delivery of the archives is gated.

After review and approval, a maintainer can use the following commands later.
Choose a new tag for the exact commit that should be released.

```sh
git push origin main
version=v0.3.0
git tag -a "$version" -m "NFSHP2 Recomp $version"
git push origin "refs/tags/$version"
```

For a preparation-only run after the tag exists, use
`gh workflow run launcher-release.yml -f version="$version"`. To request
a draft from a manual run, add `-f draft=true`. Inspect the draft assets
and release notes in GitHub or with `gh release view "$version"`. Download
the draft assets to an empty directory and verify all of them with
`sha256sum -c SHA256SUMS.txt`. On Windows, PowerShell
`Get-FileHash -Algorithm SHA256 <archive>` prints an individual checksum
for comparison. Publish the reviewed draft from GitHub or with
`gh release edit "$version" --draft=false`. Public promotion remains a
maintainer decision. A future workflow change could automate that policy
after the same validation and review gates.

To reproduce packages locally, check out the tagged source in a clean clone
on each target OS, install the hash-locked GUI wheels, and run:

```sh
python launcher/check_package.py --version v0.3.0 --output dist
```

The release assets include versioned Windows and Linux launcher archives,
checksums, notices, platform-specific inventories, and a separate
`nfshp2-recomp-VERSION-Linux-x64.tar.gz` for RecompLauncher. Keep this final
suffix and the setup-only archive format for its existing install contract.

If a build fails, read the native build or package report for that platform
and rerun after fixing it. Use a fresh tag for any source changes. If asset
upload fails after GitHub creates the draft, inspect that draft and recover
it explicitly. The workflow rejects a second publication attempt for the
same tag. The Windows launcher is unsigned, so SmartScreen may display a
reputation warning. Verify its archive checksum before running it.

### Windows build and play

Install or unpack [Python 3.10+](https://www.python.org/downloads/windows/)
for your account. Use PowerShell from the setup directory:

```powershell
.\scripts\build.cmd "D:\PS2 images\Need for Speed Hot Pursuit 2.iso" --no-explore
.\scripts\play.cmd
```

The equivalent entry points are `py -3 scripts/nfshp2.py build ...` and
`py -3 scripts/nfshp2.py play ...`. Profile flags work the same as on Linux.
Use the same flags when building and playing or set the corresponding profile
in `play.conf`. First setup needs network access and several GB of writable
storage. The pinned upstream portable script provisions llvm-mingw (UCRT),
CMake, Ninja, Python, MinGit and BusyBox. Upstream setup fetches SDL2,
wgpu-native, and, when available, Microsoft's DXC shader compiler. This flow
runs with a normal Windows user account and uses native Windows executables.

Data defaults to `%LOCALAPPDATA%\NFSHP2 Recomp` on Windows. An existing
`.local` next to the setup scripts takes precedence. Set `NFSHP2_DATA` to
choose a different private folder. The compiled `ps2run.exe`, SDL2 DLL and
optional DXC DLLs are in
`ps2-native-recomp\build\native-<profile>` under that folder. Use the play
command so the runner can find its profile, memory card and live compiler.
The original ISO stays where you selected it. The setup uses a hardlink when
available and makes a local copy when the filesystems cannot share hardlinks.

Windows uses upstream's default Direct3D 12 renderer with Vulkan fallback.
Use `PS2_GPU_BACKEND = vulkan` or `PS2_GPU_BACKEND = dx12` in `play.conf` to
force a backend. An explicit choice requires the corresponding driver.
Linux continues to use Vulkan by default. If shader compilation fails on
Direct3D 12, check your driver or try Vulkan. If tools fail to unpack or
Windows reports an overly long path, set `NFSHP2_DATA` to a shorter writable
folder, then retry. If the wrong Python opens the Microsoft Store, use an
installed interpreter explicitly.

RetroAchievements is Linux-only. Its runtime uses POSIX process and signal
APIs to send requests privately through curl. Standard SDL2 gamepads share
the same input implementation. The bundled G29/G923 maps are based on Linux
axis layouts and lack native Windows hardware validation. Windows requires a
custom SDL map or an explicit `PS2_WHEEL_PREVIEW = 1` setting to try the Linux
tables. A custom mapping takes precedence. The old renderer and profiler experiments remain separate
from the supported build on both platforms.

### Linux release launcher

The `Linux-x64.tar.gz` release asset can be installed through
[RecompLauncher](https://recomplauncher.com/). Its setup screen checks your US
PS2 ISO, then the packaged `nfshp2-launcher` builds the runner in the install
folder. The first setup needs the build tools listed below and network access;
it can take a while. Play starts the compiled game directly. RecompLauncher's
settings page offers borderless full screen or windowed mode, intro skipping,
RetroAchievements, and the optional reduced graphics workload. Widescreen,
multilanguage, and modern controls are included in this release profile. The
game's F1 menu controls internal resolution; hold Start for its
controller-accessible menu.

For a manual install, extract the archive and run:

```sh
./nfshp2-launcher --prepare "/absolute/path/to/your/disc.iso"
./nfshp2-launcher --play "/absolute/path/to/your/disc.iso"
```

You can also run `./nfshp2-launcher "/absolute/path/to/your/disc.iso"` to
build if needed and then play. Settings and generated game files stay in that
installation's `.local/` directory. The release archive contains neither an
ISO nor a compiled game runner. To sign in to RetroAchievements from a terminal,
run `bash scripts/play.sh --ra-login` in the extracted folder.

## Build locally

Linux prerequisites: Git, Python 3.10+, CMake, Ninja, Clang with C++20
`<format>` support, SDL2 and X11 development headers, curl, unzip and a Vulkan
driver. On Fedora, the relevant packages are `SDL2-devel` and `libX11-devel`.

Upstream now requires Clang because its vector code uses Clang builtins. Clang
also needs a C++ standard library with `<format>`. On Fedora, install `clang`,
`libcxx-devel`, `libcxxabi-devel`, and `SDL2-devel`, then use `CXX=clang++` if
more than one compiler is installed. See [issue #2](https://github.com/gabegm/nfshp2-recomp/issues/2)
for the compiler probe discussion.

Supply your own lawfully obtained PS2 disc image:

```sh
bash scripts/build.sh "/absolute/path/to/Need for Speed Hot Pursuit 2.iso"
```

The script uses upstream revision `998cbc152292d63a8d93c21bb449c5c8103f12ff`.
Upstream downloads wgpu-native during setup. Linux stores the upstream files,
extracted game data, generated C++, binaries and exploration output under
`.local/` by default. `NFSHP2_DATA` selects a different writable location on
either platform.
From this directory run `bash scripts/play.sh` (F1 shows controls).
Additional upstream port options can follow the image path, for example
`--frames 600 --rounds 2`. `PS2_JOBS=4` controls game compilation concurrency.

### Play settings

The in-game quick menu (F1) can change picture style, internal resolution,
full screen, and controls. Picture style, resolution, and controls are saved
in `keys.ini`; full screen applies to the current run. Resolution changes take
effect the next time the game starts. To keep resolution editable there, leave
`PS2_SCALE` unset; `--performance` now does so.

To quit with a controller, hold Start for one second to open the quick menu.
The existing Select + Start shortcut and F1 also open it. From **Resume**,
press Up once to reach **Quit the game**, then press Cross/A twice to confirm.
The runner writes the memory card before exiting. A short Start press still
works as the game's pause button.

Startup choices such as no-intro and widescreen, plus renderer environment
options, can be saved in `.local/play.conf`. On this installation, `.local/`
points into the game directory. For example:

```ini
# .local/play.conf
nointro = true
performance = false
widescreen = false
multilanguage = false
modern_controls = false
no_catchup = false
speed_boost = false
achievements = true
# PS2_TILE = 8
# PS2_DECODE = 1
# PS2_SCALE = 2
# arg = --fullscreen
```

Run `bash scripts/play.sh` with no flags to use the file. Add one `arg =` line
per runner argument; a flag and its value need separate lines. The file is
private and is never treated as shell code. Command-line profile flags override
the file, including `--no-nointro`, `--no-performance`, `--no-widescreen`, and
`--no-multilanguage`, and `--no-modern-controls`. An environment variable set for one launch overrides
the same `PS2_` setting in the file. Build the widescreen or language profile
before enabling it here. A separate game-folder or desktop launcher must call
this `scripts/play.sh`; launching `ps2run` directly bypasses `play.conf`.
`PS2_SCALE` accepts 1 through 4. If set in the file, it overrides the F1
resolution choice and locks that menu item; leave it commented to choose
resolution in-game.

### Optional no-catchup profile

`--no-catchup` applies Silent's [Disable Catchup patch](https://github.com/CookiePLMonster/Console-Cheat-Codes/tree/master/PS2/Need%20for%20Speed%20Hot%20Pursuit%202/Disable%20Catchup)
to Quick Race and Career races. The normal race balance remains the default.
Build the profile once with
`bash scripts/build.sh "/absolute/path/to/game.iso" --no-catchup --no-explore`,
then run `bash scripts/play.sh --no-catchup`.
Set `no_catchup = true` in `.local/play.conf` to keep it selected; use
`--with-catchup` for a normal launch. Add your usual widescreen, language and
control flags to the build command when combining profiles.

The US disc executable is verified before the pinned patch is downloaded.
This cheat profile uses separate quick saves and copies your normal memory
card on first launch, so later cheat progress does not alter the normal card.
RetroAchievements is disabled while the cheat is selected.

### Optional speed boost profile

`--speed-boost` applies Silent's [Speed Boost patch](https://github.com/CookiePLMonster/Console-Cheat-Codes/tree/master/PS2/Need%20for%20Speed%20Hot%20Pursuit%202/Speed%20Boost%20for%20all%20cars),
making the cop-mode boost available to every car and mode through R3. Build
with `bash scripts/build.sh "/absolute/path/to/game.iso" --speed-boost --no-explore`,
then run `bash scripts/play.sh --speed-boost`. Set
`speed_boost = true` in `.local/play.conf` for ordinary launches; use
`--no-speed-boost` to turn it off for one launch. The two optional cheats can
be combined in one build by passing both flags. Speed Boost is off by default.

Cheat profiles have separate quick saves and memory cards copied from the
normal card on first launch. RetroAchievements stays disabled in any cheat
profile. The Xbox G923's right stick button and the PlayStation wheels' R3
button map to the game's R3 action; those wheel bindings need real hardware
confirmation.

### RetroAchievements

This Linux build includes the official [rcheevos](https://github.com/RetroAchievements/rcheevos)
client, pinned to v12.4.0. The US disc matches the existing
[97-achievement PS2 set](https://retroachievements.org/game/2999). The client
identifies the original disc even when the game runs with widescreen or control patches.

Sign in once from a terminal:

```sh
bash scripts/play.sh --ra-login
```

The password is sent over HTTPS and never saved. The returned login token is
stored in `.local/ra-credentials` with mode `0600` inside the game installation.
After that, `play.sh` enables casual achievements automatically and shows
unlock notifications in the game window. Set `achievements = false` in
`.local/play.conf` or pass `--no-achievements` to turn them off. The game still
runs without an account. Quick-loads reset achievement progress for the current
session, which avoids counting progress from before the loaded state. Hardcore
mode is not enabled because this runner supports gameplay patches, save-state
loads, and recorded input playback.

If an existing checkout is pinned to the previous upstream revision, move
`.local/ps2-native-recomp` to a backup name before running the build. Keep its
`games/nfshp2/player.ps2` memory card and `keys.ini` controller settings; copy
them into the new checkout after the build. Older quick saves may not load in
the upgraded runtime, so retain the backup until you no longer need them.

The compatibility patch adds chained disc reads. Upstream now handles SIF DMA
descriptors in scratchpad memory. The local patch contains no translated game
code. The script applies it automatically. When a controller is connected, its
game input takes priority over keyboard and mouse input, preventing Steam's
desktop mappings from sending duplicate PS2 buttons. Set
`PS2_KEYBOARD_WITH_PAD=1` if you intentionally want both input devices to
control player 1 and navigate the quick menu. F1 and other runner hotkeys
still work; while the quick menu is open, its keyboard navigation is ignored
when a controller is connected so Steam's desktop bindings cannot close it.
Builds can take several minutes. Use a timeout for unattended exploration runs:
a frame limit cannot stop a game that fails before advancing another frame.

SDL2 can also be built from its official source into `.local/deps`; this setup
automatically discovers `lib/` and `lib64/` there. The upgraded build was
smoke-tested with SDL2 2.32.10 and AMD Radeon RX 9070 XT on Vulkan. The
sandbox's software Vulkan renderer is much slower; hardware GPU access is
needed for a useful play test.

## Skip startup movies

```sh
bash scripts/play.sh --nointro --performance
bash scripts/play.sh --nointro --widescreen --performance
```

`--nointro` skips the startup movies and reaches **Press Start** without sending
controller input. No rebuild is needed. It supports the verified US executable
and generates private boot-time patches under `.local/nointro/`; your disc image
and extracted executable stay unchanged. Reward and making-of movie paths are
not targeted. The option is ignored when launching with `--load-state` or
`--replay`, which restore their own state.

## Widescreen 16:9

Build the separate widescreen profile from your own US disc image:

```sh
bash scripts/build.sh "/absolute/path/to/Need for Speed Hot Pursuit 2.iso" --widescreen --no-explore
bash scripts/play.sh --widescreen --performance
```

This downloads the [PCSX2 community patch](https://github.com/PCSX2/pcsx2_patches/blob/8afa626253d5fdcb23e660314779c91e6b8cbb8a/patches/SLUS-20362_1D2818AF.pnach)
privately and enables the projection correction by nemesis2000 and HUD correction
by Aero_. The patch revision and download checksum are pinned. The full game
executable's SHA-256 and US serial are checked: the PAL edition can share the
same PCSX2 CRC, so CRC alone is not enough.

Code patches are applied before translation. The launcher uses the matching
patched executable, translated binary, runtime patch list and 16:9 display.
Only the widescreen and HUD sections are enabled in this profile. The 60-fps
hack and controller changes in the downloaded file are left disabled.

The same PCSX2 file includes a one-instruction 60 FPS patch. An isolated
native build booted and reached a Hot Pursuit race with it; in a scripted
3,600-refresh run it produced about 3,470 pictures, versus about 2,770 without
the patch. That confirms a higher render cadence in this test, but it does not
establish real-time 60 FPS performance or race stability at higher render
scales. PCSX2's suggested 130% EE overclock is an emulator setting and has no
equivalent switch in this native runner. The patch is not part of the launcher
profiles pending a sustained gameplay and timing test.

The normal 4:3 build stays available with `bash scripts/play.sh --performance`.

Both profiles use the same in-game memory card path, while widescreen quick
saves are stored separately. Start widescreen from a cold boot or a widescreen
quick save; a 4:3 quick save contains previously initialized projection state.
The first widescreen build takes several minutes. It uses its own build folders
and reuses vector programs already observed in the normal build.

Widescreen increases the visible area; it is a visual feature, not a speed fix.
Cold boot, menus and an early race are the initial validation scope. Other
tracks, movies and a full playthrough remain unverified. Downloaded community
patches, patched game files and generated binaries stay in `.local/`.

## Classic and modern controller layouts

The original game offers classic setups A–D. The optional modern controls
profile enables Silent's pinned [trigger mapping patch](https://silentsblog.com/updates/2024/04/14/need-for-speed-hot-pursuit-2-ps2-trigger-control-mappings/),
which adds setups E–H to the game's own controller options. The new setups
use analog triggers for throttle and brake. You can still choose A–D in the
same menu. **Enabling the profile does not change the selected in-game setup:**
open **Options → Controller → Configuration**. Press left or right on the
directional pad while the setup letter is highlighted to cycle through A–H;
press Triangle to return to Controller. Select **Setup E, F, G or H**. Setup H
is based on the Xbox version of Hot Pursuit 2. If acceleration still uses A,
the game is still using one of the classic setups. To keep your choice after
restarting, return with Triangle, then use **Options → Save/Load → Save**.
Build the profile with the
other features you use:

```sh
bash scripts/build.sh "/absolute/path/to/game.iso" --widescreen --multilanguage --modern-controls --no-explore
bash scripts/play.sh --widescreen --multilanguage --modern-controls
```

Set `modern_controls = true` in `.local/play.conf` to use that profile on
ordinary launches. Use `--no-modern-controls` to return to the original
profile. The build keeps the original game executable and controller options.
The trigger patch is limited to the verified US disc executable.

If a Steam Controller opens Steam's keyboard or moves the HUD as you drive,
add the game directory's `play.sh` as a non-Steam game and launch it from
Steam with a gamepad layout. Steam's desktop layout can generate keyboard
events while the game is launched outside Steam; the runner filters duplicate
game input from those events, but it cannot stop Steam's own keyboard overlay.
See [Steam's non-Steam game instructions](https://help.steampowered.com/en/faqs/view/33E8-5EDF-24E6-4CFB).

### Logitech G29 and G923 wheels (Linux preview)

The Linux wheel input preview recognizes G29 PS3/PS4 mode (`046d:c24f`/`c260`),
G923 PlayStation PC mode (`046d:c266`), and G923 Xbox PC mode (`046d:c26e`).
The G923 is sold in separate PlayStation and Xbox editions. If a G29 in PS4
mode exposes no moving axes, switch it to PS3 mode. A G923 Xbox that appears
as `046d:c26d` is still in console mode and must be switched to PC mode by
the system before this mapping can use it. Build with `--modern-controls` to
add setups E–H. The mapping sends steering to the PS2 left stick, accelerator
to R2, brake to L2, and the wheel's face buttons and D-pad to PS2 buttons.
Choose the game's **Setup E, F, G or H** in **Options → Controller → Configuration** for
analog pedals; setups A–D use the original face-button throttle and brake.
The expected Linux axes are 0 for steering, 2 for accelerator and 3 for brake
on G29 and G923 PlayStation; G923 Xbox uses axes 0, 1 and 2 instead. The
mapping detects pedal direction from the resting axis value when available.
The wheel should occupy controller port 1. If Steam Input supplies a
second virtual gamepad, disable Steam Input for this game during the wheel
test. Set `PS2_PAD_LOG=1` before launch to log what reaches the PS2 pad.

This preview maps a PC wheel to the game's ordinary PS2 controller port.
It does not emulate a PS2 USB wheel or provide force feedback; gamepad rumble
is suppressed for these wheels. A custom SDL game controller mapping (through
`SDL_GAMECONTROLLERCONFIG` or `gamecontrollerdb.txt`) takes precedence over
the built-in wheel mapping if the axes or buttons differ on a particular setup.
The built-in mappings have hardware-free virtual wheel tests, but still need
real wheel tests before a release.

If a controller that has been used in the current session disconnects, the
quick menu opens and pauses the game. Reconnect it or another controller,
then choose **Resume**. An idle second controller can disconnect without
interrupting play.

## US disc language selection

Build an optional profile that enables the language menu using the two
instructions shared by Felixthecat1970 in [issue #1](https://github.com/gabegm/nfshp2-recomp/issues/1):

```sh
bash scripts/build.sh "/absolute/path/to/game.iso" --multilanguage --no-explore
bash scripts/play.sh --multilanguage --performance
```

The build checks the US disc serial, executable SHA-256 and original
instructions before applying the patch and translating the game. The ISO and
unpatched 4:3 build stay intact. To combine the language menu with widescreen,
build and launch with both `--widescreen` and `--multilanguage`. Each profile
has separate quick saves; they share the in-game memory card. The language
menu patch has not yet been checked across a full playthrough.

## Performance

The `--performance` preset disables texture predecode and uses 4x4 raster
tiles. Internal resolution remains controlled by the F1 menu unless
`PS2_SCALE` is set explicitly:

```sh
bash scripts/play.sh --performance
```

The upstream renderer changed substantially in this revision. The older local
renderer patches and their Intel UHD 620 benchmark results are retained in the
repository as historical experiments but are not applied to this build. This
preset changes work scheduling and texture handling, not the selected
resolution. It has not yet been benchmarked against the previous version. The new
upstream revision also includes its own renderer and threading improvements.
`PS2_DECODE`, `PS2_SCALE`, and `PS2_TILE` can be overridden in the environment.

The normal renderer compiles its nine main shader pipelines at startup and
builds the mipmap variant alongside them. A separate shader precompilation
step is unlikely to address stutters during a race. To capture the cause of
slow frames, add `PS2_HITCH_LOG = 40` to `.local/play.conf`, play a race, then
inspect the newest `ps2run_*.log` in the active profile's `logs/` directory.
The `[hitch]` lines time rendering, presenting, disc reads and other steps.
Remove the setting after collecting the log.

The Windows CI job builds and starts the patched runner using a synthetic ISO.
It requires no game assets and publishes no build artifacts. Windows game,
graphics, controller and memory card behaviour still require testing on native
Windows hardware.

Run the setup tests with:

```sh
python3 -m unittest discover -s tests
```

[PERFORMANCE_PLAN.md](PERFORMANCE_PLAN.md), [OPTIMIZATION.md](OPTIMIZATION.md),
and [NATIVE_RENDERER.md](NATIVE_RENDERER.md) document the older renderer work.
Their patch details and performance figures do not describe the current build.

## Publication policy

Publish only the reviewed setup files and runtime patch. Do not publish disc images, extracted
executables or assets, translated game source, game binaries, memory dumps,
save states, saves, screenshots or recordings. The pre-existing `src/` directory
is game-derived source and is deliberately excluded, as is all local build output.
The ignore file permits only the documented setup files and patch; do not force-add data.

Before publishing, inspect the full Git history and staged diff, then run:

```sh
python3 scripts/check-public-files.py
git diff --cached
```

The checker examines tracked filenames. Review contents and previous commits separately.
Keep upstream copyright and license notices with any upstream code you redistribute.
The patch includes small amounts of upstream context under the MIT license;
its notice is in `patches/LICENSE.upstream`. No game source is included.
The setup scripts are MIT licensed (see `LICENSE`). This project is unofficial
and is not affiliated with EA or Sony. Game and platform names belong to their owners.
