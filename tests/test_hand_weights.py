"""合成五指模型上的掌指过渡测试。"""
import math
import unittest
from types import SimpleNamespace as Node

from mmd2max.hand_weights import _hand_material, _hand_ranges, relax_knuckle_weights


class HandWeights(unittest.TestCase):
    @staticmethod
    def sample(scale=1., material="手", sparse=False, duplicate_map=False, other=3,
               seam=False, quiet=False, protect=False, boundary=False, flat=False, edit=None):
        parts = ["Hand", "Finger0"] + [f"Finger{d}{s}" for d in range(1, 5) for s in ("", "1")]
        mapping = {i+100: "Bip001 L "+part for i, part in enumerate(parts)}
        remap = {old: old-100 for old in mapping}
        if sparse:
            del mapping[101]
        if duplicate_map:
            mapping[110] = mapping[100]
            remap[110] = 0
        heads = [(-4, 0, 0), (-3, 1, 0)]
        for d in range(4):
            heads.extend([(0, d*.7, 0), (0 if flat else 3., d*.7, 0)])
        # 短边上交错的原始权重会在单独屈指时拉开指缝。
        pos, weights, faces = [], [], []
        for y in range(3):
            for x in range(8):
                pos.append((.06*x/scale, (.5+.06*y)/scale, .45/scale))
                a = .5 if quiet else .2 if (x+y)%2 else .8
                weights.append([(2, a), (other, 1-a)])
                if x and y:
                    k = y*8+x
                    faces.extend([(k-9, k-8, k), (k, k-1, k-9)])
        if seam:
            pos.append(pos[10])
            weights.append(list(weights[10]))
            faces[2] = (1, 2, len(pos)-1)
        if protect:
            weights[0] = [(2, 1.)]
        materials = [Node(name=material, name_en="", index_count=3*len(faces))]
        if boundary:
            faces.append((1, 2, 3))
            materials.append(Node(name="手環", name_en="", index_count=3))
        vertices = [Node(deform_type="BDEF2") for i in pos]
        model = Node(materials=materials, vertices=vertices, morphs=[])
        if protect:
            vertices[1].deform_type = "SDEF"
            vertices[2].deform_type = "QDEF"
            model.morphs.append(Node(morph_type=1, items=[(3, (0, 1, 0))]))
        if edit:
            edit(model, pos, weights, faces)
            vertices.extend(Node(deform_type="BDEF2") for _ in range(len(pos)-len(vertices)))
            materials[0].index_count = 3*len(faces) - sum(m.index_count for m in materials[1:])
        output, notes = relax_knuckle_weights(
            model, faces, pos, weights, heads, mapping, remap, scale, list(range(len(pos))))
        return weights, output, notes

    def test_support_and_pose_anchors(self):
        for material in ("手", "Gloves"):
            for other in (0, 4):
                original, changed, notes = self.sample(material=material, other=other, protect=True)
                self.assertTrue(notes)
                self.assertNotEqual(original, changed)
                self.assertEqual(original[:4], changed[:4])
                for old, new in zip(original, changed):
                    self.assertEqual(dict(old).keys(), dict(new).keys())
                    self.assertAlmostEqual(sum(x for _, x in new), 1.)
                    self.assertTrue(all(abs(x - dict(old)[k]) <= .0800001 for k, x in new))

    def test_units_and_seams(self):
        a, first, _ = self.sample(other=4, seam=True)
        b, second, _ = self.sample(other=4, seam=True, scale=7.2237)
        self.assertNotEqual(a[10], first[10])
        self.assertEqual(first[10], first[-1])
        for row1, row2 in zip(first, second):
            for (k, x), (j, y) in zip(row1, row2):
                self.assertEqual(k, j)
                self.assertAlmostEqual(x, y)

    def test_shared_material_boundary(self):
        original, changed, notes = self.sample(other=4, boundary=True)
        self.assertTrue(notes)
        self.assertEqual(original[1:4], changed[1:4])

    def test_conflicting_or_hard_material_names(self):
        for a, b in (("手", "Armor"), ("金属手套", "Gloves"), ("手袋", "Glove_Steel"),
                     ("硬甲", "Hand"), ("手指", "Ring"), ("Hand", "Hand_Decal"),
                     ("Material_001", ""), ("右手", "Unclassified")):
            self.assertFalse(_hand_material(Node(name=a, name_en=b)), (a, b))
        for a, b in (("手", "Material_001"), ("左手套", "Left_Glove"), ("手指", "Fingers.002")):
            self.assertTrue(_hand_material(Node(name=a, name_en=b)), (a, b))

    def test_material_scan_visits_each_face_once(self):
        class Faces(list):
            calls = 0

            def __getitem__(self, index):
                result = super().__getitem__(index)
                self.calls += len(result) if isinstance(index, slice) else 1
                return result
        mesh = Faces((0, 1, i+2) for i in range(40))
        materials = [Node(name="手" if i%2 else "硬甲", name_en="", index_count=3)
                     for i in range(40)]
        points = [(i, 0, 0) for i in range(42)]
        ranges, shared = _hand_ranges(materials, mesh, points)
        self.assertEqual((len(ranges), mesh.calls), (20, 40))
        self.assertEqual(shared, set(points[:2]))

    def test_another_material_at_same_position_locks_both_uv_copies(self):
        def extra(model, pos, weights, faces):
            pos.extend((pos[10], (1., 1., 0.), (1., 1., .1)))
            weights.extend((weights[10], weights[1], weights[2]))
            faces.append((25, 26, 27))
            model.materials.append(Node(name="金属", name_en="Glove", index_count=3))
        old, new, notes = self.sample(other=4, seam=True, edit=extra)
        self.assertTrue(notes)
        for i in (10, 24, 25):
            self.assertEqual(old[i], new[i])

    def test_conflicted_uv_weights_or_overlapping_faces_keep_original_island(self):
        def conflict(model, pos, weights, faces):
            weights[-1] = [(2, .51), (4, .49)]

        def overlap(model, pos, weights, faces):
            faces.append(faces[0])

        for edit in (conflict, overlap):
            old, new, notes = self.sample(other=4, seam=True, edit=edit)
            self.assertEqual(old, new)
            self.assertFalse(notes)

    def test_point_contact_is_not_a_uv_seam(self):
        def patch(model, pos, weights, faces):
            x, y, z = pos[10]
            pos.extend(((x+shift, y, z), (x, y, z+.1), (x+.06, y, z+.1)))
            weights.extend((weights[10], weights[1], weights[2]))
            faces.append((24, 25, 26))
        for shift in (0., .0001):
            old, new, notes = self.sample(other=4, edit=patch)
            # 仅点接触时两个岛均跳过。分离后，三角贴片自身不够八条高风险边。
            self.assertEqual(bool(notes), shift != 0)
            self.assertEqual(old[24:], new[24:])
            self.assertEqual(old[:24] == new[:24], shift == 0)

    def test_thumb_locks_neighboring_ring(self):
        def thumb(model, pos, weights, faces):
            weights[0] = [(1, 1.)]
        old, new, notes = self.sample(other=4, edit=thumb)
        self.assertTrue(notes)
        for i in (0, 1, 8, 9):
            self.assertEqual(old[i], new[i])

    def test_short_edge_to_fixed_endpoint_stays_bounded(self):
        def fixed(model, pos, weights, faces):
            pos[1] = (.02, .5, .45)
            weights[0] = [(0, 1.)]
            weights[1] = [(2, .005), (0, .995)]
        old, new, notes = self.sample(other=0, edit=fixed)
        self.assertTrue(notes)
        self.assertEqual(old[0], new[0])
        self.assertLessEqual(dict(new[1])[2] * math.hypot(.01, .5, .45)/.02, .6500001)

    def test_skip_ambiguous_cases(self):
        for opts in (dict(other=1), dict(other=3), dict(other=6), dict(material="手环"),
                     dict(material="手背装饰"), dict(sparse=True), dict(duplicate_map=True),
                     dict(quiet=True), dict(flat=True)):
            with self.subTest(**opts):
                options = dict(other=4)
                options.update(opts)
                original, changed, notes = self.sample(**options)
                self.assertEqual(original, changed)
                self.assertFalse(notes)


if __name__ == "__main__":
    unittest.main()
