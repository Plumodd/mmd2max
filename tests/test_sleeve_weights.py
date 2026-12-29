"""Closed sleeve sections with arm twists and an independent cloth island."""
import math
from types import SimpleNamespace as NS
import unittest

from mmd2max.sleeve_weights import relax_sleeve_weights


def fixture(name="外套", width=1.0):
    # SDEF 两侧各两圈，夹在两段使用捩骨的 BDEF 袖筒之间。
    coordinates = [-7.3, -4., -1.5*width, -.5*width, .5*width, 1.5*width, 3., 5., 7.3]
    vertices, faces, positions, deform = [], [], [], []
    for row, s in enumerate(coordinates):
        for j in range(8):
            phi = math.pi*j/4
            positions.append((s, 4*math.cos(phi), 4*math.sin(phi)))
            vertices.append(NS(deform_type="SDEF" if 2 <= row <= 5 else "BDEF2"))
            if row < 2:
                deform.append([(3, .7), (4, .3)])
            elif row > 5:
                deform.append([(1, .8), (5, .2)])
            else:
                t = (.0625, .3125, .6875, .9375)[row-2]
                deform.append([(4, 1-t), (1, t)])
            if row:
                i = 8*row + j
                k = 8*row + (j+1) % 8
                faces.extend([(i-8, i, k), (i-8, k, k-8)])
    # 离散小片在袖管内，使用同一材质、同一近端骨，不与袖子共用边或顶点。
    positions.extend([(-1., .5, 4.), (-1.5, .5, 4.), (-1., .6, 4.)])
    vertices.extend(NS(deform_type="BDEF1") for _ in range(3))
    deform.extend([[(3, 1.)] for _ in range(3)])
    faces.append((72, 73, 74))
    model = NS(materials=[NS(name=name, name_en="", index_count=len(faces)*3)],
               morphs=[], vertices=vertices,
               bones=[NS(position=(x, 0., 0.)) for x in (-17., 0., 17.)])
    mapping = {i: "Bip001 L " + p for i, p in enumerate(("UpperArm", "Forearm", "Hand"))}
    twists = {3: NS(start=0, end=1), 4: NS(start=0, end=1), 5: NS(start=1, end=2)}
    return [model, faces, positions, deform, mapping, {i: i for i in range(6)},
            twists, list(range(len(positions)))]


def elbow_error(deform, positions, blend=None):
    # 前臂绕肘作 60° 旋转，仅四圈原 SDEF 使用完全 DQ，模拟 Max 的对应段。
    t = math.pi/3
    def bent(i):
        x, y, z = positions[i]
        f = sum(w for b, w in deform[i] if b in (1, 2, 5, 6, 7, 8))
        dq = 1. if 16 <= i < 48 else (blend or {}).get(i, 0.)
        phi = 2*math.atan2(f*math.sin(t/2), 1-f+f*math.cos(t/2))
        c = (1.-dq)*(1-f+f*math.cos(t)) + dq*math.cos(phi)
        s = (1.-dq)*f*math.sin(t) + dq*math.sin(phi)
        return (x*c - y*s, y*c + x*s, z)
    return max(abs(math.dist(bent(i), bent(i+8))/math.dist(positions[i], positions[i+8])-1)
               for i in range(64))


def long_sleeve():
    args = fixture()
    model, faces, positions, weights, _, remap, twists, vertices = args
    faces.pop()
    for col in (positions, weights, vertices, model.vertices):
        del col[72:]
    for bone, fraction in enumerate((.25, .50, .75, 1.), 5):
        twists[bone] = NS(start=1, end=2, fraction=fraction)
        remap[bone] = bone
    # 贴腕的两圈保留手骨，较宽的前臂段包含陡峭的捩转渐变。
    weights[56:64] = [[(1, .3), (5, .7)] for _ in range(8)]
    weights[64:72] = [[(5, .6), (6, .4)] for _ in range(8)]
    for x, radius, row in [(9., 5., [(6, 1.)]),
                           (10.2, 5., [(6, .4), (7, .6)]),
                           (11.4, 5., [(6, .2), (7, .8)]),
                           (12.8, 4., [(7, .8), (8, .2)]),
                           (14.3, 2., [(8, .8), (2, .2)]),
                           (17., 2., [(8, .5), (2, .5)])]:
        start = len(positions)
        for j in range(8):
            phi = math.pi*j/4
            positions.append((x, radius*math.cos(phi), radius*math.sin(phi)))
            model.vertices.append(NS(deform_type="BDEF2"))
            weights.append(row.copy())
            i, k = start+j, start+(j+1) % 8
            vertices.append(i)
            faces.extend([(i-8, i, k), (i-8, k, k-8)])
    model.materials[0].index_count = 3*len(faces)
    return args


