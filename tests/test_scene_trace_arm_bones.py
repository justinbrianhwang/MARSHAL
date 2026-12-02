from types import SimpleNamespace

from marshal_bench.scenarios.scene_trace import _arm_bones


def test_arm_bones_records_world_joint_positions_only():
    def bone(name, xyz):
        location = SimpleNamespace(x=xyz[0], y=xyz[1], z=xyz[2])
        return SimpleNamespace(name=name, world=SimpleNamespace(location=location))

    actor = SimpleNamespace(get_bones=lambda: SimpleNamespace(bone_transforms=[
        bone("crl_foreArm__R", (1.23456, 2.0, 3.0)),
        bone("crl_hand__R", (4.0, 5.0, 6.0)),
        bone("crl_Head", (7.0, 8.0, 9.0)),
    ]))

    assert _arm_bones(actor) == [
        {"name": "crl_foreArm__R", "x": 1.2346, "y": 2.0, "z": 3.0},
        {"name": "crl_hand__R", "x": 4.0, "y": 5.0, "z": 6.0},
    ]
