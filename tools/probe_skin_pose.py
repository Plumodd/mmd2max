"""读取独立 Max 进程生成的姿态样本。仅需 Python 标准库。

    py -3 tools/probe_skin_pose.py OUTPUT [--compare BASELINE_OUTPUT]

工具会输出姿态汇总 pose_metrics.tsv、分材质读数 pose_materials.tsv 和
前臂分段转角 pose_roll.tsv。传入 --compare 时以旧版中立姿势选中相同的顶点和面。
返回 0 表示动作、测量范围和复位通过检查。变形质量需另看各项指标：

* abs_edge_p95_pct 为边长相对变化绝对值的第 95 百分位，单位为百分数。
* area_ratio 衡量局部三角面总面积与中立位的比值，不能直接推断封闭体积。
* pose_worst_edges.tsv 记录各材质变形最明显的边，顶点序号与 weights.tsv 一致。
* pose_knee_sections.tsv 附膝截面的面积保留率，分别重切弯曲后的网格并追踪同一圈表面点。
* pose_roll.tsv 的百分比沿肘到腕划分，最后一段用手掌核实旋转是否生效。
* 使用 Max 场景单位（默认厘米）、角度制和 Max 面材质 ID（通常从 1 开始）。
"""
from __future__ import annotations

import argparse
import csv
import heapq
import math
import struct
import sys
from collections import defaultdict
from pathlib import Path


POSES = {"elbow": (30, 60), "knee": (30, 60), "hand_roll": (35, 65), "wrist": (20, 40)}
JOINTS = ("proximal", "hinge", "distal", "x", "y", "z", "px", "py", "pz")
POINT = struct.Struct("<3f")
TRIANGLE = struct.Struct("<4i")


def sub(a, b):
    return a[0]-b[0], a[1]-b[1], a[2]-b[2]


def dot(a, b):
    return a[0]*b[0] + a[1]*b[1] + a[2]*b[2]


def cross(a, b):
    x, y, z = a
    u, v, w = b
    return y*w-z*v, z*u-x*w, x*v-y*u


def unit(v):
    size = math.sqrt(dot(v, v))
    if size < 1e-9:
        raise ValueError("degenerate joint direction")
    return tuple(t / size for t in v)


def angle(a, b):
    return math.degrees(math.acos(max(-1.0, min(1.0, dot(unit(a), unit(b))))))


def sampled_turn(a, b, axis):
    """Signed rotation projected about the intended axis and drift out of plane."""
    p, q = unit(cross(axis, a)), unit(cross(axis, b))
    turn = math.degrees(math.atan2(dot(cross(p, q), axis), dot(p, q)))
    tilt = abs(angle(a, axis) - angle(b, axis))
    return turn, tilt


def parent_space(v, frame):
    return tuple(dot(v, frame[k]) for k in ("px", "py", "pz"))


def relative_turn(rest, posed, a, b, axis):
    if "px" not in rest:
        return sampled_turn(a, b, axis)
    return sampled_turn(parent_space(a, rest), parent_space(b, posed), unit(parent_space(axis, rest)))


def mesh(path, rest=False):
    raw = path.read_bytes()
    nv, nf = struct.unpack_from("<2i", raw)
    end = 8 + nv * POINT.size
    if min(nv, nf) <= 0 or len(raw) != end + (nf * TRIANGLE.size if rest else 0):
        raise ValueError(f"invalid mesh size in {path.name}")
    vertices = list(POINT.iter_unpack(raw[8:end]))
    if not all(math.isfinite(t) for v in vertices for t in v):
        raise ValueError(f"non-finite geometry in {path.name}")
    faces = list(TRIANGLE.iter_unpack(raw[end:]))
    if any(min(f[:3]) < 0 or max(f[:3]) >= nv for f in faces):
        raise ValueError("face references unknown vertex")
    return vertices, faces, nf


def state(path):
    pts = list(POINT.iter_unpack(path.read_bytes()))
    if len(pts) not in (19, 28) or not all(math.isfinite(t) for v in pts for t in v):
        raise ValueError(f"invalid joint record {path.name}")
    width = (len(pts) - 1) // 3
    return (unit(pts[0]), *(dict(zip(JOINTS, pts[i:i+width])) for i in range(1, len(pts), width)))


