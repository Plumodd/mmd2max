"""按袖筒截面调整过窄的屈肘过渡和过于集中的前臂扭转。"""
from __future__ import annotations

import math
from collections import Counter, defaultdict
from statistics import median

from .rigid_accessories import consistent_material, shared_material_sites, single_fan


_SLEEVES = frozenset("""
外套 上衣 袖 袖子 袖管 衣袖 袖筒 长袖 長袖 上着 ジャケット
jacket coat shirt sleeve sleeves longsleeves
""".split())


def _sleeve(mat):
    return consistent_material(mat.name, mat.name_en, _SLEEVES)


def _dot(a, b):
    return sum(x*y for x, y in zip(a, b))


def _arm(model, mapping, old_to_new, twists, side):
    ids = []
    for part in ("UpperArm", "Forearm", "Hand"):
        match = [i for i, node in mapping.items() if node == f"Bip001 {side} {part}"]
        if len(match) != 1 or match[0] not in old_to_new:
            return None
        ids.append(match[0])
    a, b, c = [model.bones[i].position for i in ids]
    arm_length, forearm_length = math.dist(a, b), math.dist(b, c)
    short = min(arm_length, forearm_length)
    if short < 1e-7:
        return None
    upper = [(y - x) / arm_length for x, y in zip(a, b)]
    lower = [(y - x) / forearm_length for x, y in zip(b, c)]
    if _dot(upper, lower) < math.cos(math.radians(25)):
        return None  # 原姿已有明显屈肘，无法用一条轴确定环线先后。
    axis = [x+y for x, y in zip(upper, lower)]
    length = math.hypot(*axis)
    axis = [x/length for x in axis]
    proximal, distal = ({old_to_new[i]} for i in ids[:2])
    knots = [(0., old_to_new[ids[1]])]
    for old, info in twists.items():
        if old in old_to_new:
            if (info.start, info.end) == tuple(ids[:2]):
                proximal.add(old_to_new[old])
            elif (info.start, info.end) == tuple(ids[1:]):
                distal.add(old_to_new[old])
                knots.append((getattr(info, "fraction", 0.), old_to_new[old]))
    knots.sort()
    # 必须有主捩和足够密的分段捩骨。相同角度的两根骨无法判定原作者想用哪根。
    roll = None
    if (knots[-1][0] == 1. and len(knots) == len(distal)
            and all(.01 < y-x <= .35 for (x, _), (y, _) in zip(knots, knots[1:]))):
        roll = lower, forearm_length, old_to_new[ids[2]], knots
    return (b, axis, short, proximal, distal), roll


def _project(p, pivot, axis):
    d = [v - c for v, c in zip(p, pivot)]
    s = _dot(d, axis)
    return s, math.sqrt(max(0., _dot(d, d) - s*s))


def _transition(core, xyz, positions, deform, frame):
    """原有 SDEF 必须覆盖肘两侧并围成袖筒，不能用单片补丁推测整个袖子。"""
    pivot, axis, short, proximal, distal = frame
    pairs = Counter()
    for i in core:
        if len(deform[i]) != 2:
            continue
        lo = next((b for b, _ in deform[i] if b in proximal), None)
        hi = next((b for b, _ in deform[i] if b in distal), None)
        if lo is not None and hi is not None:
            pairs[lo, hi] += 1
    if not pairs:
        return None
    (lo, hi), count = pairs.most_common(1)[0]
    if count < 16 or count != len(core):
        return None
    # 面缝两侧可能使用同一空间位置，截面统计每个位置只计一次。
    ids = list({positions[i]: i for i in core}.values())
    if len(ids) < 16:
        return None
    radius = median(xyz[i][1] for i in ids)
    if not .05*short <= radius <= .33*short:
        return None
    half = min(1.8*radius, .44*short)
    offsets = [xyz[i][0] for i in ids]
    if (max(offsets) - min(offsets) > .8*half or
            abs(median(offsets)) > .22*half):
        return None
    centroid = [sum(col)/len(ids) for col in zip(*(positions[i] for i in ids))]
    if _project(centroid, pivot, axis)[1] > .30*radius:
        return None
    # 两片相向的窄饰带也可能以肘为中心。要求截面在两个横向维度都有显著覆盖。
    i = max(ids, key=lambda j: xyz[j][1])
    direction = [(x-c-xyz[i][0]*d)/xyz[i][1]
                 for x, c, d in zip(positions[i], pivot, axis)]
    spread = [xyz[j][1]**2 - _dot([x-c for x, c in zip(positions[j], pivot)], direction)**2
              for j in ids]
    if median(spread) < (.3*radius)**2:
        return None
    near = [xyz[i][0] for i in ids if dict(deform[i])[hi] < .25]
    far = [xyz[i][0] for i in ids if dict(deform[i])[hi] > .75]
    if len(near) < 4 or len(far) < 4 or not median(near) < 0 < median(far):
        return None
    return lo, hi, half, radius


