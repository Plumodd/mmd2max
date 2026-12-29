"""Exercise the pre-Skin targets, including both walls of the popliteal fold."""
import math
from pathlib import Path
import tempfile
import unittest

from mmd2max.knee_contact import HEADER, KNOTS, _calf_contour, _goal, _round_belly, _transform, knee_pose_lines
from mmd2max.knee_profile import knee_profile_updates
from tools.obj_run import _prepare_knee_poses
from test_knee_profile import _tube, _SIZE


def _binding(scale=1., helper=True):
    plan = _tube(("体2", "袜+"), helper=helper, scale=scale)
    edits, plan.joint_blend, regions = knee_profile_updates(plan)
    for i, row in edits.items():
        plan.deform[i] = row
    return plan, regions


def _targets(plan, regions):
    offsets = {}
    for line in knee_pose_lines(plan, regions):
        side, a, b, c, left, peak, right, i, *v = line.split("\t")
        key = int(peak), int(i)
        if key in offsets:
            raise AssertionError(f"duplicate channel vertex {key}")
        offsets[key] = tuple(float(t) for t in v)
    return offsets


class ContactTests(unittest.TestCase):
    def test_unchanged_front_and_matching_layers(self):
        plan, regions = _binding()
        offsets = _targets(plan, regions)
        self.assertEqual({a for a, i in offsets}, set(KNOTS[1:]))
        for (a, i), v in offsets.items():
            self.assertEqual(v, offsets[a, (i + _SIZE) % (2 * _SIZE)])
            self.assertGreater(plan.positions[i][2], -.21)
            self.assertTrue(all(math.isfinite(x) for x in v))
            self.assertNotEqual(v, (0., 0., 0.))

    def test_scale_invariance(self):
        small = _targets(*_binding(.5, False))
        big = _targets(*_binding(4., False))
        self.assertEqual(small.keys(), big.keys())
        for key, v in small.items():
            for a, b in zip(v, big[key]):
                self.assertAlmostEqual(8. * a, b, delta=5.e-7)

    def test_no_unsafe_helper_inversion(self):
        plan, regions = _binding()
        plan.heads[3] = (0., 0., 9.)
        self.assertEqual(knee_pose_lines(plan, regions), [])
        self.assertEqual(knee_pose_lines(plan, []), [])

    def test_joint_axis_inversion(self):
        for angle in KNOTS:
            h = math.radians(angle / 2.)
            for dq in (0., .48, 1.):
                for calf, helper, rot in ((0., 0., -h), (0., 1., 0.), (1., 0., h)):
                    self.assertAlmostEqual(_transform(angle, calf, helper, dq),
                                           complex(math.cos(rot), math.sin(rot)))
                self.assertGreater(abs(_transform(angle, .5, 0., dq)), .2)

    def test_rest_and_bends(self):
        # Measure wall separation orthogonal to the tilted contact plane.
        def wall(angle, z):
            p = .1, 1., z
            base = _transform(angle, float(z < 0), 0., .5) * complex(1., z)
            x, v = _goal(angle, p, base, -.27, 10.)
            if angle <= KNOTS[0]:
                self.assertEqual((x, v), (.1, base))
            return v.imag - .042 * (v.real - .7)

        for a in (0., 8., 12.):
            wall(a, -1.)
        for a in (65., 90., 115., 130.):
            gaps = [wall(a, z) - wall(a, -z) for z in (.7, 1.3, 2.2)]
            self.assertGreater(min(gaps), 0.)
            self.assertEqual(gaps, sorted(gaps))
        self.assertLess(wall(115., 1.3) - wall(115., -1.3), .01)
        self.assertGreater(wall(65., 1.3) - wall(65., -1.3), .5)

    def test_calf_recovers_in_its_moving_frame(self):
        # Posterior radial support should rise gently from the hollow to the belly.
        for angle in (47., 60., 72.):
            h = math.radians(.5 * angle)
            direction = complex(math.cos(h), math.sin(h))
            profile = []
            for z, radius in ((-.73, 1.01), (-1.33, 1.19), (-2.01, 1.32), (-2.69, 1.36)):
                point = (.1, radius, z)
                _, goal = _goal(angle, point, direction * complex(radius, z), -.29, 9.)
                profile.append((goal / direction).real)
            self.assertEqual(profile, sorted(profile))
            self.assertGreater(profile[2], 1.32)
            self.assertLess(profile[2], 1.50)
            self.assertLess(profile[3] - profile[2], .15)
            self.assertGreater(profile[1], 1.06)

    def test_calf_does_not_override_rest_or_deep_contact(self):
        for angle in (0., KNOTS[0], 114., 131., 154.):
            h = math.radians(.5 * angle)
            goal = complex(1.4, -.8)
            out = _calf_contour(angle, (.1, 1.2, -1.8), goal, -.3,
                                .99, math.cos(h), math.sin(h), 9.)
            self.assertEqual(out, goal)

    def test_peak_rounding_is_radial_and_respects_the_thigh(self):
        for angle in (60., 114., 123., 131.):
            t = math.radians(angle * .5)
            c, s = math.cos(t), math.sin(t)
            direction = complex(c, s)
            # A deliberately peaked profile, sampled in the moving calf frame.
            posed = []
            for z, ridge, rest in ((-2.05, 1.2, 1.31), (-2.76, 1.60, 1.39),
                                   (-3.41, 1.47, 1.36), (-4.05, 1.25, 1.27)):
                before = direction * complex(ridge, z)
                after = _round_belly(angle, (.14, rest, z), before, .99, c, s, 9.)
                self.assertAlmostEqual((after / direction).imag, z)
                if angle < 82.:
                    self.assertEqual(before, after)
                if angle >= 114. and z < -2.5:
                    self.assertLess(after.imag, .042 * (after.real - .7) + .05)
                posed.append((after / direction).real)
            if angle in (114., 123.):
                self.assertLess(2 * posed[1] - posed[0] - posed[2], .35)
                self.assertGreater(posed[-1], 1.25)

    def test_old_export_never_reuses_other_models_targets(self):
        with tempfile.TemporaryDirectory() as path:
            base = Path(path)
            target = base / "knee_poses.tsv"
            target.write_text("stale\n", encoding="utf-8")
            _prepare_knee_poses(base, "test", {})
            self.assertEqual(target.read_text(encoding="utf-8"), HEADER + "\n")
            meta = {"knee_pose_rows": "1"}
            with self.assertRaises(SystemExit):
                _prepare_knee_poses(base, "test", meta)
            source = base / "test_knee_poses.tsv"
            source.write_text(HEADER + "\n", encoding="utf-8")
            with self.assertRaises(SystemExit):
                _prepare_knee_poses(base, "test", meta)