def region(verts, neutral, joint):
    """Rest-space envelope; membership never changes with the new weights."""
    pivot = neutral["hinge"]
    axis = sub(neutral["distal"], pivot)
    size = math.sqrt(dot(axis, axis))
    axis = unit(axis)
    upper = math.dist(pivot, neutral["proximal"])
    if joint == "hand_roll":
        pivot, axis, size = neutral["proximal"], unit(sub(pivot, neutral["proximal"])), upper
    if joint.startswith("mcp"):
        radius = .6 * size
        return {i for i, v in enumerate(verts) if math.dist(v, pivot) < radius}
    radius = {"elbow": .42*size, "knee": .16*size, "wrist": .23*upper,
              "twist": .36*size, "hand_roll": .36*size}[joint]
    if joint not in ("twist", "hand_roll"):
        return {i for i, v in enumerate(verts) if math.dist(v, pivot) < radius}
    inside = set()
    for i, v in enumerate(verts):
        vec = sub(v, pivot)
        t = dot(axis, vec)
        if 0. < t < size and dot(vec, vec) - t*t < radius*radius:
            inside.add(i)
    return inside


def quantile(values, p):
    ordered = sorted(values)
    return ordered[round((len(ordered)-1)*p)] if ordered else 0.


def roll_profile(sample, rest, posed, before, after, inside, reference=None):
    """Measure actual vertex rotation around the forearm in the parent's frame.

    Five equal stations cover the elbow->wrist span. The extra distal station
    verifies hand response separately so a rigid forearm cannot fake a test.
    """
    p0, p1 = rest["proximal"], posed["proximal"]
    bone = sub(rest["hinge"], p0)
    length = math.dist(p0, rest["hinge"])
    axis = unit(bone)
    moved_axis = unit(sub(posed["hinge"], p1))
    # Keep the same material points in each station after the elbow pivot is refit.
    anchors, neutral = reference or (before, rest)
    origin = neutral["proximal"]
    ref_length = math.dist(origin, neutral["hinge"])
    ref_axis = unit(sub(neutral["hinge"], origin))
    bins = [[] for _ in range(6)]
    radii = [[] for _ in range(6)]
    for i, v in enumerate(anchors):
        ref = sub(v, origin)
        along = dot(ref, ref_axis)
        ref_r2 = dot(ref, ref) - along*along
        if ref_r2 < (.015*ref_length)**2:
            continue
        if i in inside:
            station = max(0, min(4, int(5*along/ref_length)))
        elif ref_length < along < 1.40*ref_length and ref_r2 < (.28*ref_length)**2:
            station = 5
        else:
            continue
        a = sub(before[i], p0)
        radial2 = dot(a, a) - dot(a, axis)**2
        if radial2 < (length*1e-6)**2:
            continue
        b = sub(after[i], p1)
        moved_radius = math.dist(cross(b, moved_axis), (0, 0, 0))
        radii[station].append(moved_radius/math.sqrt(radial2))
        if moved_radius < 1e-7:
            continue
        bins[station].append(relative_turn(rest, posed, a, b, axis)[0])
    return [dict(sample=sample, start_pct=i*20, end_pct=(i+1)*20 if i < 5 else 140,
                 vertices=len(v), p10_deg=quantile(v, .10), median_deg=quantile(v, .50),
                 p90_deg=quantile(v, .90), radius_ratio_p10=quantile(radii[i], .10),
                 radius_ratio_median=quantile(radii[i], .50)) for i, v in enumerate(bins)]


def area(vertices, f):
    a, b, c = (vertices[i] for i in f[:3])
    n = cross(sub(b, a), sub(c, a))
    return .5 * math.sqrt(dot(n, n))


def knee_plane(pose):
    """过膝旋转中心，截面法线取大腿和小腿两个有向单位向量的角平分线。"""
    pivot = pose["hinge"]
    upper, lower = unit(sub(pivot, pose["proximal"])), unit(sub(pose["distal"], pivot))
    normal = unit(tuple(a+b for a, b in zip(upper, lower)))
    seed = min(((1., 0., 0.), (0., 1., 0.)), key=lambda v: abs(dot(normal, v)))
    across = unit(cross(seed, normal))
    return pivot, normal, across, cross(normal, across)


def ring_area(poly):
    return abs(sum(x*v-y*u for (x, y), (u, v) in zip(poly, poly[1:]+poly[:1]))) * .5


