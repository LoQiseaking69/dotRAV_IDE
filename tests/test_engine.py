"""MuJoCo engine + bundled models."""
from pathlib import Path

import pytest

mujoco = pytest.importorskip("mujoco")
from physics_engine.engine import PhysicsEngine  # noqa: E402
from physics_engine.exceptions import ModelLoadError  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("model", ["starter_model.xml", "kestrel.xml"])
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


def test_kestrel_draws_its_cad_parts_over_simple_physics():
    import mujoco
    e = PhysicsEngine()
    e.load_model_from_path(str(ROOT / "models" / "kestrel.xml"))
    m = e.model
    assert m.nmesh == 130            # one mesh per body and colour, from the 3D Builds CAD parts
    meshes = [g for g in range(m.ngeom) if m.geom_type[g] == mujoco.mjtGeom.mjGEOM_MESH]
    assert len(meshes) == 130
    assert all(m.geom_contype[g] == 0 and m.geom_conaffinity[g] == 0 for g in meshes)   # drawn only
    touching = [g for g in range(m.ngeom) if m.geom_contype[g] or m.geom_conaffinity[g]]
    assert len(touching) == 20       # the floor, 4 soles and 15 simple shapes
    assert abs(sum(m.body_mass) - 73.123) < 1e-3


def test_bad_paths():
    e = PhysicsEngine()
    with pytest.raises(ModelLoadError):
        e.load_model_from_path(str(ROOT / "nope.xml"))
    with pytest.raises(ModelLoadError):
        e.load_model_from_path(str(ROOT / "README.md"))