def _repartition(weights, proximal, lo, hi, target):
    """仅分配上臂/前臂两组总量，各组内部的捩骨相对比例保持不变。"""
    a = sum(w for b, w in weights if b in proximal)
    bsum = sum(w for b, w in weights if b not in proximal)
    result = []
    for bone, w in weights:
        old, new = (a, 1-target) if bone in proximal else (bsum, target)
        if old > 0 and w > 0:
            result.append((bone, w * new / old))
    if a == 0:
        result.append((lo, 1-target))
    if bsum == 0:
        result.append((hi, target))
    return result


def _pieces(tris, indices, positions, deform, xyz, core, protected):
    # 只沿同一材质的三角面和同位 UV 缝传播。独立袖扣、贴片不能因距离近被带动。
    links = defaultdict(set)
    by_pos = {}
    excluded = {positions[v] for v in indices if v not in xyz}
    unsafe = set()
    for i in xyz:
        j = by_pos.setdefault(positions[i], i)
        if (positions[i] in excluded or (i in core) != (j in core)
                or (i != j and sorted(deform[i]) != sorted(deform[j]))):
            unsafe.add(i)
        links[i].add(j)
        links[j].add(i)
    fans = defaultdict(list)
    boundary = set()
    for i, j, k in tris:
        for a, b, c in ((i, j, k), (j, k, i), (k, i, j)):
            if a not in xyz:
                continue
            fans[positions[a]].append((positions[b], positions[c]))
            if b in xyz:
                links[a].add(b)
                links[b].add(a)
            if b not in xyz or c not in xyz:
                boundary.add(a)
    unsafe.update(by_pos[p] for p, rim in fans.items() if not single_fan(rim, closed=False))
    seen = set()
    for i in core:
        if i in seen:
            continue
        group = [i]
        seen.add(i)
        for v in group:
            for j in links[v]:
                if j not in seen:
                    group.append(j)
                    seen.add(j)
        if protected.isdisjoint(group) and unsafe.isdisjoint(group):
            yield group, links, boundary


def _smooth_piece(tris, indices, positions, deform, frame, sdef, protected):
    pivot, axis, short, proximal, distal = frame
    allowed = proximal | distal
    xyz = {}
    for i in indices:
        if deform[i] and all(b in allowed for b, _ in deform[i]):
            s, r = _project(positions[i], pivot, axis)
            if abs(s) <= .46*short and r <= .45*short:
                xyz[i] = (s, r)
    core = sdef.intersection(xyz)
    if len(core) < 16:
        return {}
    updates = {}
    for group, _, _ in _pieces(tris, indices, positions, deform, xyz, core, protected):
        transition = _transition(core.intersection(group), xyz, positions, deform, frame)
        if transition is None:
            continue
        lo, hi, half, radius = transition
        coords = [xyz[v][0] for v in group]
        if min(coords) > -.5*half or max(coords) < .5*half:
            continue
        # 按整片决定是否采用，避免在袖子中间留下未过渡的一排边。
        pending = {}
        for v in group:
            s, r = xyz[v]
            if abs(s) >= half:
                continue
            if not .45*radius <= r <= 1.7*radius:
                break
            target = .5 + s/(2*half)
            new = _repartition(deform[v], proximal, lo, hi, target)
            if len(new) > 4:
                break
            pending[v] = new
        else:
            updates.update(pending)
    return updates


def _roll_row(row, proximal, knots, target):
    """前臂总权重不变，按实际驱动角在相邻两根捩骨之间插值。"""
    result = [(b, w) for b, w in row if b in proximal]
    total = sum(w for b, w in row if b not in proximal)
    angle = min(target, total)
    for (x, a), (y, b) in zip(knots, knots[1:]):
        if angle <= total*y:
            right = (angle - total*x)/(y-x)
            if right < 1e-6:
                result.append((a, total))
            elif total-right < 1e-6:
                result.append((b, total))
            else:
                result.extend(((a, total-right), (b, right)))
            return result


def _less_shear(pending, links, positions, xyz, before, after):
    """一弧度捩转时，比较各条边两端的相对切向位移与静止边长之比。"""
    peaks = [0., 0.]
    sums = [0., 0.]
    for i in pending:
        for j in links[i]:
            if j in pending and i >= j:
                continue
            d = math.dist(positions[i], positions[j])
            if not d:  # UV 拆点
                continue
            ratio = min(xyz[i][1], xyz[j][1])/d
            for k, phases in enumerate((before, after)):
                shear = ratio*abs(phases[i]-phases[j])
                peaks[k] = max(peaks[k], shear)
                sums[k] += shear*shear
    # 已经平顺的袖子无需重刷。峰值和整片剪切都要有明显改善。
    return peaks[0] > .35 and peaks[1] < .90*peaks[0] and sums[1] < .85*sums[0]


