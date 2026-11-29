#!/usr/bin/env bash
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
revision=998cbc152292d63a8d93c21bb449c5c8103f12ff
ra_revision=2ad0b8672f68a48148620164510b963039e49eb1
upstream="${NFSHP2_UPSTREAM:-$root/.local/ps2-native-recomp}"
if [ $# -lt 1 ] || [ ! -f "$1" ]; then
  echo 'Usage: bash scripts/build.sh "/absolute/path/to/your/disc.iso" [port.sh options]' >&2
  exit 2
fi
image="$(cd "$(dirname "$1")" && pwd)/$(basename "$1")"
case "${image,,}" in
  *.iso) ;;
  *) echo 'Provide an unpacked .iso disc image.' >&2; exit 2 ;;
esac
shift
game=nfshp2
wide=0
multilanguage=0
modern_controls=0
no_catchup=0
speed_boost=0
port_args=()
for arg in "$@"; do
  if [ "$arg" = "--widescreen" ]; then
    wide=1
  elif [ "$arg" = "--multilanguage" ]; then
    multilanguage=1
  elif [ "$arg" = "--modern-controls" ]; then
    modern_controls=1
  elif [ "$arg" = "--no-catchup" ]; then
    no_catchup=1
  elif [ "$arg" = "--speed-boost" ]; then
    speed_boost=1
  else
    port_args+=("$arg")
  fi
done
if [ "$wide" = 1 ]; then game+=-wide; fi
if [ "$multilanguage" = 1 ]; then game+=-lang; fi
if [ "$modern_controls" = 1 ]; then game+=-modern; fi
if [ "$no_catchup" = 1 ]; then game+=-nocatchup; fi
if [ "$speed_boost" = 1 ]; then game+=-boost; fi
if [ -d "$root/.local/deps" ]; then
  export CMAKE_PREFIX_PATH="$root/.local/deps${CMAKE_PREFIX_PATH:+:$CMAKE_PREFIX_PATH}"
  export PKG_CONFIG_PATH="$root/.local/deps/lib64/pkgconfig:$root/.local/deps/lib/pkgconfig${PKG_CONFIG_PATH:+:$PKG_CONFIG_PATH}"
  export LD_LIBRARY_PATH="$root/.local/deps/lib64:$root/.local/deps/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
  export CPLUS_INCLUDE_PATH="$root/.local/deps/include${CPLUS_INCLUDE_PATH:+:$CPLUS_INCLUDE_PATH}"
fi
command -v pkg-config >/dev/null
pkg-config --exists sdl2 || {
  echo 'SDL2 development files are required (Fedora/Aurora container: SDL2-devel).' >&2
  exit 1
}
if pkg-config --exists x11; then
  export CPLUS_INCLUDE_PATH="$(pkg-config --variable=includedir x11)${CPLUS_INCLUDE_PATH:+:$CPLUS_INCLUDE_PATH}"
fi
mkdir -p "$root/.local"
if [ ! -d "$root/.local/rcheevos/.git" ]; then
  git clone --depth 1 --branch v12.4.0 https://github.com/RetroAchievements/rcheevos.git "$root/.local/rcheevos"
fi
if [ "$(git -C "$root/.local/rcheevos" rev-parse HEAD)" != "$ra_revision" ]; then
  echo "Expected rcheevos revision $ra_revision; inspect the local checkout before proceeding." >&2
  exit 1
fi
export NFSHP2_REPO_ROOT="$root"
if [ ! -d "$upstream/.git" ]; then
  git clone https://github.com/exoteric33/ps2-native-recomp.git "$upstream"
  git -C "$upstream" checkout --detach "$revision"
fi
# Resolve an installation symlink so CMake keeps using its original build path.
upstream="$(cd "$upstream" && pwd -P)"
if [ "$(git -C "$upstream" rev-parse HEAD)" != "$revision" ]; then
  echo "Expected upstream revision $revision; inspect the local checkout before proceeding." >&2
  exit 1
