"""保留参与蒙皮的手臂捩骨，把 PMX 旋转继承转换成 Biped 段上的分量。

PMX 主捩常在肘或腕的父链上，副捩则通过“旋转付与”引用主捩。
Max 里两者都应是 Biped 肢段的旁支，不能让驱动器和被驱动骨互为父子。
直到写表这一刻才把原 PMX 序号换成导出序号。
"""
from __future__ import annotations

from dataclasses import dataclass
import math
import re

from . import semantic
from .coords import max_delta


@dataclass(frozen=True)
class Twist:
    start: int
    end: int
    fraction: float
    axis: tuple[float, float, float] | None = None


_SIDE = r"(?:左|右|left|right|l|r)?"
_TWIST = re.compile(
    _SIDE + r"(?:(腕[捩捻]|上臂扭转|(?:upper)?armtwist)|"
    r"(手[捩捻]|前臂扭转|(?:wrist|hand|lowerarm|forearm)twist))"
    r"(?:[り转])?(\d*)" + _SIDE + r"(\d*)"
)


def _arm_part(bone, names, defs):
    """名称只用于判定类型，左右侧始终由已经校正过的 Biped 层级决定。"""
    if semantic._is_ik(bone) or (bone.flags & 0x0300) == 0x0200:  # IK 或仅继承位移
        return None
    sid = semantic._bone_sid(bone, names)
    if sid is not None:
        if defs[sid].get("role") in ("control", "morph"):
            return None
        if sid.startswith(("ARM_TWIST_", "HAND_TWIST_")):
            return ("UpperArm" if sid.startswith("ARM_") else "Forearm"), False
        # 已明确属于其他关节的候选即使没抢到 Biped 节点，也不能改作捩骨。
        return None
    for name in (bone.name, bone.name_en):
        match = _TWIST.fullmatch(semantic._name_key(name))
        if match:
            return ("UpperArm" if match[1] else "Forearm"), bool(match[3] or match[4])
    return None


def _projection(head, start, end):
    axis = tuple(b - a for a, b in zip(start, end))
    length2 = sum(d * d for d in axis)
    if length2 < 1e-16:
        return None
    return sum((p - a) * d for p, a, d in zip(head, start, axis)) / length2


def twist_plan(model, biped_mapping, deform) -> dict[int, Twist]:
    """找出有正权重的主捩、副捩和它们引用的同段捩骨。输入为紧凑化后的顶点权重。"""
    bones = model.bones
    by_target = {}
    for old, name in biped_mapping.items():
        # 同名重复映射时，不能把一个角色的轴向驱动接到另一条链上。
        by_target[name] = old if name not in by_target else None
    segments = {}
    for src, dst in semantic.biped_chain_pairs():
        part = src.rsplit(" ", 1)[-1]
        start, end = by_target.get(src), by_target.get(dst)
        if part in ("UpperArm", "Forearm") and start is not None and end is not None:
            segments[start] = (end, part)
    if not segments:
        return {}

    # 配置显式指定 control/morph 时，即使名字形似捩骨也尊重覆盖。
    defs = semantic.load_config_definitions()
    names = semantic._name_to_sid(defs)

    parts = {}
    for old, bone in enumerate(bones):
        if not biped_mapping.get(old):
            part = _arm_part(bone, names, defs)
            if part:
                parts[old] = part
    if not parts:
        return {}

    # 只让捩骨跨过同一肢段的捩骨，不能跨过肩、衣物控制器或手指。
    candidates = {}
    for old, (part, numbered) in parts.items():
        start = bones[old].parent_index
        seen = {old}
        while start in parts and start not in seen and parts[start][0] == part:
            seen.add(start)
            start = bones[start].parent_index
        if start not in segments or segments[start][1] != part:
            continue
        end = segments[start][0]
        along = _projection(bones[old].position, bones[start].position, bones[end].position)
        if along is None or not -0.01 <= along <= 1.01:
            continue
        # 仅旧式、无旋转付与的编号骨才用位置估算。标准 PMX 的主捩在段中也仍为 100%。
        candidates[old] = (start, end, min(1.0, along) if numbered else 1.0)

    def resolve(old):
        # 旋转付与可多级串联。沿旋转引用而非普通 parent 取每一层的比例。
        start, end, _ = candidates[old]
        node, ratio, path = old, 1.0, set()
        while node in candidates and node not in path and candidates[node][:2] == (start, end):
            path.add(node)
            bone = bones[node]
            if not bone.flags & 0x0100:
                ratio *= candidates[node][2]
                if not 0.0 < ratio <= 1.0:
                    break
                axis = max_delta(bone.fixed_axis) if bone.fixed_axis else None
                return Twist(start, end, ratio, axis), path
            if not 0.0 < bone.inherit_weight <= 1.0:
                break
            ratio *= bone.inherit_weight
            node = bone.inherit_parent_index
        # 跨臂、反向抵消、无效引用或循环都不足以推出确定的同段扭转。
        return None

    pending = {i for weights in deform for i, weight in weights
               if weight > 0.0 and i in candidates}
    result, seen = {}, set()
    while pending:
        old = pending.pop()
        if old in seen:
            continue
        seen.add(old)
        resolved = resolve(old)
        if not resolved:
            continue
        result[old], sources = resolved
        pending.update(sources - seen)
        parent = bones[old].parent_index
        if parent in candidates and candidates[parent][:2] == candidates[old][:2]:
            pending.add(parent)
    return result


def apply_twist_geometry(twists, old_to_new, parents, heads, tails, max_parent_col=None):
    """把捩骨挂到所属 Biped 段，保留作者的枢轴，骨尾沿臂轴且不遮住下一根。"""
    groups = {}
    for old, twist in twists.items():
        i = old_to_new[old]
        start, end = old_to_new[twist.start], old_to_new[twist.end]
        parents[i] = start
        if max_parent_col is not None:
            max_parent_col[i] = -1
        if parents[end] == i:
            parents[end] = start
        groups.setdefault((start, end), []).append((i, twist))

    for (start, end), group in groups.items():
        a, b = heads[start], heads[end]
        length = math.dist(a, b)
        if length < 1e-8:
            continue
        axis = tuple((y - x) / length for x, y in zip(a, b))
        along = {i: _projection(heads[i], a, b) for i, _ in group}
        for i, twist in group:
            direction = axis
            if twist.axis:
                magnitude = math.hypot(*twist.axis)
                dot = sum(x * y for x, y in zip(twist.axis, axis))
                if magnitude > 1e-8 and abs(dot) > 0.95 * magnitude:
                    direction = tuple(x / math.copysign(magnitude, dot) for x in twist.axis)
            # 主捩与某根副捩可能非常近，按相邻枢轴的轴向间距截短显示骨。
            gap = min((t - along[i] for t in (*along.values(), 1.0)
                       if t > along[i] + 1e-5), default=0.1)
            size = length * min(0.15, 0.8 * gap)
            tails[i] = tuple(p + size * d for p, d in zip(heads[i], direction))


def append_twist_columns(bones_lines, twists, old_to_new):
    """在 bones.tsv 原有列后追加远端骨序号和累计旋转比例，无捩骨时沿用旧表。"""
    if not twists:
        return
    data = {old_to_new[old]: (old_to_new[twist.end], twist.fraction)
            for old, twist in twists.items()}
    bones_lines[0] += "\ttwist_target\ttwist_fraction"
    for row in range(1, len(bones_lines)):
        target, fraction = data.get(row - 1, (-1, 0.0))
        bones_lines[row] += f"\t{target}\t{fraction:.9g}"
