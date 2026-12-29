"""膝、腕双骨皮肤的共用过渡处理。保护固定边、UV 缝和非流形接触。"""
from __future__ import annotations

from collections import defaultdict
import math

from .coords import convert_vec
from .rigid_accessories import consistent_material, single_fan


_SLOPE = 0.65
_SHORT_EDGE_RATIO = 0.05  # 相对局部半径。正常环距保留平滑器的双端解。


def _radius(p, pivot, axis):
    along = sum((x - h) * a for x, h, a in zip(p, pivot, axis))
    return math.dist(p, tuple(h + along * a for h, a in zip(pivot, axis)))


def _active_limits(sites, edges):
    # 转动一弧度时，权重差造成的相对位移约为 |Δw| × 局部半径。
    # 只启动存在大梯度且跨越主控骨的连通片，判别比例与模型尺寸无关。
    links = defaultdict(set)
    triggers = set()
    limits = []
    for a, b in sorted(edges):
        wa, ra, pa = sites[a]
        wb, rb, pb = sites[b]
        ratio = 2.0 * math.dist(pa, pb) / (ra + rb)
        if ratio < 1e-6:
            continue
        links[a].add(b)
        links[b].add(a)
        limits.append((a, b, 0.22 * ratio))
        if (wa - 0.5) * (wb - 0.5) < 0 and abs(wa - wb) > _SLOPE * ratio:
            triggers.update((a, b))
    active = set()
    while triggers:
        start = triggers.pop()
        component, todo = {start}, [start]
        for a in todo:
            for b in links[a]:
                if b not in component:
                    component.add(b)
                    todo.append(b)
        triggers.difference_update(component)
        if len(component) >= 6:
            active.update(component)
    return [(a, b, cap) for a, b, cap in limits if a in active]


def _limit(original, value, cap):
    # 保留主控与平权。原来存在的影响不能被压到 TSV 六位小数的舍零范围。
    value = min(original + cap, max(original - cap, value))
    value = min(max(original, 0.99999), max(min(original, 0.00001), value))
    if original > 0.5:
        return max(min(original, 0.50001), value)
    if original < 0.5:
        return min(max(original, 0.49999), value)
    return original


def _relax(sites, limits):
    # 每轮只消除超出上限的部分，两端分担，统一更新以免遍历顺序影响结果。
    weights = {v: row[0] for v, row in sites.items()}
    for _ in range(8):
        steps = defaultdict(list)
        for a, b, cap in limits:
            dw = weights[a] - weights[b]
            if abs(dw) > cap:
                step = math.copysign((abs(dw) - cap) * 0.5, dw)
                steps[a].append(-step)
                steps[b].append(step)
        if not steps:
            break
        for v, moves in steps.items():
            original = sites[v][0]
            value = weights[v] + math.fsum(moves) / len(moves)
            weights[v] = _limit(original, value, 0.22)
    return {v: t for v, t in weights.items() if abs(t - sites[v][0]) > 1e-6}


def _distal_weight(row, pair, distal, proximal):
    if row and row.keys() <= pair:
        return row.get(distal, 0.0)
    # 同段副捩也在腕关节近端，屈腕时其掌骨占比为 0。这里只读固定边，
    # 不修改副捩的轴向继承或骨权重。
    if row and proximal and row.keys() <= proximal[distal]:
        return 0.0
    return None


def _diffuse_wrist(plan, sites, owner, neighbors, limits, distal, proximal):
    # 腕部弯曲方向多。用距离倒数的三次方抑制短边上的大梯度，保留长边跨度，
    # 每轮都计入固定端，以免只把压缩从一行短边推到下一行。
    active = {i for a, b, _ in limits for i in (a, b)}
    samples = {}
    for i in active:
        pair = frozenset(b for b, _ in plan.deform[i])
        _, radius, p = sites[i]
        unique = {}
        for j in neighbors[i]:
            w = _distal_weight(dict(plan.deform[j]), pair, distal[i], proximal)
            if w is None:
                continue
            q = convert_vec(plan.positions[j], plan.scale)
            d = math.dist(p, q)
            if d > 1e-6 * radius:
                unique[q, w] = owner.get(j), w, (radius / d) ** 3
        if unique:
            total = math.fsum(row[2] for row in unique.values())
            samples[i] = [(j, w, f / total) for j, w, f in unique.values()]
    weights = {i: sites[i][0] for i in active}
    for _ in range(12):
        weights = {i: 0.4 * weights[i] + 0.6 * math.fsum(
            weights.get(j, w) * f for j, w, f in rows) for i, rows in samples.items()}
    return {i: _limit(sites[i][0], w, 0.18) for i, w in weights.items()}


