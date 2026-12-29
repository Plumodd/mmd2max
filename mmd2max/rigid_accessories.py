"""对闭合小五金按连通件绑定。只替换蒙皮权重，保留网格、UV 缝和顶点序号。"""
from __future__ import annotations

import math
import re
import string
import unicodedata
from collections import Counter, defaultdict


# 完整匹配，避免把 spring、earring ribbon、带扣外套等整片材质当成金属。
_HARD = frozenset("""
手环 手環 手镯 手鐲 腕輪 腕环 腕環 戒指 指輪 耳环 耳環 耳钉 耳釘 耳飾り
金属扣 金屬扣 金属链 金屬鏈 金属环 金屬環 皮带扣 皮帶扣 纽扣 鈕扣 外套扣
ブレスレット バングル ピアス イヤリング バックル ボタン
bracelet bracelets bangle bangles wristbangle ring rings fingerring
earring earrings studearring buckle beltbuckle button buttons metalchain
chainlink metalclasp metalbutton
""".split())


_NEUTRAL = frozenset("material mat mtl mmdmat part submesh 材质 材質 部件".split())


def consistent_material(name, name_en, allowed):
    """至少一个名称明确命中。空名、工具自动编号可忽略，矛盾或混合材质保留原绑定。"""
    matched = False
    for raw in (name, name_en):
        label = unicodedata.normalize("NFKC", raw or "").casefold().strip()
        label = label.strip("左右").rstrip("_.- " + string.digits)
        tokens = re.split(r"[_.\s-]+", label)
        for end in (0, -1):
            if tokens and tokens[end] in ("left", "right", "l", "r"):
                tokens.pop(end)
        key = "".join(tokens).rstrip(string.digits)
        if not key or key in _NEUTRAL:
            continue
        if key not in allowed:
            return False
        matched = True
    return matched


def is_rigid_material(name: str, name_en: str = "") -> bool:
    """识别明确的小五金名称，允许左右标记和导出工具附加的数字后缀。"""
    return consistent_material(name, name_en, _HARD)


def shared_material_sites(spans, faces, positions):
    """只索引候选件的位置。其余面段总共查一次，避免逐件重扫整张网格。"""
    owners = {}
    shared = set()
    for start, _, _, ids in spans:
        for i in ids:
            p = positions[i]
            if owners.setdefault(p, start) != start:
                shared.add(p)
    prev = 0
    for start, end, _, _ in spans + [(len(faces), len(faces), "", ())]:
        others = {i for tri in faces[prev:start] for i in tri}
        shared.update(positions[i] for i in others if positions[i] in owners)
        prev = end
    return shared


def single_fan(opposite_edges, *, closed):
    """顶点周围的三角面必须通过共边相邻。两个只碰到一点的面扇不能跨缝传权。"""
    # 取每个三角形中与待测顶点相对的边。它们在闭合表面上应连成一个环，
    # 开口袖筒边缘也允许连成一条链。重叠面、分叉和多个独立环均跳过。
    rim = defaultdict(list)
    for a, b in opposite_edges:
        if a == b or len(rim[a]) >= 2 or len(rim[b]) >= 2 or b in rim[a]:
            return False
        rim[a].append(b)
        rim[b].append(a)
    if not rim or (closed and any(len(neighbors) != 2 for neighbors in rim.values())):
        return False
    todo = [next(iter(rim))]
    while todo:
        current = todo.pop()
        todo.extend(rim.pop(current, ()))
    return not rim


def _protected_vertices(model, remap):
    if model is None:
        return set()
    old = {i for i, v in enumerate(model.vertices) if v.deform_type in ("SDEF", "QDEF")}
    for morph in model.morphs:
        if morph.morph_type == 1:
            old.update(i for i, _ in morph.items)
    if remap is None:
        return old
    return {remap[i] for i in old if 0 <= i < len(remap) and remap[i] >= 0}