fi
if ! (cd "$upstream" && ROOT="$upstream" cxx_tools=1 bash -c '. scripts/cxx.sh' > /dev/null); then
  if command -v dnf > /dev/null; then
    echo 'Fedora: install clang and a C++20 standard library with <format>, then retry.' >&2
  fi
  exit 1
fi
python3 "$root/scripts/apply-runtime-patches.py" "$upstream" \
  "$root/patches/runtime-compatibility.patch" \
  "$root/patches/controller-input.patch" \
  "$root/patches/controller-menu.patch" \
  "$root/patches/controller-menu-input.patch" \
  "$root/patches/controller-disconnect.patch" \
  "$root/patches/retroachievements.patch" \
  "$root/patches/retroachievements-state.patch" \
  "$root/patches/wheel-input.patch"
if [ "$wide" = 1 ]; then
  wide_patch=$(python3 "$root/scripts/fetch-widescreen.py" "$image")
  port_args+=(--widescreen --pnach "$wide_patch" --pnach-section 'Widescreen 16:9' --pnach-section 'HUD fixed for widescreen')
  # Reuse already observed vector programs; all remain private game data.
  mkdir -p "$upstream/games/$game/vu1"
  for program in "$upstream/games/nfshp2/vu1/"*.bin; do
    [ -f "$program" ] || continue
    [ -e "$upstream/games/$game/vu1/$(basename "$program")" ] || cp "$program" "$upstream/games/$game/vu1/"
  done
fi
if [ "$modern_controls" = 1 ]; then
  if [ "$wide" != 1 ]; then
    controls_patch=$(python3 "$root/scripts/fetch-widescreen.py" "$image")
    port_args+=(--pnach "$controls_patch")
  fi
  port_args+=(--pnach-section 'Trigger control mappings')
fi
if [ "$multilanguage" = 1 ]; then
  language_patch=$(python3 "$root/scripts/multilanguage.py" "$image")
  port_args+=(--pnach "$language_patch" --pnach-section 'Unlock multilanguage for USA')
fi
if [ "$no_catchup" = 1 ]; then
  catchup_patch=$(python3 "$root/scripts/fetch-cheat.py" no-catchup "$image")
  port_args+=(--pnach "$catchup_patch" --pnach-section 'Disable Catchup')
fi
if [ "$speed_boost" = 1 ]; then
  boost_patch=$(python3 "$root/scripts/fetch-cheat.py" speed-boost "$image")
  port_args+=(--pnach "$boost_patch" --pnach-section 'Speed Boost for all cars')
fi
# Upstream reuses a game's previous image. Refuse an accidental disc switch.
if [ -e "$upstream/games/$game/disc.iso" ] && ! [ "$image" -ef "$upstream/games/$game/disc.iso" ]; then
  echo 'A different image is already configured; use a separate checkout for another disc.' >&2
  exit 1
fi
# Run from private storage: runtime caches, reports and saves also stay here.
cd "$upstream"
export PS2_JOBS="${PS2_JOBS:-4}"
export CCACHE_DIR="${CCACHE_DIR:-$root/.local/ccache}"
bash scripts/setup.sh --native-only
bash scripts/port.sh "$game" "$image" --native-only "${port_args[@]}"
if [ "$wide" = 1 ] || [ "$multilanguage" = 1 ] || [ "$modern_controls" = 1 ] || [ "$no_catchup" = 1 ] || [ "$speed_boost" = 1 ]; then
  launch=(bash scripts/play.sh)
  if [ "$wide" = 1 ]; then launch+=(--widescreen); fi
  if [ "$multilanguage" = 1 ]; then launch+=(--multilanguage); fi
  if [ "$modern_controls" = 1 ]; then launch+=(--modern-controls); fi
  if [ "$no_catchup" = 1 ]; then launch+=(--no-catchup); fi
  if [ "$speed_boost" = 1 ]; then launch+=(--speed-boost); fi
  echo "From the setup directory, play with: ${launch[*]}"
fi