def roll_error(args, deform):
    fractions = {2: 1., **{i: args[6][i].fraction for i in range(5, 9)}}
    worst = 0.
    for angle in (math.pi/3, -math.pi/3):
        moved = []
        for (x, y, z), row in zip(args[2], deform):
            t = angle*sum(fractions.get(b, 0.)*w for b, w in row)
            c, s = math.cos(t), math.sin(t)
            moved.append((x, c*y-s*z, s*y+c*z))
        for a, b, c in args[1]:
            for i, j in ((a, b), (b, c), (c, a)):
                old = math.dist(args[2][i], args[2][j])
                worst = max(worst, abs(math.dist(moved[i], moved[j])/old-1))
    return worst


class SleeveTests(unittest.TestCase):
    def test_long_sleeve_blend_tapers_between_sdef_and_linear_rings(self):
        args = long_sleeve()
        extra = {}
        result, _ = relax_sleeve_weights(*args, joint_blend=extra)
        self.assertEqual(result, relax_sleeve_weights(*args)[0])
        self.assertTrue(extra)
        self.assertLess(elbow_error(result, args[2], extra), elbow_error(result, args[2]))
        for i, value in extra.items():
            self.assertNotEqual(args[0].vertices[i].deform_type, "SDEF")
            self.assertLess(i, 104)
            proximal = sum(w for b, w in result[i] if b in (0, 3, 4))
            self.assertAlmostEqual(value, 4*proximal*(1-proximal), places=6)
        self.assertGreater(extra[48], extra[56])
        self.assertGreater(extra[56], extra.get(64, 0.))

    def test_long_sleeve_spreads_roll_without_moving_cuff_or_bend_weights(self):
        args = long_sleeve()
        plain = long_sleeve()
        plain[6][6].fraction = .25  # 不明确的捩骨仍可用于屈肘
        baseline, _ = relax_sleeve_weights(*plain)
        result, notes = relax_sleeve_weights(*args)
        self.assertEqual(len(notes), 2)
        self.assertLess(roll_error(args, result), .8*roll_error(args, baseline))
        self.assertEqual(result[-16:], args[3][-16:])
        self.assertEqual(args[3], long_sleeve()[3])
        for a, b in zip(baseline, result):
            self.assertEqual([(k, w) for k, w in a if k in (0, 3, 4)],
                             [(k, w) for k, w in b if k in (0, 3, 4)])
            self.assertAlmostEqual(sum(w for _, w in b), 1.)
            self.assertLessEqual(len(b), 4)
            self.assertTrue(all(w > 0 for _, w in b))

    def test_roll_skips_low_confidence_or_protected_sleeves(self):
        for case in ("partial", "no_cuff", "morph", "joint", "shared", "contact",
                     "conflicting_uv", "incomplete_weights", "already_smooth"):
            args = long_sleeve()
            model, faces, pos, weights, _, _, twists, remap = args
            if case == "partial":
                twists[8].fraction = .9
            elif case == "no_cuff":
                for i in range(104, 120):
                    weights[i] = [(8, 1.)]
            elif case == "morph":
                model.morphs = [NS(morph_type=1, items=[(90, (.2, 0., 0.))])]
            elif case == "joint":
                model.vertices[84].deform_type = "QDEF"
            elif case == "shared":
                faces.append((88, 89, 90))
                model.materials.append(NS(name="手套", name_en="", index_count=3))
            elif case == "contact":
                faces.append((84, 120, 121))
                pos.extend([(10.4, -4.9, 0.), (10.2, -5.1, 0.)])
                model.vertices.extend(NS(deform_type="BDEF2") for _ in range(2))
                remap.extend([120, 121])
                weights.extend([weights[84].copy(), weights[84].copy()])
                model.materials[0].index_count += 3
            elif case == "conflicting_uv":
                pos[82] = pos[90]
            elif case == "incomplete_weights":
                weights[93] = [(10, .7), (8, .3)]
            elif case == "already_smooth":
                # 袖子从肘部开始逐渐变窄，前臂已有平顺的捩骨过渡。
                knots = (1, 5, 6, 7, 8)
                for i in range(48, 104):
                    x, y, z = pos[i]
                    pos[i] = (x, .5*y, .5*z)
                    t = (x-1.5)/(14.3-1.5)*4
                    k = int(t)
                    weights[i] = [(knots[k], 1+k-t), (knots[k+1], t-k)]
            extra = {}
            result, notes = relax_sleeve_weights(*args, joint_blend=extra)
            self.assertFalse(extra, case)
            self.assertEqual(len(notes), 1, case)
            self.assertEqual(result[64:], weights[64:], case)

    def test_roll_keeps_matching_uv_copies_in_sync(self):
        args = long_sleeve()
        model, faces, pos, weights, _, _, _, remap = args
        original = faces[156]
        copies = []
        for i in original:
            copies.append(len(pos))
            remap.append(len(pos))
            model.vertices.append(model.vertices[i])
            pos.append(pos[i])
            weights.append(weights[i].copy())
        faces[156] = tuple(copies)
        result, notes = relax_sleeve_weights(*args)
        self.assertEqual(len(notes), 2)
        for i, j in zip(original, copies):
            self.assertNotEqual(weights[i], result[i])
            self.assertEqual(result[i], result[j])

    def test_bend_stretch_reduced_while_twist_ratio_and_separate_parts_survive(self):
        args = fixture()
        original = args[3]
        result, notes = relax_sleeve_weights(*args)
        self.assertEqual(len(notes), 1)
        self.assertEqual(result[:8], original[:8])
        self.assertEqual(result[64:], original[64:])
        self.assertEqual(original, fixture()[3])
        for i, weights in enumerate(result):
            self.assertAlmostEqual(sum(w for _, w in weights), 1.)
            self.assertTrue(all(w > 0 for _, w in weights))
            self.assertLessEqual(len(weights), 3)
            parts = dict(weights)
            if 8 <= i < 16:
                self.assertAlmostEqual(parts[3]/parts[4], 7/3)
                self.assertIn(1, parts)
            if 48 <= i < 64:
                self.assertAlmostEqual(parts[1]/parts[5], 4.)
                self.assertIn(4, parts)
        sequence = [sum(w for b, w in result[i] if b in (1, 5)) for i in range(0, 72, 8)]
        self.assertEqual(sorted(sequence), sequence)
        self.assertLess(elbow_error(result, args[2]), .6*elbow_error(original, args[2]))
        args[3] = result
        self.assertEqual(relax_sleeve_weights(*args), (result, []))

    def test_unknown_skin_hardware_and_broad_existing_transitions_preserved(self):
        for name in ("手", "皮肤", "袖扣", "手链", "披肩", "shoulder armor", "mmdmat0"):
            args = fixture(name)
            self.assertEqual(relax_sleeve_weights(*args), (args[3], []))
        args = fixture(width=2.)
        self.assertIs(relax_sleeve_weights(*args)[0], args[3])

    def test_unreliable_candidates_preserved(self):
        for case in ("bent", "missing", "ambiguous", "cloth_morph", "qdef", "shared",
                     "asymmetric", "no_sdef", "too_many_bones"):
            args = fixture()
            m = args[0]
            if case == "bent":
                m.bones[2].position = (3., 15., 0.)
            elif case == "missing":
                del args[4][2]
            elif case == "ambiguous":
                args[4][8] = args[4][0]
            elif case == "cloth_morph":
                m.morphs = [NS(morph_type=1, items=[(26, (1., 0., 0.))])]
            elif case == "qdef":
                m.vertices[13].deform_type = "QDEF"
            elif case == "shared":
                args[1].append((16, 17, 18))
                m.materials.append(NS(name="肌", name_en="", index_count=3))
            elif case == "asymmetric":
                args[2] = [(x, y+2., z) for x, y, z in args[2]]
            elif case == "no_sdef":
                for v in m.vertices:
                    v.deform_type = "BDEF2"
            elif case == "too_many_bones":
                args[3][10] = [(0, .1), (3, .2), (4, .3), (6, .4)]
                args[5][6] = 6
                args[6][6] = NS(start=0, end=1)
            self.assertIs(relax_sleeve_weights(*args)[0], args[3], case)

    def test_skips_flat_strips_conflicting_seams_and_conflicting_materials(self):
        args = fixture()
        args[2] = [(x, 4. if y > 0 else -4., z*.01) for x, y, z in args[2]]
        self.assertIs(relax_sleeve_weights(*args)[0], args[3])
        args = fixture()
        args[2][16] = args[2][24]
        self.assertIs(relax_sleeve_weights(*args)[0], args[3])
        for label in ("armor", "skin", "cape", "metal", "bracelet", "Sleeve_Guard"):
            args = fixture()
            args[0].materials[0].name_en = label
            self.assertIs(relax_sleeve_weights(*args)[0], args[3], label)
        args = fixture()
        args[0].materials[0].name_en = "Material_001"
        self.assertIsNot(relax_sleeve_weights(*args)[0], args[3])

    def test_point_contact_cannot_spread_to_a_tab_even_when_its_weights_match(self):
        for same_index in (False, True):
            args = fixture()
            args[2][72] = args[2][16]
            args[3][72] = args[3][16].copy()
            if same_index:
                args[1][-1] = (16, 73, 74)
            result, notes = relax_sleeve_weights(*args)
            self.assertIs(result, args[3])
            self.assertEqual(notes, [])
            if not same_index:
                args[2][72] = tuple(x+.0001 for x in args[2][72])
                result, _ = relax_sleeve_weights(*args)
                self.assertIsNot(result, args[3])
                self.assertEqual(result[72:], args[3][72:])

    def test_split_uv_triangle_joins_on_real_geometric_edges(self):
        args = fixture()
        original = args[1][32]
        split = tuple(range(len(args[2]), len(args[2])+3))
        for i, j in zip(original, split):
            args[0].vertices.append(args[0].vertices[i])
            args[2].append(args[2][i])
            args[3].append(args[3][i].copy())
            args[7].append(j)
        args[1][32] = split
        result, _ = relax_sleeve_weights(*args)
        for i, j in zip(original, split):
            self.assertNotEqual(result[i], args[3][i])
            self.assertEqual(result[i], result[j])


if __name__ == "__main__":
    unittest.main()