def _islands(faces, positions, deform, indices):
    """用精确同位的 UV 缝复原拓扑，不对空间邻近的独立零件做焊接。"""
    # 常用零件有上万个三角面。只按顶点算一次等位关系，遍历边时用整数键。
    by_position = {}
    representative = {}
    copies = defaultdict(list)
    invalid = set()
    for i in indices:
        key = by_position.setdefault(positions[i], i)
        representative[i] = key
        copies[key].append(i)
        # 同位点若有不同的蒙皮，可能是作者刻意拆分的两层，不将其拉到同一根骨上。
        if i != key and sorted(deform[i]) != sorted(deform[key]):
            invalid.add(key)
    adjacency = defaultdict(set)
    fans = defaultdict(list)
    areas = Counter()
    for i, j, k in faces:
        a, b, c = positions[i], positions[j], positions[k]
        u, v, w = representative[i], representative[j], representative[k]
        ax, ay, az = b[0] - a[0], b[1] - a[1], b[2] - a[2]
        bx, by, bz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
        double_area = math.hypot(ay*bz - az*by, az*bx - ax*bz, ax*by - ay*bx)
        if not (0 < double_area < math.inf):
            invalid.update((u, v, w))
        for p, q, r in ((u, v, w), (v, w, u), (w, u, v)):
            adjacency[p].add(q)
            adjacency[q].add(p)
            fans[p].append((q, r))
        areas[i] += double_area
        areas[j] += double_area
        areas[k] += double_area
    invalid.update(p for p, rim in fans.items() if not single_fan(rim, closed=True))
    unseen = set(copies)
    while unseen:
        seed = unseen.pop()
        component = [seed]
        for site in component:
            for other in adjacency[site]:
                if other in unseen:
                    component.append(other)
                    unseen.remove(other)
        if len(component) >= 4 and invalid.isdisjoint(component):
            yield [positions[p] for p in component], {i: areas[i] for p in component for i in copies[p]}


def _dominant_bone(area, deform):
    # 面积投票，降低局部细分和 UV 断点对代表权重的影响。只处理岛内有明显
    # 梯度的件，作者已给整件相同跟随比例时，保留这个选择。
    sums = Counter()
    for i, a in area.items():
        for bone, weight in deform[i]:
            sums[bone] += weight * a
    if not sums:
        return None
    bone, total = sums.most_common(1)[0]
    if total < .75 * sum(area.values()):
        return None
    samples = [dict(deform[i]).get(bone, 0.0) for i in area]
    if min(samples) < .35 or max(samples) - min(samples) < .10:
        return None
    if sum(w >= .5 for w in samples) < .85 * len(samples):
        return None
    return bone


def rigidify_accessories(materials, faces, positions, deform, scale, *,
                         model=None, vert_remap=None):
    """小型独立饰件逐件使用单一主骨，避免屈腕时混合矩阵把珠子压扁。

    仅在原有绑定给出一致主导骨时才处理。任何共享材质边界、主动变形、
    开放面、较大组件或证据不明确的岛都沿用输入；不向邻近皮肤传播。
    """
    if (not positions or len(positions) != len(deform)
            or not math.isfinite(scale) or scale <= 0):
        return deform, []
    spans = []
    offset = 0
    for mat in materials:
        if mat.index_count < 0 or mat.index_count % 3:
            return deform, []
        end = offset + mat.index_count // 3
        if end > offset and is_rigid_material(mat.name, mat.name_en):
            ids = {i for tri in faces[offset:end] for i in tri}
            spans.append((offset, end, mat.name or mat.name_en, ids))
        offset = end
    if not spans or offset != len(faces):
        return deform, []

    # 同位置跨材质时无法分辨铆接部位与 UV 缝，整件跳过。PMX 的竖轴是 Y。
    shared = shared_material_sites(spans, faces, positions)
    protected = _protected_vertices(model, vert_remap)
    height = (max(v[1] for v in positions) - min(v[1] for v in positions)) * scale
    max_cm = min(4.0, height * .025)
    output = None
    notes = []
    for start, end, name, ids in spans:
        parts = count = 0
        for xyz, area in _islands(faces[start:end], positions, deform, ids):
            if not shared.isdisjoint(xyz) or not protected.isdisjoint(area):
                continue
            extent = [max(axis) - min(axis) for axis in zip(*xyz)]
            if math.hypot(*extent) * scale > max_cm:
                continue
            bone = _dominant_bone(area, deform)
            if bone is None:
                continue
            if output is None:
                output = list(deform)
            for i in area:
                output[i] = [(bone, 1.0)]
            count += len(area)
            parts += 1
        if parts:
            notes.append(f"  刚性小饰件「{name}」：{parts} 件，{count} 个顶点按件跟随主骨")
    return (output if output is not None else deform), notes
