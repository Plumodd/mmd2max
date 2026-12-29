"""通过同侧髋、膝、踝定位双骨皮肤过渡。"""
from __future__ import annotations

import math
from typing import TYPE_CHECKING

from .skin_gradients import gradient_updates

if TYPE_CHECKING:
    from .export_obj import Plan


_SKIN = frozenset("腿 腿部 小腿 大腿 脚 足 肌 肌肤 皮肤 皮膚 身体 身體 素体 "
                  "skin body leg legs thigh thighs calf calves knee knees".split())


def _segments(plan):
    ids = {}
    for old, name in plan.biped_mapping.items():
        if old in plan.old_to_new:
            ids[name] = plan.old_to_new[old] if name not in ids else None
    segments = {}
    for side in ("L", "R"):
        t, c, f = (ids.get(f"Bip001 {side} {s}") for s in ("Thigh", "Calf", "Foot"))
        if any(i is None or not 0 <= i < len(plan.heads) for i in (t, c, f)):
            continue
        hip, knee, ankle = [plan.heads[i] for i in (t, c, f)]
        span = math.dist(hip, ankle)
        a, b = math.dist(hip, knee), math.dist(knee, ankle)
        # 异常比例、折膝初始姿势无法可靠估算截面，保留原值。
        if not (min(a, b) > 1e-8 and min(a, b) > max(a, b) * 0.5
                and span > 0.97 * (a + b)):
            continue
        axis = tuple((u - v) / span for u, v in zip(ankle, hip))
        segments[frozenset((t, c))] = c, knee, axis, min(a, b)
    return segments


def knee_weight_updates(plan: Plan) -> dict[int, list[tuple[int, float]]]:
    """按导出顶点号返回需替换的权重行。不修改输入，在计算 DQ 之前应用。"""
    return gradient_updates(plan, _segments(plan), _SKIN)
