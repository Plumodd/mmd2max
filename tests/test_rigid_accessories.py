"""用无外部资产的封闭小饰件验证分岛、材质边界、主动形变和刚性。"""
import math
import unittest
from types import SimpleNamespace as NS

from mmd2max.rigid_accessories import is_rigid_material, rigidify_accessories


def material(name, triangles):
    return NS(name=name, name_en="", index_count=triangles*3)


def pair(size=1.0):
    # 两个四面体共用材质，左侧一面沿 UV 断开，末尾的衣片提供模型高度。
    vertices = [(0., 0., 0.), (size, 0., 0.), (0., size, 0.), (0., 0., size)]
    positions = vertices + [vertices[0]] + [(x+5., y, z) for x, y, z in vertices]
    positions.extend([(1., 0., 1.), (1., 160., 0.), (2., 20., 1.)])
    faces = [(0, 2, 1), (4, 1, 3), (0, 3, 2), (1, 2, 3),
             (5, 7, 6), (5, 6, 8), (5, 8, 7), (6, 7, 8), (9, 10, 11)]
    materials = [material("手环", 8), material("外套", 1)]
    weights = [[(b, w), (b+1, 1.-w)] for b in (0, 2) for w in
               ((.95, .9, .8, .65, .95) if b == 0 else (.75, .8, .7, 1.))]
    weights.extend([[(0, .8), (1, .2)], [(0, .9), (1, .1)], [(1, 1.)]])
    return materials, faces, positions, weights


class RigidAccessoryTests(unittest.TestCase):
    def test_name_scope(self):
        for label in ["手環", "右手镯", "ブレスレット", "Left Bracelet.001", "ring_R", "金属链"]:
            self.assertTrue(is_rigid_material(label))
        self.assertTrue(is_rigid_material("部件29", "belt buckle"))
        for label in ("string", "spring", "ring skirt", "外套", "手环布带", "皮膚", "配件"):
            self.assertFalse(is_rigid_material(label))

    def test_translated_labels_must_agree_or_be_neutral(self):
        for first, other in (("手环布带", "Bracelet"), ("外套", "Button"),
                             ("腕輪", "Skin"), ("手環", "Arm_Guard")):
            self.assertFalse(is_rigid_material(first, other))
            self.assertFalse(is_rigid_material(other, first))
            mats, faces, verts, weights = pair()
            mats[0].name, mats[0].name_en = first, other
            self.assertIs(rigidify_accessories(mats, faces, verts, weights, 1.)[0], weights)
        self.assertTrue(is_rigid_material("手环", "Material_001"))
        self.assertTrue(is_rigid_material("材質_32", "Bracelet.L"))
        self.assertTrue(is_rigid_material("腕輪", "bracelet"))

    def test_two_closed_pieces_touching_only_at_one_site_are_not_welded(self):
        for same_index in (False, True):
            mats, faces, verts, weights = pair()
            verts[5:9] = [verts[0], (-1., 0., 0.), (0., -1., 0.), (0., 0., -1.)]
            weights[5:9] = [weights[0].copy() for _ in range(4)]
            if same_index:
                faces = [tuple(0 if i == 5 else i for i in tri) for tri in faces]
            result, notes = rigidify_accessories(mats, faces, verts, weights, 1.)
            self.assertIs(result, weights)
            self.assertEqual(notes, [])
            if not same_index:
                verts[5] = (0., 0., -.01)
                result, _ = rigidify_accessories(mats, faces, verts, weights, 1.)
                self.assertEqual(result[:5], [[(0, 1.)]]*5)
                self.assertEqual(result[5:], weights[5:])

    def test_separate_islands_single_bone_idempotent_and_source_unchanged(self):
        mats, faces, verts, weights = pair()
        result, notes = rigidify_accessories(mats, faces, verts, weights, 1.)
        self.assertEqual(result, [[(0, 1.)]]*5 + [[(2, 1.)]]*4 + weights[9:])
        self.assertIn("2 件", notes[0])
        self.assertEqual(weights, pair()[-1])
        again, notes = rigidify_accessories(mats, faces, verts, result, 1.)
        self.assertIs(again, result)
        self.assertEqual(notes, [])

        # 屈腕 45°。两侧主骨转动时硬饰件应当保长，原混权的边会缩短。
        def posed(i, table):
            x, y, z = verts[i]
            t = math.pi/4
            factor = dict(table[i]).get(0, 0.)
            return (x + factor*((math.cos(t)-1)*x - math.sin(t)*y),
                    y + factor*(math.sin(t)*x + (math.cos(t)-1)*y), z)

        def error(table):
            return abs(math.dist(posed(1, table), posed(3, table)) - math.dist(verts[1], verts[3]))
        self.assertGreater(error(weights), .01)
        self.assertAlmostEqual(error(result), 0.)

    def test_soft_large_open_nonmanifold_and_uncertain_islands_untouched(self):
        for name in ("手", "肌", "披风", "外套绳", "裙摆", "髮", "手环布带"):
            mats, faces, verts, weights = pair()
            mats[0].name = name
            self.assertIs(rigidify_accessories(mats, faces, verts, weights, 1.)[0], weights)
        mats, faces, verts, weights = pair(size=4.)
        self.assertIs(rigidify_accessories(mats, faces, verts, weights, 1.)[0], weights)
        for variant in ("open", "duplicate", "equal", "ambiguous", "uv_conflict", "weak_point"):
            mats, faces, verts, weights = pair()
            if variant == "open":
                del faces[0]
                mats[0].index_count -= 3
            elif variant == "duplicate":
                faces.insert(0, faces[0])
                mats[0].index_count += 3
            elif variant == "equal":
                weights[:5] = [[(0, .8), (1, .2)]]*5
            elif variant == "ambiguous":
                weights[:5] = [[(0, q), (1, 1-q)] for q in (.6, .5, .65, .4, .6)]
            elif variant == "uv_conflict":
                weights[4] = [(0, .82), (1, .18)]
            else:
                weights[3] = [(1, 1.)]
            result, _ = rigidify_accessories(mats, faces, verts, weights, 1.)
            self.assertEqual(result[:5], weights[:5], variant)
            self.assertEqual(result[5:9], [[(2, 1.)]]*4, variant)

    def test_shared_cloth_position_protects_whole_piece(self):
        for share_index in (True, False):
            mats, faces, verts, weights = pair()
            if share_index:
                faces[8] = (0, 10, 11)
            else:
                verts[9] = verts[0]
            result, _ = rigidify_accessories(mats, faces, verts, weights, 1.)
            self.assertEqual(result[:5], weights[:5])
            self.assertEqual(result[5:9], [[(2, 1.)]]*4)
            self.assertEqual(result[9:], weights[9:])

    def test_protects_morph_sdef_qdef_through_vertex_compaction(self):
        mats, faces, verts, weights = pair()
        for case in ("SDEF", "QDEF", "morph"):
            model = NS(vertices=[NS(deform_type="BDEF2") for _ in range(13)], morphs=[])
            if case == "morph":
                model.morphs = [NS(morph_type=1, items=[(5, (1., 0., 0.))])]
            else:
                model.vertices[5].deform_type = case
            result, _ = rigidify_accessories(mats, faces, verts, weights, 1.,
                                               model=model, vert_remap=[-1] + list(range(12)))
            self.assertEqual(result[:5], weights[:5])
            self.assertEqual(result[5:9], [[(2, 1.)]]*4)


if __name__ == "__main__":
    unittest.main()
