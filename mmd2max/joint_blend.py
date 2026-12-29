"""在明确的皮肤、衣料关节上补少量双四元数混合，不改骨骼权重。"""
from __future__ import annotations

from collections import defaultdict
import math
from typing import TYPE_CHECKING

from . import semantic
from .coords import convert_vec
from .rigid_accessories import consistent_material, is_rigid_material

if TYPE_CHECKING:
    from .export_obj import Plan


# 匹配完整词，避免把“手环”“腿带”“外套扣”当成手、腿、外套。
_SKIN = set("肌 肌肤 皮肤 皮膚 身体 身體 素体 手 手指 手臂 腿 腿部 大腿 小腿 腕 足 脚 "
            "skin body hand hands finger fingers arm arms leg legs thigh thighs calf calves "
            "knee knees".split())
_CLOTH = set("袖 袖子 衣袖 外套 上衣 衣服 布 手套 手袋 裤 褲 裤子 褲子 长裤 長褲 袜 袜子 靴下 "
             "cloth fabric sleeve sleeves jacket coat shirt pants trousers glove gloves "
             "tights stockings socks".split())


def _material_factor(material) -> float:
    name, english = material.name, material.name_en
    if is_rigid_material(name, english):
        return 0.0
    # 两种名字中有无法解释的词或同时提及衣物和皮肤时，保留作者的变形。
    if consistent_material(name, english, _SKIN):
        return 1.0
    return 0.5 if consistent_material(name, english, _CLOTH) else 0.0


def _vertex_factors(plan):
    # faces 已用紧凑顶点序号，材质面段仍与 PMX 一致。共享点跨类别时保守跳过。
    result = [None] * len(plan.positions)
    start = 0
    for material in plan.model.materials:
        stop = start + material.index_count // 3
        if material.index_count < 0 or material.index_count % 3 or stop > len(plan.faces):
            return []
        factor = _material_factor(material)
        for i in range(start, stop):
            for v in plan.faces[i]:
                if not 0 <= v < len(result):
                    return []
                result[v] = factor if result[v] in (None, factor) else 0.0
        start = stop
    return result if start == len(plan.faces) else []


def _joint_pairs(plan):
    targets = {}
    for old, target in plan.biped_mapping.items():
        if target and old in plan.old_to_new:
            # 一对多的映射不能唯一定位转轴。
            targets[target] = None if target in targets else plan.old_to_new[old]
    links = semantic.biped_chain_pairs()
    # 肢段长度表不含掌指连接，在此补同侧掌骨到各指的第一节。
    links.extend((f"Bip001 {s} Hand", f"Bip001 {s} Finger{f}")
                 for s in ("L", "R") for f in semantic.BIPED_FINGERS.values())
    pairs = {}
    for parent, child in links:
        a, b = targets.get(parent), targets.get(child)
        if a is None or b is None or not (0 <= a < len(plan.heads) and 0 <= b < len(plan.heads)):
            continue
        name = child.split()[-1]
        finger = name.startswith("Finger")
        if not finger and name not in ("Calf", "Forearm", "Hand", "Foot"):
            continue
        length = math.dist(plan.heads[a], plan.heads[b])
        if math.isfinite(length) and length > 1e-8:
            # 指节短，关节相对半径较大。半径随模型缩放，中心在子骨根部。
            radius = length * (0.9 if finger else 0.45)
            peak = 0.42 if finger else 0.55
            pairs[min(a, b), max(a, b)] = (plan.heads[b], radius, peak)
    # 原作者可能用主捩代替近端骨与肘、腕混权。只借用同一关节的几何范围，
    # 骨号和权重不合并，副捩之间的旋转渐变也不覆盖。
    humanoid = set(targets.values())
    for old, twist in getattr(plan, "twists", {}).items():
        if twist.fraction != 1.0 or old not in plan.old_to_new:
            continue
        a, b = plan.old_to_new.get(twist.start), plan.old_to_new.get(twist.end)
        if a is None or b is None:
            continue
        segment = pairs.get((min(a, b), max(a, b)))
        if segment:
            twist_id = plan.old_to_new[old]
            pairs[min(twist_id, b), max(twist_id, b)] = segment
            humanoid.add(twist_id)
    return pairs, humanoid


def _smooth(t):
    t = max(0.0, min(t, 1.0))
    return t * t * (3.0 - 2.0 * t)


def _protect_uv_seams(plan, result):
    # 与 OBJ、weights.tsv 对齐。PMX 单精度的末位差异可能在写表时消失，
    # 同位同权的缝若只在一侧增加 DQ，弯曲时就会分开。不同骨号的饰件独立。
    def position(i):
        return tuple(round(v * plan.scale, 6) for v in plan.positions[i])

    positions = {position(i) for i in result}
    copies = defaultdict(list)
    for i, source in zip(plan.vert_remap, plan.model.vertices):
        if not 0 <= i < len(plan.positions) or source.deform_type in ("SDEF", "QDEF"):
            continue
        p = position(i)
        if p in positions:
            weights = tuple(sorted((b, w) for b, value in plan.deform[i]
                                   if (w := round(value, 6)) > 0.))
            copies[p, weights].append(i)
    for group in copies.values():
        if len(group) > 1 and len({result.get(i) for i in group}) > 1:
            for i in group:
                result.pop(i, None)


def joint_blend_weights(plan: Plan) -> dict[int, float]:
    """返回导出序号（从 0 起）到额外 DQ 权重的稀疏映射。

    仅在同侧相邻的两节 Biped 骨占比超过 90% 时增强。双骨等权处线性蒙皮
    收缩最明显，4ab 使其获得最大补偿，随单骨占优自然消退。源 SDEF/QDEF
    保留独立清单与 DQ=1，额外混合不参与膝铰链模式的选择。
    """
    pairs, humanoid = _joint_pairs(plan)
    if not pairs or len(plan.positions) != len(plan.deform):
        return {}
    factors = _vertex_factors(plan)
    result = {}
    for v, source in zip(plan.vert_remap, plan.model.vertices):
        if not 0 <= v < len(factors) or not factors[v] or source.deform_type in ("SDEF", "QDEF"):
            continue
        weights = plan.deform[v]
        if len(weights) < 2 or any(b not in humanoid for b, _ in weights):
            continue
        (i, a), (j, b) = sorted(weights, key=lambda p: -p[1])[:2]
        pair = pairs.get((min(i, j), max(i, j)))
        if not pair or not (0.0 < b <= a <= 1.0 and 0.90 < a + b <= 1.00001):
            continue
        center, radius, peak = pair
        d = math.dist(convert_vec(plan.positions[v], plan.scale), center)
        if not d < radius:
            continue
        fade = _smooth((a + b - 0.90) / 0.10) * _smooth(2.0 * (1.0 - d / radius))
        value = peak * factors[v] * (4.0 * a * b) * fade
        if value >= 0.01:
            result[v] = round(value, 6)
    if result:
        _protect_uv_seams(plan, result)
    return result