def slice_knee(vertices, faces, plane, follow=None):
    """Locate one closed contour around the joint, preserving UV seam continuity.

    The follow mode transports the very same edge intersection points, using
    their interpolation parameters, to the posed mesh before projection.
    """
    def project(a, b, t, axes):
        hit = tuple(x+t*(y-x) for x, y in zip(a, b))
        p = sub(hit, axes[0])
        return dot(p, axes[2]), dot(p, axes[3])

    graph, material, carried = defaultdict(set), defaultdict(set), {}
    for i, j, k, mat in faces:
        cuts = set()
        for a, b in ((i, j), (j, k), (k, i)):
            d0 = dot(sub(vertices[a], plane[0]), plane[1])
            d1 = dot(sub(vertices[b], plane[0]), plane[1])
            if (d0 > 0.) == (d1 > 0.):
                continue
            t = d0/(d0-d1)
            key = tuple(round(x, 4) for x in project(vertices[a], vertices[b], t, plane))
            cuts.add(key)
            if follow:
                posed, target = follow
                carried[key] = project(posed[a], posed[b], t, target)
        if len(cuts) == 2:
            a, b = cuts
            graph[a].add(b)
            graph[b].add(a)
            material[a].add(mat)
            material[b].add(mat)
    unseen, loops = set(graph), []
    while unseen:
        poly = [unseen.pop()]
        while len(graph[poly[-1]]) == 2:
            nxt = next(v for v in graph[poly[-1]] if len(poly) == 1 or v != poly[-2])
            if nxt == poly[0]:
                # Only accept a loop enclosing the hinge. Never bridge an open cut.
                hits = sum((y > 0) != (v > 0) and x-y*(u-x)/(v-y) > 0
                           for (x, y), (u, v) in zip(poly, poly[1:]+poly[:1]))
                if hits % 2:
                    mids = set().union(*(material[k] for k in poly))
                    tracking = ring_area([carried[k] for k in poly]) if follow else None
                    loops.append((ring_area(poly), tracking, len(poly), mids))
                break
            if nxt not in unseen:
                break
            unseen.remove(nxt)
            poly.append(nxt)
    # Inner contour keeps the focus on the leg in a layered costume.
    return min(loops, key=lambda t: t[0]) if loops else None


def knee_section(sample, before, after, faces, inside, rest, posed):
    # Include the one-ring boundary: a bent knee can cut the next strip of triangles.
    near = [f for f in faces if f[0] in inside or f[1] in inside or f[2] in inside]
    plane = knee_plane(posed)
    src = slice_knee(before, near, knee_plane(rest), (after, plane))
    dst = slice_knee(after, near, plane)
    valid = bool(src and dst and src[0] > 1e-8 and src[3] == dst[3])
    return dict(sample=sample, section_valid=valid,
                material_ids=",".join(map(str, sorted(src[3]))) if src else "",
                rest_points=src[2] if src else 0, posed_points=dst[2] if dst else 0,
                rest_area=src[0] if src else "", posed_area=dst[0] if dst else "",
                tracked_area=src[1] if src else "",
                recut_pct=100*dst[0]/src[0] if valid else "",
                tracked_pct=100*src[1]/src[0] if valid else "")


def strain(before, after, faces, worst=None):
    edges = set()
    base_area, new_area = 0., 0.
    for a, b, c, mat in faces:
        for i, j in ((a, b), (b, c), (c, a)):
            edges.add((min(i, j), max(i, j)))
        face = a, b, c
        base_area += area(before, face)
        new_area += area(after, face)
    measurements = []
    for i, j in edges:
        length = math.dist(before[i], before[j])
        if length >= .001:
            measurements.append((math.dist(after[i], after[j])/length, i, j, length))
    if worst is not None:
        ranking = heapq.nlargest(10, measurements, key=lambda x: (abs(x[0]-1.), x[1], x[2]))
        for ratio, i, j, length in ranking:
            worst.append(dict(vertex_a=i, vertex_b=j, rest_length=length,
                              posed_length=ratio*length, signed_change_pct=100*(ratio-1.)))
    ratios = [r[0] for r in measurements]
    errors = [abs(r - 1.) for r in ratios]
    return dict(faces=len(faces), edges=len(ratios),
                area_ratio=new_area/base_area if base_area > 1e-9 else 0.,
                ratio_p05=quantile(ratios, .05), ratio_p95=quantile(ratios, .95),
                abs_edge_p95_pct=100*quantile(errors, .95),
                over_25_pct=100*sum(e > .25 for e in errors)/max(len(errors), 1))


