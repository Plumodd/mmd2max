"""在导出坐标（厘米）中确定非 Biped 骨的端点，不移动动画和蒙皮的旋转中心。"""
from __future__ import annotations

from collections import defaultdict
import math
import re

from mmd2max.coords import convert_vec
from mmd2max.semantic import _referenced_vertices


_MIN_SEGMENT = 0.05  # 与 build_bones 的重合点判断一致，单位 cm
_MARKER_LIMIT = 0.8
_FINGER_TIP = re.compile(r"指先|指尖|指端|(?:tip|end)(?:[._ -]?[lr])?$", re.I)


def _delta(a, b):
    return tuple(x - y for x, y in zip(a, b))


def _unit(v):
    length = math.hypot(*v)
    if math.isfinite(length) and length > 1e-8:
        return tuple(x / length for x in v)
    return None


def _at(head, axis, length):
    return tuple(h + length * a for h, a in zip(head, axis))


def _authored_tail(bone, head, scale, model, heads, remap):
    # PMX 的连接目标和相对偏移互斥。索引模式下 -1 表示没有尾点；
    # PMX 读取器在此时留下的 (0, 1, 0) 从未写进文件，不能当作向上 1 个单位。
    if 0 <= bone.tail_index < len(model.bones):
        target = remap.get(bone.tail_index)
        end = (heads[target] if target is not None else
               convert_vec(model.bones[bone.tail_index].position, scale))
    elif bone.flags & 1:
        return None
    else:
        end = _at(head, convert_vec(bone.tail_offset, scale), 1.0)
    return end if math.dist(head, end) >= _MIN_SEGMENT else None


def _incoming(i, parents, heads):
    # 同一关节可能兼有旋转控制和变形骨。越过重合的父级，找到前一段的切线。
    ancestor = parents[i]
    seen = {i}
    while 0 <= ancestor < len(heads) and ancestor not in seen:
        vector = _delta(heads[i], heads[ancestor])
        if math.hypot(*vector) >= _MIN_SEGMENT:
            return vector
        seen.add(ancestor)
        ancestor = parents[ancestor]
    return None


def _weighted_extent(points, incoming_axis, local_axis):
    """没有尾点的变形骨以主要受控区域为尺，孤立的飞点不能决定长度。"""
    if len(points) < 4:
        return None
    # 均值方向仅在受控点集中于关节一侧时可靠。环绕式装饰沿父链或作者轴。
    radii = sorted(math.hypot(*point) for point in points)
    cutoff = radii[3 * (len(radii) - 1) // 4]
    core = [p for p in points if math.hypot(*p) <= cutoff]
    center = tuple(math.fsum(v) / len(core) for v in zip(*core))
    axis = local_axis
    if axis is None and math.hypot(*center) > cutoff * 0.5:
        axis = _unit(center)
    axis = axis or incoming_axis
    if not axis:
        return None
    along = sorted(sum(x * d for x, d in zip(p, axis)) for p in points)
    length = along[3 * (len(along) - 1) // 4]
    if length >= _MIN_SEGMENT:
        return axis, length
    return None


def refine_accessory_tails(model, scale, kept, parents, heads, tails,
                           biped_mapping, *, managed=()) -> list[str]:
    """只原地更新 tails，其他数组保留原顺序和数值，返回导出日志。

    PMX 骨序号用于查作者声明和原始权重；父子链、向量计算使用压缩后的骨序号。
    managed 是由专项算法负责的原始骨索引（如捩骨）。指尖叶端仅在几乎无权重
    且不带刚体时缩短。主手指、Biped、皮肤权重均不变。
    """
    remap = {old: i for i, old in enumerate(kept)}
    targets = [(biped_mapping or {}).get(old, "") for old in kept]
    children = [[] for _ in kept]
    for i, p in enumerate(parents):
        if p >= 0:
            children[p].append(i)

    authored = {}
    markers = set()
    measure = set()
    physics = {rb.bone_index for rb in getattr(model, "rigid_bodies", ())}
    for i, old in enumerate(kept):
        if targets[i] or old in managed:
            continue
        bone = model.bones[old]
        authored[i] = _authored_tail(bone, heads[i], scale, model, heads, remap)
        if children[i]:
            continue
        if authored[i] is None:
            measure.add(old)
        p = parents[i]
        if (p >= 0 and "Finger" in (targets[p] or "") and old not in physics
                and any(_FINGER_TIP.search(name) for name in (bone.name, bone.name_en))):
            markers.add(old)

    # 只量 OBJ 中实际存在的顶点，每个顶点只计一次。游离顶点不应拉长附件或指尖。
    points = defaultdict(list)
    totals = defaultdict(float)
    if measure or markers:
        for vertex in _referenced_vertices(model):
            for old, weight in vertex.weights:
                if old in markers and weight > 0:
                    totals[old] += weight
                if old in measure and weight >= 0.25:
                    head = heads[remap[old]]
                    points[old].append(_delta(convert_vec(vertex.position, scale), head))

    changes = defaultdict(int)
    for i, endpoint in authored.items():
        old, head = kept[i], heads[i]
        reason = "作者指定"
        if endpoint is None:
            # 仅看当前骨架的直接子级，不能由文件中先出现的某个孙节点决定。
            links = [heads[j] for j in children[i]
                     if math.dist(head, heads[j]) >= _MIN_SEGMENT]
            if len(links) == 1:
                endpoint, reason = links[0], "接下一节"
            else:
                incoming = _incoming(i, parents, heads)
                tangent = _unit(incoming) if incoming else None
                local_x = getattr(model.bones[old], "local_x", None)
                # fixed_axis 是限制旋转的轴，不能拿来当骨长轴。
                local = _unit(convert_vec(local_x)) if local_x is not None else None
                if links:
                    # 将各子级投到最近的一节半径上再取中点，长支不会拉偏方向，
                    # 等长分叉的尾点也不会越过两侧子关节所在的平面。
                    axes = [_unit(_delta(h, head)) for h in links]
                    center = tuple(math.fsum(a) / len(axes) for a in zip(*axes))
                    bisector = _unit(center) if math.hypot(*center) > 0.1 else None
                    axis = local or bisector or tangent or (0.0, 0.0, 1.0)
                    length = min(math.dist(head, h) for h in links)
                    if not local:
                        length = (length * math.hypot(*center) if bisector
                                  else min(_MARKER_LIMIT, length * 0.2))
                    reason = "分叉"
                else:
                    extent = _weighted_extent(points.get(old, ()), tangent, local)
                    if extent:
                        axis, length = extent
                        reason = "蒙皮范围"
                    else:
                        axis = local or tangent or (0.0, 0.0, 1.0)
                        length = min(_MARKER_LIMIT, math.hypot(*incoming) * 0.2
                                     if incoming else _MARKER_LIMIT)
                        reason = "短尾"
                endpoint = _at(head, axis, max(_MIN_SEGMENT, length))
        if old in markers and totals[old] < 0.01:
            segment = math.dist(head, heads[parents[i]])
            limit = max(_MIN_SEGMENT, min(_MARKER_LIMIT, segment * 0.2))
            if math.dist(endpoint, head) > limit:
                endpoint = _at(head, _unit(_delta(endpoint, head)), limit)
                reason = "指先"
        if math.dist(tails[i], endpoint) > 1e-6:
            tails[i] = endpoint
            changes[reason] += 1
    if not changes:
        return []
    return ["  附属骨端点调整：" + "、".join(
        f"{key} {count} 根" for key, count in changes.items())]
