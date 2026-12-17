import pytest

from blender_gpp import scene


@pytest.fixture(autouse=True)
def empty_scene():
    scene.reset_scene()
    yield