def _guard_boundaries(plan, segments, sites, owner, neighbors, updated, proximal=None):
    # 不能把关节的突变移到紧邻单骨点的短边。固定端已有陡坡时至多保持原状，
    # 其余边不超过触发线。UV 副本共用来自各侧的限制。
    pending = list(updated)
    for v in pending:
        if v not in updated:
            continue
        pair = frozenset(b for b, _ in plan.deform[v])
        tip, pivot, axis, _ = segments[pair]
        original, radius, p = sites[v]
        value = updated[v]
        for j in neighbors[v]:
            row = dict(plan.deform[j])
            fixed = _distal_weight(row, pair, tip, proximal)
            if fixed is None:
                value = original
                break
            q = convert_vec(plan.positions[j], plan.scale)
            ratio = 2.0 * math.dist(p, q) / (radius + _radius(q, pivot, axis))
            cap = max(abs(original - fixed), _SLOPE * ratio)
            other = owner.get(j)
            if other in updated and row.keys() == pair:
                # 极短边的两端都可能在移动。若其中一端被外侧单骨点限幅，
                # 另一端也要回退，否则原本等权的边会被拉开。只向原值回退。
                if ratio > _SHORT_EDGE_RATIO:
                    continue
                fixed = updated[other]
            low, high = min(original, fixed - cap), max(original, fixed + cap)
            value = min(high, max(low, value))
        if abs(value - original) <= 1e-6:
            del updated[v]
        elif abs(value - updated[v]) > 1e-12:
            updated[v] = value
        else:
            continue
        # 被限幅的点可能改变相邻短边的可行范围，锁回原值的点成为固定端。
        pending.extend(owner[j] for j in neighbors[v] if owner.get(j) in updated)


def gradient_updates(plan, segments, skin, *, wrist_twists=None):
    """segments 按双骨编号集合索引，保存远端骨号、关节中心、轴和段长。"""
    if not segments or len(plan.positions) != len(plan.deform):
        return {}
    protected = {plan.vert_remap[i] for m in plan.model.morphs if m.morph_type == 1
                 for i, _ in m.items if 0 <= i < len(plan.vert_remap)}
    cursor = 0
    for mat in plan.model.materials:
        stop = cursor + mat.index_count // 3
        if mat.index_count < 0 or mat.index_count % 3 or stop > len(plan.faces):
            return {}
        if not (consistent_material(mat.name, mat.name_en, skin) and mat.diffuse[3] >= 0.999):
            for i in range(cursor, stop):
                protected.update(plan.faces[i])
        cursor = stop
    if cursor != len(plan.faces):
        return {}

    # 只改原本就是双骨线性混合的点。UV 缝的同位点共用解，不焊接网格。
    def position(v):
        return tuple(round(x * plan.scale, 6) for x in plan.positions[v])

    sites, owner, distal, reps, blocked = {}, {}, {}, {}, set()
    for v, src in zip(plan.vert_remap, plan.model.vertices):
        if not 0 <= v < len(plan.deform) or v in protected:
            continue
        if src.deform_type not in ("BDEF2", "BDEF4") or len(src.weights) != 2:
            continue
        if len(plan.deform[v]) != 2:
            continue
        w = dict(plan.deform[v])
        segment = segments.get(frozenset(w))
        if (not segment or min(w.values()) <= 0.0
                or not math.isclose(sum(w.values()), 1.0, abs_tol=1e-6)):
            continue
        if wrist_twists and {plan.old_to_new.get(i) for i, _ in src.weights} != w.keys():
            continue  # 手捩必须是作者原来指定的，不能只是剪枝后落到这对骨上。
        tip, pivot, axis, length = segment
        p = convert_vec(plan.positions[v], plan.scale)
        if math.dist(p, pivot) > length * 0.3:
            continue
        radius = _radius(p, pivot, axis)
        if not (radius > length * 0.02 and 0.0 < w[tip] < 1.0):
            continue
        # 按 OBJ 输出精度找同位点；原精度有差异时保守锁住整组，不合并解。
        rep = reps.setdefault(position(v), v)
        record = w[tip], radius, p
        if sites.setdefault(rep, record) != record or distal.setdefault(rep, tip) != tip:
            blocked.add(rep)
        owner[v] = rep
    if not sites:
        return {}
    # 同位点中有被保护的点或不同权重时，整组不动，避免裂缝。
    for v in range(len(plan.positions)):
        if v not in owner and (rep := reps.get(position(v))) is not None:
            blocked.add(rep)
    neighbors, fans = defaultdict(set), defaultdict(list)
    for x, y, z in plan.faces:
        if x not in owner and y not in owner and z not in owner:
            continue
        if any(not 0 <= i < len(plan.positions) for i in (x, y, z)):
            return {}
        for i, j, k in ((x, y, z), (y, z, x), (z, x, y)):
            if i in owner:
                a = owner[i]
                neighbors[a].update((j, k))
                fans[a].append((position(j), position(k)))
    # 孤立贴片若仅有一个角与皮肤同位，不能经此点跨岛传递权重。
    blocked.update(a for a, fan in fans.items() if not single_fan(fan, closed=False))
    edges = set()
    for a, adjacent in neighbors.items():
        for j in adjacent:
            b = owner.get(j)
            if b is None or a == b or a in blocked or b in blocked:
                continue
            if distal[a] == distal[b]:
                edges.add((min(a, b), max(a, b)))
    limits = _active_limits(sites, edges)
    if not limits:
        return {}
    if wrist_twists:
        updated = _diffuse_wrist(plan, sites, owner, neighbors, limits, distal, wrist_twists)
    else:
        updated = _relax(sites, limits)
    _guard_boundaries(plan, segments, sites, owner, neighbors, updated, wrist_twists)
    return {v: [(k, updated[r] if k == distal[r] else 1.0 - updated[r])
                for k, _ in plan.deform[v]] for v, r in owner.items() if r in updated}
