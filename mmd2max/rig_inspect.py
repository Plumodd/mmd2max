"""骨架预览用几何查询，索引和方向均取自导出计划。"""
from __future__ import annotations

import math

from .coords import convert_vec


def hit_bones(segments, x, y, radius=7.0):
    """按到有限线段的距离返回屏幕中可选的骨骼，支持正视图中重叠的关节。"""
    hits = []
    for index, x0, y0, x1, y1 in segments:
        dx, dy = x1 - x0, y1 - y0
        span = dx * dx + dy * dy
        t = ((x - x0) * dx + (y - y0) * dy) / span if span else 0.0
        t = max(0.0, min(1.0, t))
        distance = math.hypot(x - x0 - t * dx, y - y0 - t * dy)
        if distance <= radius:
            hits.append((distance, abs(t - .5), index))
    return [index for _, _, index in sorted(hits)]


def inspect_bone(plan, index, limit=3000):
    """按 Max 可读的六位精度统计影响。仅抽稀绘制点，数量不抽稀。"""
    old = plan.kept[index]
    target = plan.biped_mapping.get(old)
    if target:
        kind = "Biped"
    elif index in plan.knee_drivers:
        kind = f"膝辅助骨 {plan.knee_drivers[index].fraction:.0%}"
    elif old in plan.twists:
        kind = "自动扭转"
    elif not plan.skin_flag[index] and index not in plan.parents:
        kind = "无权重末端"
    else:
        kind = "附属骨"
    parent = plan.max_parent_col[index]
    if parent < 0:
        parent = plan.parents[index]
    parent_name = (plan.biped_mapping.get(plan.kept[parent]) or plan.bone_names[parent]
                   if parent >= 0 else "根节点")
    head, tail = plan.heads[index], plan.tails[index]
    points = []
    if plan.skin_flag[index]:
        for pos, row in zip(plan.positions, plan.deform):
            for bone, w in row:
                if index == bone and round(w, 6) > 0:
                    points.append((convert_vec(pos, plan.scale), w))
                    break
    label = plan.bone_names[index]
    if target and target != label:
        label += "  →  " + target
    step = max(1, math.ceil(len(points) / limit))
    return dict(name=label, kind=kind, parent=parent_name, head=head, tail=tail,
                length=math.dist(head, tail), count=len(points), points=points[::step])


def weight_color(weight):
    """冷蓝到金黄再到橙红，避免中间权重与深色网格混在一起。"""
    t = min(1.0, max(0.0, weight)) * 2
    stops = ((72, 146, 232), (255, 218, 84), (255, 87, 46))
    i = 0 if t < 1.0 else 1
    return "#" + "".join(f"{round(a + (b - a) * (t - i)):02x}"
                         for a, b in zip(stops[i], stops[i + 1]))
