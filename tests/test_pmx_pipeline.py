"""Read PMX bytes and check the final OBJ and Skin/Morpher inputs without Max."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
import csv
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from mmd2max import export_obj
from mmd2max.pmx import PMXError, load_pmx

if __package__:
    from .pmx_fixture import ARM, TRIANGLE, Bone, Vertex, pmx_bytes
else:
    from pmx_fixture import ARM, TRIANGLE, Bone, Vertex, pmx_bytes


class PmxPipelineTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.source = Path(tmp.name) / "试验.pmx"
        self.out = Path(tmp.name) / "输出"

    def write(self, **options):
        self.source.write_bytes(pmx_bytes(**options))

    def export(self, **options):
        plan = export_obj.build_plan(self.source, scale=2.0, **options)
        # Run the genuine workers in process, avoiding Windows spawn per triangle.
        with patch.object(export_obj, "ProcessPoolExecutor", ThreadPoolExecutor), \
                redirect_stdout(io.StringIO()):
            export_obj.export(self.source, self.out, plan)
        return plan

    def lines(self, suffix):
        return (self.out / (self.source.stem + suffix)).read_text(encoding="utf-8").splitlines()

    def test_legacy_bdef_encoding_uv_count_and_index_width(self):
        verts = (*TRIANGLE[:2], TRIANGLE[2]._replace(
            weights=((1, .25), (1, .5), (2, .25), (-1, 0))))
        for encoding in ("utf-8", "utf-16-le"):
            for width in (1, 2, 4):
                with self.subTest(encoding=encoding, width=width):
                    self.write(encoding=encoding, index_size=width,
                               additional_uvs=4, vertices=verts)
                    plan = self.export()
                    self.assertEqual(plan.model.name, "衣装試験")
                    self.assertEqual(plan.bone_names, [b.name for b in ARM])
                    self.assertEqual([v.deform_type for v in plan.model.vertices],
                                     ["BDEF1", "BDEF2", "BDEF4"])
                    self.assertEqual(plan.deform[2], [(1, .75), (2, .25)])
                    self.assertEqual(self.lines("_sdef.tsv"), ["vertex_index"])
                    self.assertEqual(set(plan.joint_blend), {1})
                    self.assertEqual(self.lines("_joint_blend.tsv")[1],
                                     f"1\t{plan.joint_blend[1]:.6f}")

    def test_reexport_clears_optional_blend_and_preserves_native_dq(self):
        dropped = Vertex((7, 10, 0), weights=((0, .3), (1, .7)), kind="SDEF")
        sdef = Vertex((9, 11, 1), (.25, .625), ((0, .5), (1, .5)), "SDEF")
        qdef = Vertex((11, 10, 1), (1, .75),
                      ((0, .25), (1, .25), (1, .25), (0, .25)), "QDEF")
        self.write(
            version=2.1, encoding="utf-16-le", index_size=2, additional_uvs=1,
            vertices=(TRIANGLE[0], dropped, sdef, qdef, TRIANGLE[1]),
            faces=((0, 2, 3), (3, 2, 4)),
            morphs=(("骨", 2, [(0, (1, 2, 3, 0, 0, 0, 1))]),
                    ("UV", 3, [(2, (1, 0, 0, 0))]),
                    ("表情", 1, [(1, (7, 7, 7)), (4, (1, -2, 3))])))
        plan = self.export()
        self.assertEqual(plan.vert_remap, [0, -1, 1, 2, 3])
        self.assertEqual(plan.model.deform_types, {"SDEF", "QDEF"})
        self.assertEqual(self.lines("_sdef.tsv"), ["vertex_index", "1", "2"])
        self.assertEqual(set(plan.joint_blend), {3})
        self.assertEqual(plan.deform[1:], [[(0, .5), (1, .5)]] * 3)
        self.assertEqual(plan.morph_count, 1)
        morph = self.lines("_morphs.tsv")
        self.assertEqual([line.split("\t")[-1] for line in morph[2:5]], ["SKIP", "SKIP", "1"])
        self.assertEqual(morph[5:], ["V\t3\t2.000000\t6.000000\t-4.000000"])
        obj = self.lines(".obj")
        self.assertEqual([line for line in obj if line.startswith("vt ")],
                         ["vt 0.000000 0.750000", "vt 0.250000 0.375000",
                          "vt 1.000000 0.250000", "vt 0.500000 1.000000"])
        self.assertEqual(obj[-2:], ["f 3/3/3 2/2/2 1/1/1", "f 4/4/4 2/2/2 3/3/3"])
        baseline = {suffix: self.lines(suffix) for suffix in
                    (".obj", "_weights.tsv", "_morphs.tsv", "_sdef.tsv")}
        self.export(enhance_skin=False)
        self.assertEqual(self.lines("_joint_blend.tsv"), ["vertex_index\tdq_weight"])
        for suffix, expected in baseline.items():
            self.assertEqual(self.lines(suffix), expected)
        # Replacing the file with an older BDEF model must clear the native list too.
        self.write()
        self.export()
        self.assertEqual(self.lines("_sdef.tsv"), ["vertex_index"])
        self.assertEqual(len(self.lines("_morphs.tsv")), 2)

    def test_material_changes_blend_without_changing_elbow_influences(self):
        blend = {}
        for material in ("肌", "袖", "手环"):
            self.write(material=material)
            plan = self.export()
            blend[material] = plan.joint_blend.get(1, 0)
            self.assertEqual(plan.deform[1], [(0, .5), (1, .5)])
        self.assertEqual(blend["手环"], 0)
        self.assertTrue(0 < blend["袖"] < blend["肌"] < 1)

    def test_unsigned_vertex_ids_across_uv_seams(self):
        # A UV seam has equal positions but different UVs and bone influences.
        seam = TRIANGLE[0]._replace(uv=(1, .5), weights=((1, 1),))
        self.write(vertices=TRIANGLE + (TRIANGLE[2],) * 127 + (seam,),
                   faces=((0, 1, 2), (130, 2, 1)), morphs=(("縫目", 1, [(130, (1, 0, 0))]),))
        plan = self.export()
        self.assertEqual(plan.dropped_verts, 127)
        self.assertEqual(plan.positions[0], plan.positions[3])
        self.assertNotEqual(plan.uvs[0], plan.uvs[3])
        self.assertNotEqual(plan.deform[0], plan.deform[3])
        self.assertEqual(self.lines("_weights.tsv")[-1], "3\t1:1.000000")
        self.assertEqual(self.lines("_morphs.tsv")[-1], "V\t3\t2.000000\t0.000000\t0.000000")

    def test_scale_uses_exported_geometry_and_preserves_faceless_fallback(self):
        self.write(vertices=(*TRIANGLE, Vertex((1, 1010, 0))))
        model = load_pmx(self.source)
        self.assertEqual(export_obj.auto_scale(self.source), 160)
        self.assertEqual(export_obj.auto_scale(self.source, 128, model=model), 128)
        for vertices, expected in ((TRIANGLE, 160), (TRIANGLE[:1], 8), ((), 8)):
            with self.subTest(vertex_count=len(vertices)):
                self.write(vertices=vertices, faces=())
                self.assertEqual(export_obj.auto_scale(self.source), expected)

    def test_dropped_morph_offsets_do_not_consume_max_channels(self):
        morphs = [("unused", 1, [(3, (1, 0, 0))]), ("empty", 1, [])]
        morphs += [(f"motion{i}", 1, [(1, (i + 1, 0, 0))]) for i in range(101)]
        self.write(vertices=(*TRIANGLE, Vertex((1, 9, 0))), morphs=morphs)
        plan = self.export()
        lines = self.lines("_morphs.tsv")
        headers = [row.split("\t") for row in lines if row.startswith("MORPH\t")]
        self.assertEqual(plan.morph_count, 100)
        self.assertEqual([int(h[1]) for h in headers], list(range(103)))
        self.assertEqual([h[-1] for h in headers],
                         ["SKIP", "SKIP"] + ["1"] * 100 + ["CHANNEL_FULL"])
        self.assertEqual([row for row in lines if row.startswith("V\t")][-1],
                         "V\t1\t200.000000\t0.000000\t0.000000")

    def test_twist_target_and_influence_use_export_indices_after_filtering(self):
        self.write(
            bones=(Bone("全ての親", -1, (-1, 10, 0)), Bone("左腕", 0, (0, 10, 0)),
                   Bone("左腕捩", 1, (6, 10, 0)), Bone("左腕捩1", 1, (3, 10, 0), (2, .25)),
                   Bone("左ひじ", 2, (10, 10, 0)), Bone("左手首", 4, (20, 10, 0))),
            vertices=(Vertex((3, 10, 1), weights=((1, .25), (3, .75))),
                      Vertex((10, 10, 1), weights=((2, .5), (4, .5))),
                      Vertex((12, 11, 1), weights=((4, 1),))))
        plan = self.export(keep_guides=False)
        self.assertEqual(plan.kept, [1, 2, 3, 4, 5])
        bones = list(csv.DictReader(self.lines("_bones.tsv"), delimiter="\t"))
        self.assertEqual(bones[2]["bone_name"], "左腕捩1")
        self.assertEqual(float(bones[2]["twist_fraction"]), .25)
        self.assertEqual(bones[2]["twist_target"], "3")
        self.assertEqual(bones[3]["parent"], "0")
        self.assertEqual(bones[4]["skin_flag"], "0")
        self.assertEqual(self.lines("_weights.tsv")[1], "0\t0:0.250000\t2:0.750000")
        self.assertEqual(set(plan.joint_blend), {1})

    def test_invalid_geometry_or_hierarchy_fails_before_writing(self):
        for options in ({"faces": ((0, 1, 3),)},
                        {"vertices": (TRIANGLE[0]._replace(uv=(0, float("nan"))), *TRIANGLE[1:])},
                        {"bones": (ARM[0]._replace(parent=1), *ARM[1:])}):
            with self.subTest(field=next(iter(options))):
                self.write(**options)
                with self.assertRaises(PMXError):
                    self.export()
                self.assertFalse(self.out.exists())


if __name__ == "__main__":
    unittest.main()
