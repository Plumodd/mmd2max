"""掌指关节权重过渡。沿三角网格调整已有混权，绝不向邻指新增影响。"""
from __future__ import annotations

import math
from collections import defaultdict
from itertools import combinations

from .coords import convert_vec
from .rigid_accessories import (_protected_vertices, consistent_material,
                                shared_material_sites, single_fan)


_HAND_SKIN = {"手", "手掌", "手指", "hand", "hands", "finger", "fingers",
              "肌", "肌肤", "肌膚", "皮肤", "皮膚", "skin"}
_GLOVE = {"手套", "手袋", "glove", "gloves"}


def _hand_material(mat):
    # 两个名称都必须表意明确或为导出器占位名。金属手套 / Gloves 仍是硬件。
    return (consistent_material(mat.name, mat.name_en, _HAND_SKIN)
            or consistent_material(mat.name, mat.name_en, _GLOVE))


def _hand_ranges(materials, faces, positions):
    """按坐标保护跨材质接缝。所有材质合计只扫一次面表。"""
    ranges = []
    stop = 0
    for mat in materials:
        start, stop = stop, stop + mat.index_count//3
        if mat.index_count < 0 or mat.index_count % 3 or stop > len(faces):
            return [], set()
        if _hand_material(mat):
            ids = {i for tri in faces[start:stop] for i in tri}
            ranges.append((start, stop, mat, ids))
    if not ranges or stop != len(faces):
        return [], set()
    return ranges, shared_material_sites(ranges, faces, positions)


def _islands(tris, indices, positions, deform, blocked):
    """同位置但权重冲突、仅点接触、非流形的岛保持原样，其他岛独立验收。"""
    copies = defaultdict(list)
    for i in sorted(indices):
        copies[positions[i]].append(i)
    rep = {i: group[0] for group in copies.values() for i in group}
    weights, fixed, unsafe = {}, set(), set()
    for p, group in copies.items():
        i = group[0]
        row = weights[i] = dict(deform[i])
        if p in blocked:
            fixed.add(i)
        if (not row or abs(sum(row.values())-1) > .00001
                or any(not 0 < v <= 1 for v in row.values())
                or any(dict(deform[j]) != row for j in group[1:])):
            unsafe.add(i)

    fans = defaultdict(list)
    for tri in tris:
        a, b, c = (rep[i] for i in tri)
        if a == b or b == c or a == c:
            unsafe.update((a, b, c))
        fans[a].append((b, c))
        fans[b].append((c, a))
        fans[c].append((a, b))

    unseen = set(weights)
    while unseen:
        island = [unseen.pop()]
        neighbors = {}
        for i in island:
            ring = fans[i]
            if not single_fan(ring, closed=False):
                unsafe.add(i)
            adjacent = {j for pair in ring for j in pair}
            if i not in fixed:
                neighbors[i] = adjacent
            for j in adjacent:
                if j in unseen:
                    unseen.remove(j)
                    island.append(j)
        if unsafe.isdisjoint(island):
            yield neighbors, {i: weights[i] for i in island}, copies


def _diff(a, b):
    return (a[0]-b[0], a[1]-b[1], a[2]-b[2])


def _dot(a, b):
    return a[0]*b[0]+a[1]*b[1]+a[2]*b[2]


def _cross(a, b):
    return (a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0])


