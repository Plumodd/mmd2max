"""恢复 PMX 的膝辅助骨旋转继承。全部驱动索引使用最终的 Max 骨表行号。"""
from __future__ import annotations

from dataclasses import dataclass
import math
import re
import unicodedata


@dataclass(frozen=True)
class KneeDriver:
    thigh: int
    calf: int
    foot: int
    fraction: float


_KNEE = re.compile(
    r"(?:[左右lr]|left|right)?(?:ひざ|ヒザ|膝盖?|膝蓋|knee)"
    r"(?:補助|辅助|補正|修正|補|辅|helper|assist|correct(?:ion|ive)?)\d*(?:[左右lr])?"
)


def _name_matches(bone):
    return any(_KNEE.fullmatch(re.sub(r"[\s_.-]", "", unicodedata.normalize("NFKC", name).casefold()))
               for name in (bone.name, bone.name_en or ""))


def knee_drivers(model, mapping, old_to_new, redirects):
    """只接回同侧的旋转付与，不能把护膝、IK、位移约束或刚体控制器当成关节。"""
    targets = {}
    for old, name in mapping.items():
        if old in old_to_new:
            targets[name] = old if name not in targets else None
    pairs = {}
    for side in ("L", "R"):
        a, b, c = (targets.get(f"Bip001 {side} {k}") for k in ("Thigh", "Calf", "Foot"))
        if None not in (a, b, c):
            pairs[a, b] = c
    if not pairs:
        return {}
    result = {}
    for old, i in old_to_new.items():
        bone = model.bones[old]
        # 0x0100 旋转付与。排除 IK、局部付与、位移付与及外部親。
        if old in mapping or not bone.flags & 0x0100 or bone.flags & 0x22A0:
            continue
        a = redirects.get(bone.parent_index, bone.parent_index)
        b = redirects.get(bone.inherit_parent_index, bone.inherit_parent_index)
        c = pairs.get((a, b))
        if c is None or not (0 < bone.inherit_weight < 1) or not _name_matches(bone):
            continue
        pivot = model.bones[b].position
        span = min(math.dist(model.bones[j].position, pivot) for j in (a, c))
        if span < 1e-8 or math.dist(bone.position, pivot) > 0.05 * span:
            continue
        result[i] = KneeDriver(old_to_new[a], old_to_new[b], old_to_new[c], bone.inherit_weight)
    return result


def append_knee_columns(rows, drivers):
    """没有膝辅助骨的模型和既有装配脚本继续使用原有列布局。"""
    if not drivers:
        return
    rows[0] += "\tknee_target\tknee_fraction"
    for index in range(len(rows) - 1):
        d = drivers.get(index)
        rows[index + 1] += f"\t{d.calf}\t{d.fraction:.9g}" if d else "\t-1\t0"