def describe(root, sample, joint, degrees, verts, faces, inside=None, worst=None, sections=None,
             reference=None):
    axis, rest, posed, reset = state(root / (sample + ".joint"))
    deformed, _, nf = mesh(root / (sample + ".bin"))
    if len(verts) != len(deformed) or nf != len(faces):
        raise ValueError(f"mesh topology changed in {sample}")
    distal0 = sub(rest["distal"], rest["hinge"])
    distal1 = sub(posed["distal"], posed["hinge"])
    if joint in ("twist", "hand_roll"):
        key = min(("x", "y", "z"), key=lambda k: abs(dot(axis, rest[k])))
        actual, off_axis = relative_turn(rest, posed, rest[key], posed[key], axis)
        if joint == "twist":
            off_axis = max(off_axis, angle(distal0, distal1))
    else:
        actual, off_axis = relative_turn(rest, posed, distal0, distal1, axis)
    bend0 = angle(sub(rest["hinge"], rest["proximal"]), distal0)
    bend1 = angle(sub(posed["hinge"], posed["proximal"]), distal1)
    if inside is None:
        inside = region(verts, rest, joint)
    local = [f for f in faces if f[0] in inside and f[1] in inside and f[2] in inside]
    movement = quantile([math.dist(verts[i], deformed[i]) for i in inside], .95)
    pivot_shift = math.dist(rest["hinge"], posed["hinge"])
    dx, dy, dz = sub(posed["distal"], rest["distal"])
    lateral = abs(dx)/max(1.e-9, math.hypot(dx, dy))
    reset_error = max(math.dist(rest[k], reset[k]) for k in rest)
    aim_error = 0.
    if joint in ("elbow", "knee"):
        preferred = (0., -1. if joint == "elbow" else 1., 0.)
        aim_error = angle(cross(distal0, preferred), axis)
    profile = (roll_profile(sample, rest, posed, verts, deformed, inside, reference)
               if joint == "hand_roll" else [])
    measures = strain(verts, deformed, local)
    flags = []
    # 以下容差只筛掉没有复现指定姿势或无法比较的采样，不作为蒙皮质量阈值。
    if abs(actual - degrees) > max(5, degrees*.15):
        flags.append("angle")
    if off_axis > max(8, degrees*.3) or aim_error > 20:
        flags.append("axis")
    if joint == "knee" and (dy <= 0 or lateral > math.sin(math.radians(20))):
        flags.append("knee_direction")
    if pivot_shift > .05:
        flags.append("pivot")
    if profile:
        if profile[-1]["vertices"] < 8 or abs(profile[-1]["median_deg"] - degrees) > .25*degrees:
            flags.append("hand_static")
    elif movement < .02:
        flags.append("mesh_static")
    if reset_error > .001:
        flags.append("reset")
    if measures["edges"] < 12 or not measures["area_ratio"]:
        flags.append("coverage")
    status = ",".join(flags) or "valid"
    if joint == "knee" and sections is not None:
        section = knee_section(sample, verts, deformed, faces, inside, rest, posed)
        sections.append(dict(motion=status, **section))
    row = dict(sample=sample, motion=status, requested_deg=degrees, actual_deg=actual,
               off_axis_deg=off_axis, axis_aim_error_deg=aim_error,
               bend_delta_deg=bend1-bend0, pivot_shift=pivot_shift,
               tip_shift=math.dist(rest["distal"], posed["distal"]), tip_dx=dx, tip_dy=dy,
               tip_dz=dz, tip_lateral_fraction=lateral, reset_error=reset_error,
               move_p95=movement, vertices=len(inside), **measures)
    per_material = defaultdict(list)
    for f in local:
        per_material[f[3]].append(f)
    groups = []
    for mat, tris in sorted(per_material.items()):
        ranking = [] if worst is not None else None
        header = dict(sample=sample, motion=status, material_id=mat)
        groups.append(dict(**header, **strain(verts, deformed, tris, ranking)))
        if worst is not None:
            worst.extend(dict(**header, **edge) for edge in ranking)
    return row, groups, profile


def write(path, rows):
    if not rows:
        raise ValueError(f"no samples for {path.name}")
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), delimiter="\t")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: round(v, 6) if isinstance(v, float) else v for k, v in row.items()})


def read_run(root):
    log = (root / "probe.log").read_text(encoding="utf-8-sig").splitlines()
    if log[-1:] != ["COMPLETE"]:
        raise ValueError(f"incomplete probe in {root}, check probe.log")
    verts, faces, _ = mesh(root / "rest.bin", rest=True)
    restored, _, nf = mesh(root / "restored.bin")
    if len(restored) != len(verts) or nf != len(faces):
        raise ValueError("restored topology differs")
    drift = max(map(math.dist, verts, restored))
    return verts, faces, drift, "version=2" in log, "test_fingers=1" in log