def _finger_axes(ids, heads, roots, side):
    """只有手性、拇指及四根近节方向一致时才做动态拟合。退化时保留拓扑平滑。"""
    # 两节结构也可确定屈曲轴。若只有部分长指有第三节，不猜测缺节原因。
    tips = [len(ids.get(f"Finger{d}2", ())) for d in range(1, 5)]
    if any(tips) and any(n != 1 for n in tips):
        return {}
    thumb_joint = ids.get("Finger01", ())
    if len(thumb_joint) != 1 or not 0 <= thumb_joint[0] < len(heads):
        return {}
    thumb, next_thumb = heads[ids["Finger0"][0]], heads[thumb_joint[0]]
    anchors = [heads[ids["Hand"][0]], thumb, next_thumb]
    for d in range(1, 5):
        anchors.extend((heads[ids[f"Finger{d}"][0]], heads[ids[f"Finger{d}1"][0]]))
    spacing = .01*min(length for _, _, length in roots.values())
    if any(not math.isfinite(v) for p in anchors for v in p):
        return {}
    if any(math.dist(p, q) <= spacing for p, q in combinations(anchors, 2)):
        return {}

    # 指列由食指指向小指。Max 坐标下左手的掌心在叉积正侧，右手在负侧。
    # 判据使用夹角的正弦和方向余弦，不随模型单位或手掌世界姿态变化。
    across = _diff(heads[ids["Finger41"][0]], heads[ids["Finger11"][0]])
    span = math.hypot(*across)
    sign = 1. if side == "L" else -1.
    axes = {}
    for k, (digit, center, length) in roots.items():
        direction = _diff(heads[ids[f"Finger{digit}1"][0]], center)
        palmar = _cross(across, direction)
        magnitude = math.hypot(*palmar)
        if not .5*span*length <= magnitude < math.inf:
            return {}
        for point in (thumb, next_thumb):
            facing = sign*_dot(palmar, _diff(point, center))
            if not .05*magnitude*math.dist(point, center) <= facing < math.inf:
                return {}
        axis = _cross(direction, palmar)
        size = math.hypot(*axis)
        if not 0. < size < math.inf:
            return {}
        axes[k] = tuple(sign*v/size for v in axis)
    return axes


def _project_step(row, bounds, derivatives):
    """保留总权重和原影响骨。每轮每项最多走 0.025，触界后只在剩余项间分配。"""
    free = set(row)
    proposal = dict(row)
    while free:
        shift = (sum(proposal.values())-1.)
        lam = (sum(.7*derivatives[k][0]/derivatives[k][1] for k in free)-shift)
        lam /= sum(1./derivatives[k][1] for k in free)
        clamp = {}
        for k in free:
            g, h = derivatives[k]
            lo, hi = bounds[k]
            x = row[k] - (.7*g-lam)/h
            proposal[k] = max(lo, row[k]-.025, min(hi, row[k]+.025, x))
            clamp[k] = proposal[k]-x
        residual = sum(proposal.values())-1.
        if abs(residual) <= 1.e-10:
            return proposal
        frozen = {k for k in free if clamp[k]*residual > 0}
        if not frozen:
            break
        free.difference_update(frozen)
        for k in free:
            proposal[k] = row[k]
    return row


