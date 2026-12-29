"""Source-level checks use PMX indices, not exported or pruned skeletons."""
import copy
import json
from types import SimpleNamespace
import unittest

from mmd2max.pmx import Bone, Header, Morph, PMXModel, Vertex
from mmd2max.source_audit import audit_source


def bone(name, x=0., *, parent=-1, flags=0x1a, grant=-1, ratio=0., **kwargs):
    return Bone(name, "", (x, 0., 0.), parent, 0, flags, inherit_parent_index=grant,
                inherit_weight=ratio, **kwargs)


def vertex(x, *weights):
    return Vertex((x, 0., 0.), (0., 1., 0.), (0., 0.), list(weights))


def fixture(bones, vertices=(), faces=(), **kwargs):
    header = Header(2.0, "utf-8", 0, 1, 1, 1, 1, 1, 1)
    materials = [SimpleNamespace(name="饰", index_count=len(faces) * 3)] if faces else []
    return PMXModel("fixture", "", header, list(vertices), list(faces), [], materials,
                    list(bones), **kwargs)


def joint(name, rigid_a, rigid_b):
    return SimpleNamespace(name=name, rigid_a=rigid_a, rigid_b=rigid_b)


class SourceAuditTests(unittest.TestCase):
    def test_self_grant_options_keep_the_bone_and_surface_its_dependencies(self):
        bones = [
            bone("root"),
            bone("gear", parent=0, flags=0x0f1e, grant=1, ratio=.5),
            bone("tip", parent=0),
            bone("controller", parent=0, flags=0x36, ik_target_index=2,
                 ik_iterations=20, ik_angle_limit=0., ik_links=(1,)),
        ]
        vertices = (vertex(1, (1, 1.)), vertex(1, (1, .5), (0, .5)),
                    vertex(0, (0, 1.)), vertex(3, (1, 1.)))  # Last vertex is orphaned.
        morphs = [
            Morph("turn", "", 4, 2, [(1, (0., 0., 0.), (0., .1, 0., .995))]),
            Morph("identity", "", 4, 2, [(1, (0., 0., 0.), (0., 0., 0., -1.))]),
            Morph("vertex", "", 4, 1, [(1, (9., 0., 0.))]),
        ]
        model = fixture(bones, vertices, [(0, 1, 2)], morphs=morphs)
        snapshot = copy.deepcopy(model)
        report = audit_source(model)
        self.assertEqual(snapshot, model)
        self.assertEqual(report, json.loads(json.dumps(report, allow_nan=False)))
        row, = report["self_inheritance"]
        self.assertEqual((row["source_index"], row["rotation"], row["translation"]), (1, True, True))
        options = row["options"]
        self.assertEqual(options["remove_translation"], dict(
            flags=0x0d1e, source_index=1, weight=.5, rotation=True, translation=False))
        self.assertEqual(options["remove_self_inheritance"], dict(
            flags=0x0c1e, source_index=-1, weight=0., rotation=False, translation=False))
        usage = row["usage"]
        self.assertEqual((usage["weighted_vertices"], usage["mesh_vertices"],
                          usage["mesh_weight_sum"]), (3, 2, 1.5))
        self.assertEqual(usage["materials"], [dict(index=0, name="饰", vertices=2)])
        self.assertEqual(usage["ik_links"], [3])
        self.assertEqual(usage["rigid_bodies"], [])
        self.assertEqual([m["nonzero"] for m in usage["bone_morphs"]], [True, False])
        self.assertEqual(report["ik"][0]["issues"],
                         ["nonpositive_angle_limit", "link_outside_target_ancestry"])
        self.assertEqual(report["ik"][0]["nonancestor_links"], [1])
        self.assertEqual(report["summary"]["ik_issues"], 1)

    def test_translation_only_and_physics_references_use_original_indices(self):
        model = fixture(
            [bone("spare"), bone("offset", flags=0x21a, grant=1, ratio=1.),
             bone("driven", flags=0x11a, grant=1, parent=1, ratio=.5)],
            rigid_bodies=[SimpleNamespace(name="body", bone_index=1, physics_mode=2)],
            joints=[joint("tether", 0, -1)])
        row, = audit_source(model)["self_inheritance"]
        self.assertEqual(row["options"]["remove_translation"], row["options"]["remove_self_inheritance"])
        self.assertEqual(row["usage"]["rigid_bodies"][0]["physics_mode"], 2)
        self.assertEqual(row["usage"]["joints"], [0])
        self.assertEqual(row["usage"]["grant_users"], [2])
        self.assertEqual(row["usage"]["children"], [2])

    def test_multiple_self_grants_share_a_vertex_and_joint_without_duplicate_counts(self):
        bones = [bone("a", flags=0x21a, grant=0), bone("b", flags=0x31a, grant=1),
                 bone("c", parent=0, flags=0x11a, grant=1)]
        bodies = [SimpleNamespace(bone_index=b, name=str(i), physics_mode=0)
                  for i, b in enumerate((0, 1, 1))]
        model = fixture(bones, [vertex(0, (0, .2), (0, .3), (1, .5)),
                                vertex(1, (0, 1.)), vertex(2, (1, 1.))],
                        [(0, 1, 2), (1, 0, 2)], rigid_bodies=bodies,
                        joints=[joint("one", 0, 1), joint("two", 1, 2)])
        a, b = [q["usage"] for q in audit_source(model)["self_inheritance"]]
        self.assertEqual(a["children"], [2])
        self.assertEqual(b["grant_users"], [2])
        self.assertEqual((a["joints"], b["joints"]), ([0], [0, 1]))
        for usage in (a, b):
            self.assertEqual(usage["mesh_weight_sum"], 1.5)
            self.assertEqual(usage["materials"][0]["vertices"], 2)

    def test_float32_one_percent_is_not_classified_as_residue(self):
        bones = [bone("左ひざ", 1), bone("右ひざ", -1)]
        model = fixture(bones, [vertex(1, (0, .9900000095), (1, .0099999905)),
                                vertex(1, (0, .99001), (1, .00999))])
        self.assertEqual(audit_source(model)["side_weights"]["mixed_examples"], [0])

    def test_cycles_exclude_disabled_zero_weight_and_external_keys(self):
        model = fixture([
            bone("entry", flags=0x100, grant=1, ratio=.5),
            bone("a", flags=0x100, grant=2, ratio=-1.),
            bone("b", flags=0x200, grant=1, ratio=.5),
            bone("stale", flags=0x2000, grant=3, ratio=1., external_parent=3),
            bone("zero", flags=0x200, grant=5, ratio=0.),
            bone("end", flags=0x100, grant=4, ratio=.5)])
        report = audit_source(model)
        self.assertEqual(report["inheritance_cycles"], [[1, 2]])
        self.assertEqual(report["self_inheritance"], [])

    def test_joint_name_collisions_are_not_treated_as_identical_constraints(self):
        model = fixture([], joints=[joint("A", 1, 2), joint("", 1, 2), joint("A", 2, 3),
                                    joint("B", 2, 3), joint("A", 3, 4), joint("", 3, 4)])
        report = audit_source(model)
        group, = report["duplicate_joints"]
        self.assertEqual([j["index"] for j in group["members"]], [0, 2, 4])
        self.assertEqual(group["distinct_pairs"], 3)
        self.assertEqual(report["summary"]["duplicate_joint_excess"], 2)

    def test_ik_distinguishes_unknown_empty_and_bad_links_from_valid_chains(self):
        def chain(name, links):
            return bone(name, flags=0x20, ik_target_index=2, ik_iterations=40,
                        ik_angle_limit=2., ik_links=links)
        model = fixture([bone("hip"), bone("knee", parent=0), bone("ankle", parent=1),
                         chain("normal", (1, 0)), chain("unrecorded", None), chain("empty", ()),
                         chain("bad", (-1, 1, 1, 10)), bone("IK in name only")])
        rows = audit_source(model)["ik"]
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[0]["issues"], [])
        self.assertEqual(rows[1]["issues"], [])
        self.assertIsNone(rows[1]["links"])
        self.assertEqual(rows[2]["issues"], ["empty_links"])
        self.assertEqual(rows[3]["issues"], ["duplicate_links", "invalid_link"])

    def test_link_limits_are_json_safe_and_do_not_imply_a_broken_locked_axis(self):
        limits = ((-3.14, 0., 0.), (-.01, 0., 0.))
        model = fixture([bone("knee"), bone("ankle", parent=0),
                         bone("leg IK", flags=0x20, ik_target_index=1, ik_iterations=40,
                              ik_angle_limit=2., ik_links=(0,), ik_limits=(limits,))])
        chain, = audit_source(model)["ik"]
        self.assertEqual(chain["limits"], [[list(v) for v in limits]])
        self.assertEqual(chain["issues"], [])
        model.bones[2].ik_limits = (((float("nan"), 0., 0.), limits[1]),)
        report = audit_source(model)
        self.assertEqual(report["ik"][0]["issues"], ["invalid_limits"])
        self.assertIsNone(report["ik"][0]["limits"])
        json.dumps(report, allow_nan=False)

    def test_normal_centerline_blends_and_mirrored_shoe_islands_are_not_errors(self):
        # Reflected PMX, shifted to x=10. This shoe crosses the midline as one island.
        bones = [bone("左足首D", 9), bone("右足首D", 11), bone("左肩"), bone("右肩"),
                 bone("左足D"), bone("右足D"), bone("Hair_L"), bone("Hair_R")]
        vertices = [vertex(10.2, (0, 1.)), vertex(9, (0, 1.)), vertex(9.5, (0, 1.)),
                    vertex(10, (2, .4), (3, .6)), vertex(10, (4, .5), (5, .5)),
                    vertex(10, (6, .5), (7, .5)), vertex(8, (0, .5), (1, .5))]
        report = audit_source(fixture(bones, vertices, [(0, 1, 2), (3, 4, 5)]))
        self.assertEqual(report["warnings"], [])
        self.assertEqual(report["side_weights"]["lower_leg_across_midline"], 1)
        self.assertEqual(report["side_weights"]["mixed_vertices"],
                         dict(arm=0, lower_leg=0, thigh=1, shoulder=1))

    def test_mixed_weights_residue_and_isolated_wrong_vertices_are_separate(self):
        bones = [bone("左ひざ", 1), bone("右ひざ", -1), bone("左足首D", 1), bone("右足D", -1)]
        vertices = [vertex(-1, (0, 1.)), *[vertex(-1, (1, 1.)) for _ in range(3)],
                    vertex(1, (2, .9), (1, .1)), vertex(1, (0, .9999), (1, .0001)),
                    vertex(1, (0, .85), (3, .15))]
        report = audit_source(fixture(bones, vertices, [(0, 1, 2), (0, 2, 3), (4, 5, 6)]))
        sides = report["side_weights"]
        self.assertEqual(sides["mixed_distal_vertices"], 3)
        self.assertEqual(sides["mixed_examples"], [4, 6])
        self.assertEqual(sides["isolated_examples"], [0])
        self.assertEqual(report["summary"]["side_weight_candidates"], 3)

    def test_mixed_and_isolated_hits_count_once_and_ignore_tiny_residue(self):
        bones = [bone("左ひざD", 1), bone("右ひざD", -1), bone("右足D", -1)]
        vertices = [vertex(-1, (0, .5), (2, .5)), *[vertex(-1, (1, 1.)) for _ in range(3)],
                    vertex(-1, (0, .0001), (2, .9999))]
        report = audit_source(fixture(bones, vertices,
                                      [(0, 1, 2), (0, 2, 3), (4, 1, 2), (4, 2, 3)]))
        sides = report["side_weights"]
        self.assertEqual(sides["mixed_examples"], [0])
        self.assertEqual(sides["isolated_opposite"], 0)
        self.assertEqual(report["summary"]["side_weight_candidates"], 1)


if __name__ == "__main__":
    unittest.main()