def _spread_roll(tris, indices, positions, deform, frame, roll, sdef, protected, elbow):
    """仅沿已识别的长袖扩散腕部转动，保留原有屈肘、屈腕分配和袖口。"""
    pivot, _, short, proximal, distal = frame
    axis, length, hand, knots = roll
    allowed = proximal | distal | {hand}
    fractions = {b: f for f, b in knots}
    fractions[hand] = 1.
    xyz = {}
    for i in indices:
        if deform[i] and all(b in allowed for b, _ in deform[i]):
            s, r = _project(positions[i], pivot, axis)
            if -.70*short <= s <= 1.1*length and .05*length <= r <= .45*length:
                xyz[i] = (s, r)
    core = sdef.intersection(elbow, xyz)
    updates = {}
    for group, links, boundary in _pieces(tris, indices, positions, deform, xyz, core, protected):
        centers = {positions[i]: xyz[i][1] for i in group if i in core}
        if len(centers) < 16 or any(i in sdef and i not in core for i in group):
            continue
        rows = {i: elbow.get(i, deform[i]) for i in group}
        used = {b for row in rows.values() for b, w in row if w >= .05}
        cuff = {i for i, row in rows.items() if any(b == hand for b, _ in row)}
        if (not fractions.keys() <= used or len({positions[i] for i in cuff}) < 8
                or min(xyz[i][0] for i in cuff) < .65*length):
            continue
        radius = median(centers.values())
        half = min(1.6*radius, .40*short)
        # 肘折叠处避免叠加陡峭的扭转梯度。两端分别接回原屈肘区和贴腕区域。
        zone = .4*radius
        stop = length - .2*radius
        if zone >= half or zone >= stop:
            continue

        def phase(row):
            return sum(fractions.get(b, 0.)*w for b, w in row)

        before = {i: phase(row) for i, row in rows.items()}
        after = before.copy()
        pending = {}
        for i, row in rows.items():
            s, _ = xyz[i]
            if i in cuff or s <= -half:
                continue
            if i in boundary or s >= stop or not any(b in distal for b, _ in row):
                break
            target = .25 + .1*s/length
            if s < -zone:
                target = (.25-.1*zone/length)*(s+half)/(half-zone)
            elif s > zone:
                target = 1.-(.75-.1*zone/length)*(stop-s)/(stop-zone)
            new = _roll_row(row, proximal, knots, target)
            after[i] = phase(new)
            if len(new) > 4 or abs(after[i]-before[i]) > .33:
                break
            pending[i] = new
        else:
            if _less_shear(pending, links, positions, xyz, before, after):
                updates.update(pending)
    return updates


def relax_sleeve_weights(model, faces, positions, deform, biped_mapping, old_to_new,
                          twists, vert_remap, joint_blend=None):
    """拓宽过窄的屈肘过渡。可选的 joint_blend 接收长袖上新增的 DQ 混合。"""
    sdef = {v for v, pv in zip(vert_remap, model.vertices)
            if v >= 0 and pv.deform_type == "SDEF"}
    if len(sdef) < 16:
        return deform, []
    spans = []
    start = 0
    for mat in model.materials:
        if mat.index_count < 0 or mat.index_count % 3:
            return deform, []
        stop = start + mat.index_count//3
        if _sleeve(mat):
            ids = {i for f in faces[start:stop] for i in f}
            if len(sdef.intersection(ids)) >= 16:
                spans.append((start, stop, mat.name or mat.name_en, ids))
        start = stop
    if not spans or start != len(faces):
        return deform, []
    boundary = shared_material_sites(spans, faces, positions)
    frames = [(side, _arm(model, biped_mapping, old_to_new, twists, side))
              for side in ("L", "R")]
    protected = {v for v, pv in zip(vert_remap, model.vertices)
                 if v >= 0 and pv.deform_type == "QDEF"}
    for morph in model.morphs:
        if morph.morph_type == 1:
            protected.update(vert_remap[i] for i, _ in morph.items if 0 <= i < len(vert_remap))
    out = None
    notes = []
    for start, stop, name, ids in spans:
        tris = faces[start:stop]
        protected.update(i for i in ids if positions[i] in boundary)
        for side, arm in frames:
            if arm is None:
                continue
            frame, roll = arm
            updates = _smooth_piece(tris, ids, positions, deform, frame, sdef, protected)
            if updates:
                if out is None:
                    out = list(deform)
                notes.append(f"  {side} 肘部袖筒「{name}」：{len(updates)} 个顶点按截面分配屈肘过渡")
                if roll is not None:
                    spread = _spread_roll(tris, ids, positions, deform, frame, roll, sdef,
                                          protected, updates)
                    if spread:
                        updates.update(spread)
                        notes.append(f"  {side} 前臂袖筒「{name}」：{len(spread)} 个顶点分散腕部扭转")
                        if joint_blend is not None:
                            # SDEF 内圈使用全量 DQ。相邻 BDEF 按上下臂混合程度逐渐
                            # 回到线性蒙皮，避免屈肘加捩转时两圈半径突变、相互穿插。
                            proximal = frame[3]
                            for i, row in spread.items():
                                if i in sdef:
                                    continue
                                a = sum(w for b, w in row if b in proximal)
                                value = round(4*a*(1.-a), 6)
                                if value >= .01:
                                    joint_blend[i] = max(value, joint_blend.get(i, 0.))
                for i, row in updates.items():
                    out[i] = row
    return (out if out is not None else deform), notes
