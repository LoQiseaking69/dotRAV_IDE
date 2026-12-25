"""MuJoCo engine + bundled models."""
from pathlib import Path

import pytest

mujoco = pytest.importorskip("mujoco")
from physics_engine.engine import PhysicsEngine  # noqa: E402
from physics_engine.exceptions import ModelLoadError  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("model", ["starter_model.xml", "kestrel.xml", "morty.xml"])
def test_models_load_and_step(model):
    e = PhysicsEngine()
    e.load_model_from_path(str(ROOT / "models" / model))
    t0 = e.simulation_time
    for _ in range(50):
        e.step()
    assert e.simulation_time > t0
    assert e.model.nu > 0


def test_kestrel_shape():
    e = PhysicsEngine()
    e.load_model_from_path(str(ROOT / "models" / "kestrel.xml"))
    assert e.model.nu == 44          # 12 leg, 2 toe, 2 waist, 2 neck, 2 shrug, 12 arm and 12 finger actuators
    names = [e.model.actuator(i).name for i in range(e.model.nu)]
    for side in ("left", "right"):
        for f in ("index", "middle", "ring", "little", "thumb", "thumb_swing"):
            assert f"{side}_{f}_motor" in names
        assert f"{side}_toe_motor" in names
        assert f"{side}_shrug_motor" in names
        assert f"{side}_wrist_z_motor" in names and f"{side}_wrist_y_motor" in names
    for j in ("waist_y", "neck_z", "neck_y"):
        assert f"{j}_motor" in names


def test_morty_shape():
    e = PhysicsEngine()
    e.load_model_from_path(str(ROOT / "models" / "morty.xml"))
    assert e.model.nu == 18          # 12 leg + 6 arm actuators
    assert e.model.nsensor >= 60


def test_bad_paths():
    e = PhysicsEngine()
    with pytest.raises(ModelLoadError):
        e.load_model_from_path(str(ROOT / "nope.xml"))
    with pytest.raises(ModelLoadError):
        e.load_model_from_path(str(ROOT / "README.md"))
