"""脚尖自动分权前，区分独立的小腿网格和包含脚掌的网格。"""
from __future__ import annotations

from .coords import convert_vec
from .semantic import dropped_toe_ex_indices

_SIDES = ("Bip001 L ", "Bip001 R ")


def _roots(count, faces):
    """按导出顶点序号连通。共用坐标的鞋与皮肤不能焊接在一起。"""
    parent = list(range(count))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for a, b, c in faces:
        root = find(a)
        parent[find(b)] = root
        parent[find(c)] = root
    for i in range(count):
        parent[i] = find(i)
    return parent


def _ends_above_sole(ids, positions, scale, knee, ankle, ball):
    """仅认跨踝、至少到小腿中部、未达脚掌分界或鞋底的片。"""
    dx, dy = ball[0] - ankle[0], ball[1] - ankle[1]
    reach = dx * dx + dy * dy
    if not (reach > 0 and knee[2] > ankle[2] > ball[2]):
        return False
    # 膝、踝、趾支点都已转换为 Max 世界坐标。用相对跨度，允许平移、
    # 缩放和双脚分别朝外。触及前脚掌或踝趾高度下半段时优先保留鞋面。
    low_limit = (ankle[2] + ball[2]) * .5
    shin_middle = (knee[2] + ankle[2]) * .5
    crosses_ankle = reaches_shin = False
    for i in ids:
        x, y, z = convert_vec(positions[i], scale)
        along = (x - ankle[0]) * dx + (y - ankle[1]) * dy
        # 屈膝或大腿前侧也可能越过脚掌分界，只看踝部及以下的前伸。
        if not (z > low_limit and (z > ankle[2] or along < reach)):
            return False
        crosses_ankle |= z <= ankle[2]
        reaches_shin |= z >= shin_middle
    return crosses_ankle and reaches_shin


def toe_split_exclusions(model, faces, positions, deform, heads, biped_mapping,
                         old_to_new, scale, vert_remap=None, *, toe_ex=None):
    """返回脚尖自动分权应跳过的导出顶点，输入表均保持不变。

    deform 已归并 D 骨。足先 EX 可能已归到踝骨，所以还要用原 PMX 顶点和
    原骨号 toe_ex 识别鞋片。对已有 Toe0 的点保留作者分配，对包含足先 EX
    或 Toe0 的整片继续允许其余鞋面按原先的过渡带分权。
    """
    targets = {name: old_to_new[i] for i, name in (biped_mapping or {}).items()
               if name and i in old_to_new}
    if not any(side + "Foot" in targets and side + "Toe0" in targets for side in _SIDES):
        return set()
    # 一次扫描收集候选点。没有小腿蒙皮时无需遍历三角面。
    foot_ids, calf_ids, toe_ids = set(), set(), set()
    groups_by_role = {"Foot": foot_ids, "Calf": calf_ids, "Toe0": toe_ids}
    links = {targets[side + role]: ids for side in _SIDES
             for role, ids in groups_by_role.items() if side + role in targets}
    for i, row in enumerate(deform):
        for bone, w in row:
            if w > 0 and bone in links:
                links[bone].add(i)
    blocked = foot_ids & toe_ids
    if not foot_ids or not calf_ids or not faces or scale <= 0:
        return blocked

    roots = _roots(len(positions), faces)
    candidates = {roots[i] for i in foot_ids} & {roots[i] for i in calf_ids}
    candidates.difference_update(roots[i] for i in toe_ids)
    if not candidates:
        return blocked
    groups = {root: [] for root in candidates}
    # 任意一个顶点有源脚趾权重即保留整片的分权资格。未导出的顶点
    # remap 为 -1，不能用作下标，否则会错判最后一个连通片。
    source_toes = (dropped_toe_ex_indices(model, biped_mapping)
                   if toe_ex is None else set(toe_ex))
    source_toes.update(i for i, name in biped_mapping.items()
                       if name and name.endswith(" Toe0"))
    for old, vertex in enumerate(model.vertices):
        i = vert_remap[old] if vert_remap is not None else old
        if i < 0 or roots[i] not in groups:
            continue
        if any(b in source_toes and w > 0 for b, w in vertex.weights):
            del groups[roots[i]]
        else:
            groups[roots[i]].append(i)

    pelvis = {targets.get("Bip001 Pelvis")}
    # 保留全部骨骼时，左右大腿仍可能共同挂在未归并的「下半身」上。
    hips = [i for i, name in biped_mapping.items()
            if name in ("Bip001 L Thigh", "Bip001 R Thigh")]
    if len(hips) == 2:
        left, right = (model.bones[i].parent_index for i in hips)
        if left == right and left in old_to_new:
            pelvis.add(old_to_new[left])
    for side in _SIDES:
        thigh, calf, foot, toe = (targets.get(side + s)
                                  for s in ("Thigh", "Calf", "Foot", "Toe0"))
        if None in (calf, foot, toe):
            continue
        allowed = {thigh, calf, foot} | pelvis
        for ids in groups.values():
            active = {b for i in ids for b, w in deform[i] if w > 0}
            if not {foot, calf} <= active <= allowed:
                continue
            if _ends_above_sole(ids, positions, scale, heads[calf], heads[foot], heads[toe]):
                blocked.update(foot_ids.intersection(ids))
    return blocked
