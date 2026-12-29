"""只修复主手捩和手掌之间的过陡蒙皮，不改前臂轴向捩骨分配。"""
from __future__ import annotations

import math
from typing import TYPE_CHECKING

from .skin_gradients import gradient_updates

if TYPE_CHECKING:
    from .export_obj import Plan


_SKIN = frozenset("肌 肌肤 皮肤 皮膚 身体 身體 素体 手 手部 腕 手腕 手臂 "
                  "skin body hand hands wrist wrists arm arms".split())


def wrist_weight_updates(plan: Plan) -> dict[int, list[tuple[int, float]]]:
    """返回需要替换的导出顶点权重。必须有唯一的同侧全量手捩，缺失时不推断。"""
    twists = getattr(plan, "twists", {})
    if not twists:
        return {}
    targets = {}
    for old, name in plan.biped_mapping.items():
        targets[name] = old if name not in targets else None
    segments, proximal = {}, {}
    for side in ("L", "R"):
        arm, hand = (targets.get(f"Bip001 {side} {s}") for s in ("Forearm", "Hand"))
        if arm not in plan.old_to_new or hand not in plan.old_to_new:
            continue
        chain = {old: t for old, t in twists.items() if (t.start, t.end) == (arm, hand)}
        main = [old for old, t in chain.items() if t.fraction == 1.0]
        if len(main) != 1 or main[0] not in plan.old_to_new:
            continue
        a, b, m = (plan.old_to_new[i] for i in (arm, hand, main[0]))
        if len({a, b, m}) != 3 or min(a, b, m) < 0 or max(a, b, m) >= len(plan.heads):
            continue
        elbow, pivot = plan.heads[a], plan.heads[b]
        length = math.dist(elbow, pivot)
        if not 1e-8 < length < math.inf:
            continue
        axis = tuple((x-y) / length for x, y in zip(pivot, elbow))
        segments[frozenset((m, b))] = b, pivot, axis, length
        proximal[b] = {plan.old_to_new[i] for i in chain if i in plan.old_to_new}
    return gradient_updates(plan, segments, _SKIN, wrist_twists=proximal)
