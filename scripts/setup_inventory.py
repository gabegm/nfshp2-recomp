"""One explicit setup-file list for both portable distributions."""
from pathlib import Path
import shutil
import sys

from nfshp2 import RUNTIME_PATCHES

ROOT = Path(__file__).resolve().parents[1]
COMMON = (
    "README.md", "LICENSE", "scripts/build.sh", "scripts/play.sh",
    "scripts/nfshp2.py", "scripts/build_state.py", "scripts/setup_inventory.py",
    "scripts/ra-login.py", "scripts/apply-runtime-patches.py",
    "scripts/fetch-widescreen.py", "scripts/fetch-cheat.py",
    "scripts/multilanguage.py", "scripts/nointro.py", "src/retroachievements.cpp",
    "src/retroachievements.hpp", "patches/LICENSE.upstream",
    *(f"patches/{patch}.patch" for patch in RUNTIME_PATCHES),
)
GRAPHICAL = COMMON + ("scripts/build.cmd", "scripts/play.cmd", "launcher/THIRD_PARTY.md")


def stage(destination, graphical):
    for name in GRAPHICAL if graphical else COMMON:
        output = destination / name
        output.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, output)
    if not graphical:
        shutil.copy2(ROOT / "scripts/nfshp2-launcher", destination / "nfshp2-launcher")
        shutil.copy2(ROOT / "recomplauncher.json", destination / "recomplauncher.json")


if __name__ == "__main__":
    stage(Path(sys.argv[1]), graphical=False)