def _refine_flexion(rows, weights, points, roots, axes, graph, limits, edges):
    """按单指屈曲时的边长残差做有界拟合，同时限制反伸时出现新的折痕。"""
    if not axes:
        return rows
    bounds = {}
    for i in graph:
        bounds[i] = {k: (max(min(w, .00001), w-.08), min(1., w+.08))
                     for k, w in weights[i].items()}
        for k, initial, dist in limits[i]:
            fixed = weights[i][k]-initial
            lo, hi = bounds[i][k]
            bounds[i][k] = max(lo, fixed-dist), min(hi, fixed+dist)
    base = rows.copy()
    terms = []
    for degrees, gain in ((60, 1.), (85, .25), (-15, 64.)):
        # Rodrigues 公式算每个点跟随单节骨旋转时的单位权重位移。
        theta = math.radians(degrees)
        s, c = math.sin(theta), 1.-math.cos(theta)
        delta = {}
        for i, j, length in edges:
            for k in (weights[i].keys() | weights[j].keys()) & roots.keys():
                for index in (i, j):
                    if (index, k) not in delta:
                        u = _cross(axes[k], _diff(points[index], roots[k][1]))
                        v = _cross(axes[k], u)
                        delta[index, k] = tuple(s*x+c*y for x, y in zip(u, v))
                a, b = delta[i, k], delta[j, k]
                e = _diff(points[i], points[j])
                sq = length*length
                terms.append((i, j, k, _dot(e, a)/sq, _dot(e, b)/sq, _dot(a, a)/sq,
                              _dot(b, b)/sq, _dot(a, b)/sq, gain, degrees < 0))

    for _ in range(8):
        # 对角 Gauss-Newton 近似。拉伸与压缩都罚，保留趋近初始平滑结果的弱约束。
        deriv = {i: {k: [w-base[i][k], 1.] for k, w in rows[i].items()} for i in graph}
        for i, j, k, a, b, aa, bb, ab, gain, extend in terms:
            u, v = rows[i].get(k, 0.), rows[j].get(k, 0.)
            # 位移按权重线性相加，边长比的平方是关于两端权重的二次式。
            length = math.sqrt(max(1.e-10, 1.+u*(2*a+aa*u)-v*(2*b-bb*v)-2*ab*u*v))
            error = length-1.
            if extend:
                excess = abs(error)-.20
                if excess <= 0:
                    continue
                gain *= min(1., 40.*excess)
                error = math.copysign(excess, error)
            for index, d, square in ((i, (a+aa*u-ab*v)/length, aa),
                                     (j, (-b+bb*v-ab*u)/length, bb)):
                if index in deriv and k in deriv[index]:
                    pair = deriv[index][k]
                    pair[0] += gain*d*error
                    pair[1] += gain*(.8*d*d+.2*square)
        for i in graph:
            rows[i] = _project_step(rows[i], bounds[i], deriv[i])
    return rows


def _links(mapping, old_to_new, heads, side):
    # 只有完整五指才可用固定的指号排除拇指。压缩过、重复或缺节的映射不猜。
    prefix = f"Bip001 {side} "
    ids = defaultdict(list)
    for old, target in (mapping or {}).items():
        if old in old_to_new and target and target.startswith(prefix):
            ids[target[len(prefix):]].append(old_to_new[old])
    parts = ["Hand", "Finger0"] + [f"Finger{d}{s}" for d in range(1, 5) for s in ("", "1")]
    if any(len(ids[name]) != 1 or not 0 <= ids[name][0] < len(heads) for name in parts):
        return None
    if len({ids[name][0] for name in parts}) != len(parts):
        return None
    hand = ids["Hand"][0]
    roots = {}
    for d in range(1, 5):
        a, b = ids[f"Finger{d}"][0], ids[f"Finger{d}1"][0]
        length = math.dist(heads[a], heads[b])
        if not 1e-6 < length < math.inf:
            return None
        roots[a] = (d, heads[a], length)
    return hand, roots, _finger_axes(ids, heads, roots, side)