def comparison_row(sample, same_pose, old, new):
    return dict(sample=sample, comparable=same_pose,
                old_p95_pct=old["abs_edge_p95_pct"], new_p95_pct=new["abs_edge_p95_pct"],
                delta_pp=new["abs_edge_p95_pct"]-old["abs_edge_p95_pct"] if same_pose else "",
                old_area_ratio=old["area_ratio"], new_area_ratio=new["area_ratio"],
                old_severe_pct=old["over_25_pct"], new_severe_pct=new["over_25_pct"])


def analyze(root, base=None):
    verts, faces, drift, v2, fingers = read_run(root)
    if base:
        bverts, bfaces, bdrift, bv2, bfingers = read_run(base)
        if bdrift > .005 or bv2 != v2:
            raise ValueError("baseline failed to restore or used a different motion protocol")
        if (bfaces != faces or len(bverts) != len(verts)
                or max(map(math.dist, verts, bverts)) > .005):
            raise ValueError("different rest geometry or topology, cannot compare edge strain")
    table, material, comparison, mat_comparison = [], [], [], []
    rolls, worst, sections, old_sections = [], [], [], []
    poses = dict(POSES)
    if fingers:
        poses.update({f"mcp{n}": (60,) for n in range(1, 5)})
    for joint, angles in poses.items():
        if joint == "hand_roll" and not v2:
            joint = "twist"
        for side in "LR":
            for degrees in angles:
                sample = f"{side}_{joint}_{degrees}"
                inside = reference = None
                # 旧版基线没有屈指样本，照常比较 16 个共同姿势，单独报告新动作。
                compare = base is not None and (not joint.startswith("mcp") or bfingers)
                if compare:
                    reference = bverts, state(base / (sample + ".joint"))[1]
                    inside = region(*reference, joint)
                row, groups, stations = describe(root, sample, joint, degrees, verts, faces,
                                                 inside, worst, sections, reference)
                table.append(row)
                material.extend(groups)
                rolls.extend(stations)
                print(f"{sample:12} {row['motion']:20} turn {row['actual_deg']:6.2f} "
                      f"p95 |edge strain| {row['abs_edge_p95_pct']:6.2f}% "
                      f"area {row['area_ratio']:.3f}")
                if compare:
                    old, old_groups, _ = describe(base, sample, joint, degrees, bverts, faces,
                                                  inside, sections=old_sections)
                    same_pose = (drift <= .005 and old["motion"] == row["motion"] == "valid"
                                 and abs(row["actual_deg"] - old["actual_deg"]) < 1.
                                 and abs(row["off_axis_deg"] - old["off_axis_deg"]) < 1.
                                 and old["edges"] == row["edges"])
                    comparison.append(comparison_row(sample, same_pose, old, row))
                    if joint == "knee":
                        prev, cur = old_sections[-1], sections[-1]
                        comparable = (same_pose and prev["section_valid"] and cur["section_valid"]
                                      and prev["material_ids"] == cur["material_ids"])
                        for field in ("recut", "tracked"):
                            prev_value = prev[field + "_pct"]
                            cur["old_" + field + "_pct"] = prev_value
                            cur[field + "_delta_pp"] = cur[field + "_pct"]-prev_value if comparable else ""
                    for old_group, group in zip(old_groups, groups):
                        measured = same_pose and group["edges"] >= 12
                        mat_comparison.append(dict(material_id=group["material_id"],
                                                   **comparison_row(sample, measured, old_group, group)))
    write(root / "pose_metrics.tsv", table)
    write(root / "pose_materials.tsv", material)
    if worst:
        write(root / "pose_worst_edges.tsv", worst)
    if rolls:
        write(root / "pose_roll.tsv", rolls)
    if sections:
        write(root / "pose_knee_sections.tsv", sections)
    if comparison:
        write(root / "pose_comparison.tsv", comparison)
        write(root / "pose_material_comparison.tsv", mat_comparison)
        print(f"Comparable poses: {sum(r['comparable'] for r in comparison)}/{len(comparison)}")
    print(f"Restored max vertex drift: {drift:.6f}; "
          f"valid motions: {sum(r['motion']=='valid' for r in table)}/{len(table)}")
    valid = drift <= .005 and all(r["motion"] == "valid" for r in table)
    return 0 if valid and all(r["comparable"] for r in comparison) else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--compare", type=Path)
    args = parser.parse_args()
    try:
        sys.exit(analyze(args.output, args.compare))
    except (OSError, ValueError, struct.error) as exc:
        sys.exit(f"Pose probe failed: {exc}")
