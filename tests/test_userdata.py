"""First-run copy of the sample workspace and models into the user's folder."""

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# An installed build: sys.frozen makes base() copy out to RAVIDE_HOME instead of editing in place.
_PROBE = (
    "import sys; sys.frozen = True; sys.path.insert(0, {root!r}); "
    "from gui.ide import userdata; m = userdata.models(); w = userdata.workspace(); "
    "assert (m / 'kestrel.xml').is_file(), 'kestrel.xml missing'; assert w.is_dir(), 'workspace missing'"
)


def test_copies_out_once(tmp_path):
    env = dict(os.environ, RAVIDE_HOME=str(tmp_path / "home"))
    r = subprocess.run([sys.executable, "-c", _PROBE.format(root=str(ROOT))], env=env,
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    assert sorted(p.name for p in (tmp_path / "home").iterdir()) == ["models", "workspace"]


def test_two_copies_started_together(tmp_path):
    # A double click on a slow machine starts two IDEs that both find the folder missing; before
    # the fix the slower one's copytree hit the folder the faster one had made and crashed.
    for round_ in range(8):
        env = dict(os.environ, RAVIDE_HOME=str(tmp_path / f"home{round_}"))
        procs = [subprocess.Popen([sys.executable, "-c", _PROBE.format(root=str(ROOT))], env=env,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                 for _ in range(4)]
        for p in procs:
            out, err = p.communicate(timeout=120)
            assert p.returncode == 0, err
        left = sorted(p.name for p in (tmp_path / f"home{round_}").iterdir())
        assert left == ["models", "workspace"], left  # no temporary copies left behind


def test_shipped_models_update_without_losing_user_edits(tmp_path):
    from gui.ide.userdata import refresh_shipped_models
    src, dst = tmp_path / "shipped", tmp_path / "user"
    (src / "meshes" / "k").mkdir(parents=True)
    dst.mkdir()
    (src / "k.xml").write_text("new")
    (src / "meshes" / "k" / "a.stl").write_text("mesh")
    (dst / "k.xml").write_text("copied out by an older version")
    (dst / "mine.xml").write_text("the user's own model")
    refresh_shipped_models(src, dst)
    assert (dst / "k.xml").read_text() == "new"
    assert (dst / ".ravide-backup" / "k.xml").read_text() == "copied out by an older version"
    assert (dst / "meshes" / "k" / "a.stl").is_file()
    assert (dst / "mine.xml").read_text() == "the user's own model"
    # an untouched copy follows the next update; an edited one is kept aside first
    (src / "k.xml").write_text("newer")
    refresh_shipped_models(src, dst)
    assert (dst / "k.xml").read_text() == "newer"
    (src / "k.xml").write_text("newest")
    (dst / "k.xml").write_text("edited by the user")
    refresh_shipped_models(src, dst)
    assert (dst / "k.xml").read_text() == "newest"
    assert (dst / ".ravide-backup" / "k.xml").read_text() == "edited by the user"