def _relax(neighbors, weights, points, links):
    hand, roots, axes = links
    allowed = {hand, *roots}
    graph = {}
    edges = set()
    for i, adjacent in neighbors.items():
        row = weights[i]
        if not 2 <= len(row) <= 3 or not row.keys() <= allowed:
            continue
        fingers = [roots[k] for k in row if k != hand]
        if max(x[0] for x in fingers) - min(x[0] for x in fingers) > 1:
            continue
        if any(math.dist(points[i], p) > .80*size for _, p, size in fingers):
            continue
        # 一圈内碰到拇指、中节或其他骨就锁住边界。单骨点可以当锚，不能改成混权。
        if any(not weights[j].keys() <= allowed for j in adjacent):
            continue
        local = {}
        for j in adjacent:
            d = math.dist(points[i], points[j])
            if d > 1.e-7:
                local[j] = 1.0 / (d*d)
                edges.add((min(i, j), max(i, j), d))
        if local:
            graph[i] = local
    if not graph:
        return {}

    # 单指屈曲 60°，以边中点到关节的距离估计权重差引起的相对伸长。
    spans, limits = [], defaultdict(list)
    for i, j, d in edges:
        mid = tuple((x+y)*.5 for x, y in zip(points[i], points[j]))
        factors = {k: math.dist(mid, roots[k][1])/d
                   for k in (weights[i].keys() | weights[j].keys()) - {hand}}
        spans.append((i, j, factors))
        if i not in graph:
            i, j = j, i
        if j not in graph:
            # 保护与固定端相接的短边，不把原本位于指缝的尖峰推到外圈。
            for k, ratio in factors.items():
                if k in weights[i] and ratio > 0:
                    initial = weights[i][k] - weights[j].get(k, 0)
                    limits[i].append((k, initial, max(abs(initial), .65/ratio)))

    def stress(rows):
        return [max(abs(rows[i].get(k, 0) - rows[j].get(k, 0))*r for k, r in factors.items())
                for i, j, factors in spans]

    old = stress(weights)
    if sum(v > 1. for v in old) < 8:
        return {}  # 对零星尖峰或原本平缓的过渡不做全局平滑。
    rows = dict(weights)
    for _ in range(3):
        before = rows.copy()
        for i, local in graph.items():
            # 每轮同时更新。归一化仅在本点原有影响骨集合中进行。
            avg = {k: sum(before[j].get(k, 0)*inv for j, inv in local.items()) for k in weights[i]}
            total = sum(avg.values())
            if total <= 0:
                continue
            candidate = {k: .35*before[i][k] + .65*a/total for k, a in avg.items()}
            peak = max(abs(v-weights[i][k]) for k, v in candidate.items())
            factor = .08/peak if peak > .08 else 1.
            for k, initial, bound in limits[i]:
                delta = candidate[k]-weights[i][k]
                if delta > 0:
                    factor = min(factor, (bound-initial)/delta)
                elif delta < 0:
                    factor = min(factor, (bound+initial)/-delta)
            rows[i] = {k: weights[i][k]+factor*(v-weights[i][k]) for k, v in candidate.items()}

    rows = _refine_flexion(rows, weights, points, roots, axes, graph, limits, edges)
    new = stress(rows)
    if max(new) >= max(old) or sum(v*v for v in new) >= sum(v*v for v in old):
        return {}
    return {i: rows[i] for i in graph
            if any(abs(v-weights[i][k]) > 1.e-7 for k, v in rows[i].items())}


def relax_knuckle_weights(model, faces, positions, deform, heads, mapping, old_to_new, scale, vert_remap):
    """仅在手、皮肤或手套材质中处理明确的掌指过渡，保留形态键和源 SDEF/QDEF。"""
    hands = [(s, links) for s in "LR" if (links := _links(mapping, old_to_new, heads, s))]
    if not hands:
        return deform, []
    ranges, blocked = _hand_ranges(model.materials, faces, positions)
    if not ranges:
        return deform, []
    blocked.update(positions[i] for i in _protected_vertices(model, vert_remap))
    finger_roots = {k for _, (_, roots, _) in hands for k in roots}
    notes, out = [], None
    for start, stop, mat, ids in ranges:
        # 大片肌肤可能完全不含手。实际改权还要求同侧掌/指根骨集合和近节距离。
        if not any(k in finger_roots for i in ids for k, _ in deform[i]):
            continue
        counts = defaultdict(int)
        for neighbors, weights, copies in _islands(faces[start:stop], ids, positions, deform, blocked):
            if len(weights) < 5:  # 四个位置最多组成六条边，达不到八条高风险边的门槛。
                continue
            points = {i: convert_vec(positions[i], scale) for i in weights}
            for side, links in hands:
                for i, row in _relax(neighbors, weights, points, links).items():
                    if out is None:
                        out = list(deform)
                    for j in copies[positions[i]]:
                        out[j] = [(k, row[k]) for k, _ in deform[j]]
                        counts[side] += 1
        for side, count in sorted(counts.items()):
            notes.append(f"  {side} 掌指过渡「{mat.name or mat.name_en}」平滑 {count} 个顶点，保留原影响骨")
    return (out if out is not None else deform), notes
