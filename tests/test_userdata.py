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
    "assert (m / 'morty.xml').is_file(), 'morty.xml missing'; assert w.is_dir(), 'workspace missing'"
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
