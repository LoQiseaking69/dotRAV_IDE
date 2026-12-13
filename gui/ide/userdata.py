"""Where editable content lives.

In a source checkout everything is edited in place. In an installed build (PyInstaller bundle
under Program Files, which is read-only) the bundled ``workspace/`` and ``models/`` are copied
once to ``~/Documents/RAV IDE`` (or an existing ``~/Documents/HermiSim`` from before the
rebrand) so sample projects can write weights, VCDs and netlists.
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _writable(p: Path) -> bool:
    try:
        probe = p / ".ravide-write-test"
        probe.write_text("x")
        probe.unlink()
        return True
    except OSError:
        return False


def _documents() -> Path:
    if os.name == "nt":
        prof = os.environ.get("USERPROFILE")
        if prof and (Path(prof) / "Documents").is_dir():
            return Path(prof) / "Documents"
    docs = Path.home() / "Documents"
    return docs if docs.is_dir() else Path.home()


def base() -> Path:
    """Directory containing ``workspace/`` and ``models/`` that the user may edit."""
    frozen = getattr(sys, "frozen", False)
    if not frozen and _writable(ROOT):
        return ROOT
    home = os.environ.get("RAVIDE_HOME") or os.environ.get("HERMISIM_HOME")
    if home:
        dest = Path(home)
    else:
        legacy, dest = _documents() / "HermiSim", _documents() / "RAV IDE"
        if legacy.is_dir() and not dest.exists():
            dest = legacy  # keep using the projects a HermiSim install already copied out
    for sub in ("workspace", "models"):
        src, dst = ROOT / sub, dest / sub
        if src.is_dir() and not dst.exists():
            _copy_into_place(src, dst)
        elif src.is_dir():
            # add newly shipped sample projects/models without touching the user's edits
            for item in src.iterdir():
                if not (dst / item.name).exists():
                    _copy_into_place(item, dst / item.name)
    return dest


def _copy_into_place(src: Path, dst: Path) -> None:
    """Copy ``src`` (a folder or a file) to ``dst``, safely against a second IDE doing the same.

    Two copies of the IDE started together (a double click on a slow machine) both found the user
    folder missing and both copied into it; the slower copy's ``copytree`` then failed on the
    folder the faster one had just made, and the IDE crashed before its window opened. The copy
    now goes to a private temporary name and is renamed into place, so a reader never sees a
    half-copied folder, and losing the race (or any copy error) leaves the other copy's result
    in place and is logged instead of raised.
    """
    tmp = dst.with_name(f".{dst.name}.copy-{os.getpid()}")
    try:
        if src.is_dir():
            shutil.copytree(src, tmp, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        else:
            tmp.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, tmp)
        if dst.exists():
            return  # the other copy finished first
        os.replace(tmp, dst)
    except OSError as e:
        if not dst.exists():
            print(f".RAV IDE: could not copy {src} to {dst}: {e}", file=sys.stderr)
    finally:
        if tmp.is_dir():
            shutil.rmtree(tmp, ignore_errors=True)
        elif tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


_BASE: Path | None = None


def workspace() -> Path:
    global _BASE
    if _BASE is None:
        _BASE = base()
    return _BASE / "workspace"


def models() -> Path:
    global _BASE
    if _BASE is None:
        _BASE = base()
    return _BASE / "models"
