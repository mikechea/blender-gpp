import pytest
from PIL import Image

from blender_gpp import scene
from blender_gpp.scene import SceneError


def approx3(values, expected, tol=1e-3):
    return all(abs(a - b) <= tol for a, b in zip(values, expected, strict=True))


@pytest.mark.parametrize("kind", ["cube", "cylinder", "cone", "sphere", "torus"])
def test_add_primitive_rests_on_its_location_at_requested_size(kind):
    part = scene.add_primitive(kind, "p", size=[2, 1, 3], location=[1, 2, 0.5])

    assert approx3(part["size"], [2, 1, 3])
    assert approx3(part["bounds_min"], [0, 1.5, 0.5])
    assert approx3(part["bounds_max"], [2, 2.5, 3.5])


def test_plane_ignores_z_size():
    part = scene.add_primitive("plane", "ground", size=[4, 4, 1])

    assert approx3(part["size"], [4, 4, 0])


def test_segments_control_low_poly_count():
    coarse = scene.add_primitive("cylinder", "coarse", size=[1, 1, 1], segments=6)
    fine = scene.add_primitive("cylinder", "fine", size=[1, 1, 1], segments=24)

    assert coarse["polys"] < fine["polys"]


def test_duplicate_name_is_rejected_with_hint():
    scene.add_primitive("cube", "rock", size=[1, 1, 1])

    with pytest.raises(SceneError) as err:
        scene.add_primitive("cube", "rock", size=[1, 1, 1])
    assert "already exists" in err.value.error


def test_unknown_part_suggests_close_match():
    scene.add_primitive("cylinder", "tower", size=[1, 1, 6])
    scene.add_primitive("cube", "rock", size=[3, 3, 1])

    with pytest.raises(SceneError) as err:
        scene.transform("towr", location=[0, 0, 1])
    assert "'tower'" in err.value.hint
    assert "rock" in err.value.hint


def test_transform_resizes_without_moving_base():
    scene.add_primitive("cylinder", "tower", size=[1, 1, 4], location=[0, 0, 1])

    part = scene.transform("tower", size=[1, 1, 6])

    assert approx3(part["size"], [1, 1, 6])
    assert part["bounds_min"][2] == pytest.approx(1)
    assert part["bounds_max"][2] == pytest.approx(7)


def test_transform_requires_a_change():
    scene.add_primitive("cube", "box", size=[1, 1, 1])

    with pytest.raises(SceneError):
        scene.transform("box")


def test_rotation_is_in_degrees():
    part = scene.add_primitive("cube", "beam", size=[4, 1, 1], rotation_deg=[0, 0, 90])

    assert part["rotation_deg"] == [0, 0, 90]
    assert part["bounds_max"][1] - part["bounds_min"][1] == pytest.approx(4, abs=1e-3)


def test_duplicate_copies_with_offset():
    scene.add_primitive("cube", "window", size=[0.3, 0.1, 0.4], location=[0, 0, 2])
    scene.set_material("window", "#ffd166")

    copy = scene.duplicate("window", "window_2", offset=[0, 0, 1])

    assert copy["location"] == [0, 0, 3]
    assert copy["color"] == "#ffd166"


def test_delete_lists_remaining_parts():
    scene.add_primitive("cube", "a", size=[1, 1, 1])
    scene.add_primitive("cube", "b", size=[1, 1, 1])

    assert scene.delete("a") == {"deleted": "a", "remaining": ["b"]}


def test_set_material_records_color_and_rejects_bad_hex():
    scene.add_primitive("cube", "box", size=[1, 1, 1])

    assert scene.set_material("box", "#C0392B")["color"] == "#c0392b"
    with pytest.raises(SceneError) as err:
        scene.set_material("box", "red")
    assert "hex" in err.value.hint


def test_modifier_of_same_kind_updates_instead_of_stacking():
    scene.add_primitive("cube", "box", size=[1, 1, 1])
    scene.add_modifier("box", "bevel", width=0.1)

    part = scene.add_modifier("box", "bevel", width=0.02, segments=2)

    assert part["modifiers"] == [{"kind": "bevel", "width": 0.02, "segments": 2}]


def test_array_extends_bounds():
    scene.add_primitive("cube", "post", size=[0.2, 0.2, 1])

    part = scene.add_modifier("post", "array", count=5, offset=[1, 0, 0])

    assert part["bounds_max"][0] == pytest.approx(4.1, abs=1e-3)


def test_boolean_difference_applies_and_removes_target():
    scene.add_primitive("cube", "wall", size=[2, 0.2, 2])
    scene.add_primitive("cube", "hole", size=[0.5, 1, 0.5], location=[0, -0.4, 0.75])

    part = scene.add_modifier("wall", "boolean", operation="difference", target="hole")

    assert part["removed_target"] == "hole"
    assert part["modifiers"] == []
    assert part["polys"] > 6
    assert [p["name"] for p in scene.list_scene()["parts"]] == ["wall"]


def test_boolean_rejects_self_target():
    scene.add_primitive("cube", "wall", size=[1, 1, 1])

    with pytest.raises(SceneError):
        scene.add_modifier("wall", "boolean", target="wall")


def test_modifier_validates_params():
    scene.add_primitive("cube", "box", size=[1, 1, 1])

    with pytest.raises(SceneError) as err:
        scene.add_modifier("box", "array", count=3)
    assert "offset" in err.value.error


def test_list_scene_reports_totals():
    scene.add_primitive("cube", "rock", size=[3, 3, 1])
    scene.add_primitive("cylinder", "tower", size=[1, 1, 5], location=[0, 0, 1])

    result = scene.list_scene()

    assert result["count"] == 2
    assert result["bounds_max"][2] == pytest.approx(6)
    assert result["polys"] == sum(p["polys"] for p in result["parts"])


def test_render_views_writes_contact_sheet(tmp_path):
    scene.add_primitive("cube", "rock", size=[3, 3, 1])
    scene.set_material("rock", "#6b6b6b")

    path = scene.render_views(str(tmp_path / "views.png"), resolution=256)

    with Image.open(path) as img:
        assert img.size == (256, 256)
    assert scene.list_scene()["count"] == 1


def test_render_views_on_empty_scene_errors():
    with pytest.raises(SceneError):
        scene.render_views()


def test_export_glb_writes_binary_gltf(tmp_path):
    scene.add_primitive("cube", "box", size=[1, 1, 1])
    scene.add_modifier("box", "bevel")

    result = scene.export_glb(str(tmp_path / "out" / "box.glb"))

    with open(result["path"], "rb") as f:
        assert f.read(4) == b"glTF"


def test_save_and_load_blend_restores_scene(tmp_path):
    scene.add_primitive("cube", "keep", size=[1, 1, 1])
    path = str(tmp_path / "best.blend")
    scene.save_blend(path)
    scene.delete("keep")
    scene.add_primitive("cone", "worse", size=[1, 1, 1])

    restored = scene.load_blend(path)

    assert [p["name"] for p in restored["parts"]] == ["keep"]
