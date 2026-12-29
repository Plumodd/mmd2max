"""深屈膝时协调短裤口、腿带和皮肤的接触。返回值为绑定帧世界坐标位移。"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import math

from .coords import convert_vec
from .knee_profile import _dot, _smooth, _sub
from .rigid_accessories import _protected_vertices, consistent_material, single_fan


_SHORTS = frozenset("裤 褲 短裤 短褲 短パン shorts pants trousers".split())
_CUFF = frozenset("腿带 腿帶 袜口 襪口 袜边 襪邊 legband calfband stockingband".split())


@dataclass(frozen=True)
class KneeClothBinding:
    thigh: int
    calf: int
    angle_sum: float
    garments: tuple[int, ...]
    skin: frozenset[int]


def _local(plan, r, p):
    d = _sub(convert_vec(p, plan.scale), r.pivot)
    return tuple(_dot(d, ax) / r.radius for ax in (r.axis, r.back, r.up))


def _ring(points, upper):
    # 裤口应围住大腿；腿带还应是小腿上的窄环。侧面徽章、单片、长裤不合格。
    if len(points) < 12:
        return None
    x, y, z = zip(*points)
    a, b = (min(z), max(z)) if upper else (-max(z), -min(z))
    if upper:
        if not (2.2 <= a <= 3.5 and b > a + .55 and b <= 5.6):
            return None
    elif not (2.25 <= a <= 3.35 and .12 < b - a < .9 and b < 3.9):
        return None
    if (min(x) > -.55 or max(x) < .55 or min(y) > -.4 or max(y) < .95
            or max(math.hypot(u, v) for u, v in zip(x, y)) > (2.7 if upper else 2.)):
        return None
    angles = sorted(math.atan2(v, u) for u, v in zip(x, y))
    if max(b - a for a, b in zip(angles, angles[1:] + [angles[0] + math.tau])) > 1.4:
        return None
    return math.degrees(max(math.atan2(v, abs(h)) for v, h in zip(y, z)))


def _rings(plan, r, faces, upper):
    # 仅按精确同位点跨 UV 缝连接。原本跨骨混合的裤腰不参与，不能将骨骼推断传给配件。
    bone = r.thigh if upper else r.calf
    copies = defaultdict(set)
    neighbors = defaultdict(set)
    fans = defaultdict(list)
    for face in faces:
        if any(not 0 <= i < len(plan.positions) for i in face):
            return
        if not all(len(plan.deform[i]) == 1 and plan.deform[i][0] == (bone, 1.) for i in face):
            continue
        a, b, c = (plan.positions[i] for i in face)
        for i in face:
            copies[plan.positions[i]].add(i)
        for p, q, s in ((a, b, c), (b, c, a), (c, a, b)):
            neighbors[p].update((q, s))
            fans[p].append((q, s))
    left = set(neighbors)
    while left:
        part = [left.pop()]
        for p in part:
            for q in neighbors[p]:
                if q in left:
                    left.remove(q)
                    part.append(q)
        if not upper and any(not single_fan(fans[p], closed=True) for p in part):
            continue
        peak = _ring([_local(plan, r, p) for p in part], upper)
        if peak is not None:
            yield peak, {i for p in part for i in copies[p]}


def knee_cloth_binding(plan, r):
    """一侧至多选一对相向的裤口和腿带。由调用者在遍历角度之前计算一次。"""
    if not (r.radius > 0 and r.length > 0 and plan.scale > 0
            and len(plan.deform) == len(plan.positions)):
        return None
    spans = []
    cursor = 0
    for m, mat in enumerate(plan.model.materials):
        if mat.index_count < 0 or mat.index_count % 3:
            return None
        end = cursor + mat.index_count // 3
        spans.append((cursor, end))
        cursor = end
    if cursor != len(plan.faces):
        return None
    panels = {}
    for m, mat in enumerate(plan.model.materials):
        if m in r.materials or not mat.diffuse[3] >= .999:
            continue
        upper = consistent_material(mat.name, mat.name_en, _SHORTS)
        if not upper and not consistent_material(mat.name, mat.name_en, _CUFF):
            continue
        start, end = spans[m]
        for peak, ids in _rings(plan, r, plan.faces[start:end], upper):
            if upper in panels:
                return None
            panels[upper] = m, peak, ids
    if len(panels) != 2:
        return None
    top, a, shorts = panels[True]
    bottom, b, cuff = panels[False]
    if not (29. < a < 47. and 23. < b < 42. and 62. < a + b < 80.):
        return None
    # 混合材质边界、重合的未知层、受保护的形态或剪枝后的假单骨点均不自动修改。
    protected = _protected_vertices(plan.model, plan.vert_remap)
    active = shorts | cuff
    if active & protected:
        return None
    sites = {plan.positions[i] for i in active}
    if any(p in sites and i not in active for i, p in enumerate(plan.positions)):
        return None
    original = {i for i, v in zip(plan.vert_remap, plan.model.vertices)
                if i in active and v.deform_type == "BDEF1" and len(v.weights) == 1}
    if active != original:
        return None
    skin = set()
    allowed = {r.thigh, r.calf}
    allowed.update(i for i, d in getattr(plan, "knee_drivers", {}).items()
                   if (d.thigh, d.calf) == (r.thigh, r.calf))
    for m, (start, end) in enumerate(spans):
        if m in (top, bottom):
            # 裤腰处可自然过渡到腰骨。衣料接触区若断在非单骨点则不能只改半个环。
            for face in plan.faces[start:end]:
                if active.isdisjoint(face):
                    continue
                for i in face:
                    if i not in active:
                        _, y, z = _local(plan, r, plan.positions[i])
                        if y > .2 and abs(z) * r.radius < .5 * r.length:
                            return None
            continue
        for n in range(start, end):
            face = plan.faces[n]
            if not active.isdisjoint(face):
                return None
            if m in r.materials:
                skin.update(face)
    skin = frozenset(i for i in skin - protected if 0 <= i < len(plan.deform)
                     and plan.deform[i] and all(b in allowed for b, _ in plan.deform[i]))
    return KneeClothBinding(r.thigh, r.calf, a + b, tuple(sorted(active)), skin)


def knee_cloth_offsets(plan, r, angle, body_offsets, *, binding=None):
    """输出合并时覆盖同键的身体位移，包括零值。衣料默认静止，进入接触区才产生位移。"""
    if not 0. < angle < 180. or not body_offsets:
        return {}
    if binding is None:
        binding = knee_cloth_binding(plan, r)
    if binding is None or (r.thigh, r.calf) != (binding.thigh, binding.calf):
        return {}
    # 后缘关于股骨和胫骨轴的张角决定首次接触。过渡带使相邻姿态插值时也能提早避让。
    excess = angle + binding.angle_sum - 180.
    demand = excess if excess > 6. else max(0., excess + 6.) ** 2 / 24.
    pressure = min(.555, (demand + .12 * max(0., angle - 130.)) / (binding.angle_sum - 14.))
    result = {}
    targets = set(body_offsets).intersection(binding.skin)
    if not targets:
        return {}
    if pressure > 0.:
        targets.update(binding.garments)
    span = r.length / r.radius
    for i in targets:
        x, y, z = _local(plan, r, plan.positions[i])
        # 裸露的膝窝保留原修形。大腿稍晚退让，避免双壁之间透光；小腿两侧要在
        # 抵达腿带前完成过渡，避免原先的侧向鼓起在窄环边缘压扁一圈三角面。
        if i in binding.skin and z > 0.:
            fade = _smooth((z - 2.1) / 1.45)
        else:
            start = 1. - .7 * _smooth((.85 - y) / .52) if i in binding.skin else 1.
            fade = _smooth((abs(z) - start) / (2.35 - start))
        if fade <= 0.:
            continue
        rear = _smooth((y - .35) / .85) * _smooth(y / .95)
        rear *= 1. - _smooth((-z - 1.55) / .9) * _smooth((abs(x) - .70) / .12)
        angle_above = math.degrees(math.atan2(y, abs(z))) - 9. + math.copysign(.6, z)
        arc = angle_above if angle_above >= 3.6 else max(0., angle_above + 3.6) ** 2 / 14.4
        turn = math.radians(math.copysign(pressure * arc * rear, z))
        if not turn and i not in body_offsets:
            continue
        # 远端只衰减接触位移。恢复原来的鼓起会让小腿穿过固定在侧边的扣饰。
        tail = _smooth((.5 * span - abs(z)) / (.082 * span))
        shift = complex(y, z) * complex(math.cos(turn) - 1., math.sin(turn)) * (r.radius * tail)
        old = body_offsets.get(i, (0., 0., 0.))
        result[i] = tuple((1. - fade) * v + fade * (shift.real * b + shift.imag * u)
                          for v, b, u in zip(old, r.back, r.up))
    return result
