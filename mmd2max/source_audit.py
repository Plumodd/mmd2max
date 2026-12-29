"""只读检查原 PMX。所有编号从 0 开始，保留源文件索引，不使用 Max 导出序号。"""
from __future__ import annotations

from collections import defaultdict
import math
import re
import unicodedata

from . import semantic
from .pmx import PMXModel

_MIN_SIDE_WEIGHT = .01
# BDEF2 可能由 1 - float32(.99) 得出另一侧的权重。
_WEIGHT_EPS = 1.e-7
_IK_ISSUES = {
    "invalid_target": "无效目标",
    "nonpositive_iterations": "迭代次数为 {iterations}",
    "nonpositive_angle_limit": "角度上限为 {angle_limit:g} 弧度",
    "empty_links": "空链",
    "duplicate_links": "链节重复",
    "invalid_link": "无效链节",
    "link_outside_target_ancestry": "链节 {outside} 不在目标父链上",
    "invalid_limits": "链节角度限制缺失或含非有限值",
}


def _grant(flags, source, weight):
    """只预演标志变化。清除最后一个付与标志后，PMX 不再存来源及系数。"""
    enabled = bool(flags & 0x0300)
    return dict(flags=flags, rotation=bool(flags & 0x0100), translation=bool(flags & 0x0200),
                source_index=source if enabled else -1, weight=weight if enabled else 0.0)


def _inheritance(bones):
    direct, edges = [], {}
    for index, bone in enumerate(bones):
        flags, source, weight = bone.flags, bone.inherit_parent_index, bone.inherit_weight
        if not flags & 0x0300 or not 0 <= source < len(bones):
            continue
        if index == source:
            direct.append(dict(index=index, name=bone.name, **_grant(flags, source, weight),
                               options={
                                   "remove_translation": _grant(flags & ~0x0200, source, weight),
                                   "remove_self_inheritance": _grant(flags & ~0x0300, source, weight),
                               }))
        elif weight:
            edges[index] = source

    # 只查有非零系数的付与链，不把父子、显示尾、IK、外部亲键混入同一张依赖图。
    done, cycles = set(), []
    for start in edges:
        index, path = start, {}
        while index in edges and index not in done and index not in path:
            path[index] = len(path)
            index = edges[index]
        if index in path:
            cycles.append(list(path)[path[index]:])
        done.update(path)
    return direct, cycles


def _joint_names(joints):
    named = defaultdict(list)
    for index, joint in enumerate(joints):
        if joint.name.strip():
            named[joint.name].append(dict(index=index, rigid_a=joint.rigid_a, rigid_b=joint.rigid_b))
    return [dict(name=name, members=items,
                 distinct_pairs=len({(j["rigid_a"], j["rigid_b"]) for j in items}))
            for name, items in named.items() if len(items) > 1]


def _ik_chains(bones):
    result = []
    for index, bone in enumerate(bones):
        if not bone.flags & 0x0020:
            continue
        target = bone.ik_target_index
        valid = 0 <= target < len(bones)
        issues, ancestors = [], set()
        if not valid or target == index:
            issues.append("invalid_target")
        else:
            parent = bones[target].parent_index
            while 0 <= parent < len(bones) and parent not in ancestors:
                ancestors.add(parent)
                parent = bones[parent].parent_index
        if bone.ik_iterations <= 0:
            issues.append("nonpositive_iterations")
        if bone.ik_angle_limit <= 0:
            issues.append("nonpositive_angle_limit")
        # None 表示旧解析器未保留链接，不能推断源文件存了一条空链。
        links = getattr(bone, "ik_links", None)
        limits = getattr(bone, "ik_limits", None)
        if limits is not None:
            if ((links is not None and len(links) != len(limits))
                    or any(not math.isfinite(v) for limit in limits if limit
                           for vector in limit for v in vector)):
                issues.append("invalid_limits")
                limits = None
            else:
                limits = [[list(v) for v in limit] if limit else None for limit in limits]
        outside = []
        if links is not None:
            if not links:
                issues.append("empty_links")
            if len(links) != len(set(links)):
                issues.append("duplicate_links")
            if any(i in (index, target) or not 0 <= i < len(bones) for i in links):
                issues.append("invalid_link")
            if valid and target != index:
                outside = [i for i in links if 0 <= i < len(bones) and i not in ancestors]
                if outside:
                    issues.append("link_outside_target_ancestry")
        result.append(dict(index=index, name=bone.name, target_index=target,
                           target_name=bones[target].name if valid else None,
                           iterations=bone.ik_iterations, angle_limit=bone.ik_angle_limit,
                           links=list(links) if links is not None else None,
                           limits=limits, nonancestor_links=outside, issues=issues))
    return result


def _grant_usage(model, watched, live, ik):
    """给所有自付与骨建一次反向索引，避免每根骨都重扫整份场景。"""
    if not watched:
        return {}
    result = {}
    by_vertex = defaultdict(list)
    for index, weighted in watched.items():
        bound = weighted.keys() & live
        for vi in bound:
            by_vertex[vi].append(index)
        result[index] = dict(weighted_vertices=len(weighted), mesh_vertices=len(bound),
                             mesh_weight_sum=sum(weighted[vi] for vi in bound),
                             materials=[], children=[], grant_users=[], rigid_bodies=[],
                             joints=[], bone_morphs=[], ik_targets=[], ik_links=[])
    first = 0
    for mi, mat in enumerate(model.materials if by_vertex else ()):
        end = first + mat.index_count // 3
        counts = defaultdict(int)
        for vi in {v for fi in range(first, end) for v in model.faces[fi] if v in by_vertex}:
            for index in by_vertex[vi]:
                counts[index] += 1
        for index, count in counts.items():
            result[index]["materials"].append(dict(index=mi, name=mat.name, vertices=count))
        first = end
    for i, bone in enumerate(model.bones):
        if bone.parent_index in result:
            result[bone.parent_index]["children"].append(i)
        if (bone.flags & 0x0300 and i != bone.inherit_parent_index
                and bone.inherit_parent_index in result):
            result[bone.inherit_parent_index]["grant_users"].append(i)
    bodies = {}
    for i, rb in enumerate(model.rigid_bodies):
        if rb.bone_index in result:
            bodies[i] = rb.bone_index
            result[rb.bone_index]["rigid_bodies"].append(
                dict(index=i, name=rb.name, physics_mode=rb.physics_mode))
    for i, joint in enumerate(model.joints):
        for index in {bodies.get(joint.rigid_a), bodies.get(joint.rigid_b)} - {None}:
            result[index]["joints"].append(i)
    for mi, morph in enumerate(model.morphs):
        if morph.morph_type == 2:
            for target, offset, rotation in morph.items:
                if target in result:
                    # q 与 -q 表示同一次旋转，单位四元数的 xyz 均为 0。
                    active = any(abs(v) > 1e-8 for v in (*offset, *rotation[:3]))
                    result[target]["bone_morphs"].append(
                        dict(index=mi, name=morph.name, translation=list(offset),
                             rotation=list(rotation), nonzero=active))
    for row in ik:
        if row["target_index"] in result:
            result[row["target_index"]]["ik_targets"].append(row["index"])
        for index in set(row["links"] or ()) & result.keys():
            result[index]["ik_links"].append(row["index"])
    return result


def _limbs(bones):
    """只认明确的肢体骨；衣物、头发等 L/R 标签及 IK 控制不表示皮肤侧别。"""
    names = semantic._name_to_sid(semantic.DEFINITIONS)
    regions, paired = {}, defaultdict(dict)
    for index, bone in enumerate(bones):
        if bone.flags & 0x0020:
            continue
        label = unicodedata.normalize("NFKC", bone.name).strip()
        # 保留 D/EX/辅助标记用于精确配对，避免把偏移的辅助骨与另一边的主骨配对。
        base = re.sub(r"^([左右](?:足首|ひざ|足))D$", r"\1", label)
        base = re.sub(r"^([左右])足先EX$", r"\1つま先", base)
        base = re.sub(r"^([左右](?:ひざ|ひじ))補助$", r"\1", base)
        base = re.sub(r"^([左右](?:腕捩|手捩))[1-3]$", r"\1", base)
        sid = names.get(base)
        if not sid or not sid.endswith(("_L", "_R")):
            continue
        role, side = sid.rsplit("_", 1)
        region = {"SHOULDER": "shoulder", "LEG_UPPER": "thigh", "LEG_LOWER": "lower_leg",
                  "FOOT": "lower_leg", "TOE": "lower_leg"}.get(role, "arm")
        regions[index] = region, side
        if region == "lower_leg" and label.startswith(("左", "右")):
            paired[label[1:]][side] = index

    # 用骨对自己的位置判定中分面，模型镜像或偏离原点均不影响。跨面本身不是串权。
    planes = {}
    for pair in paired.values():
        if len(pair) == 2:
            left, right = pair["L"], pair["R"]
            a, b = bones[left].position[0], bones[right].position[0]
            if a != b:
                planes[left], planes[right] = ((a + b) / 2, a - b), ((a + b) / 2, b - a)
    return regions, planes


def _side_weights(model, live, watched):
    regions, planes = _limbs(model.bones)
    mixed = dict(shoulder=0, thigh=0, arm=0, lower_leg=0)
    evaluated = distal = 0
    candidates, crossing = set(), set()
    lower_side = bytearray(len(model.vertices))
    for vi, vertex in enumerate(model.vertices):
        weights = {}
        for index, weight in vertex.weights:
            if weight <= 0:
                continue
            if index in watched:
                watched[index][vi] = watched[index].get(vi, 0.) + weight
            if vi not in live or index not in regions:
                continue
            key = regions[index]
            weights[key] = weights.get(key, 0.) + weight
            if key[0] == "lower_leg":
                if weights[key] + _WEIGHT_EPS >= _MIN_SIDE_WEIGHT:
                    lower_side[vi] |= 1 if key[1] == "L" else 2
                if index in planes:
                    center, span = planes[index]
                    if (vertex.position[0] - center) / span < -1e-4:
                        crossing.add(vi)
        evaluated += bool(weights)
        if len(weights) < 2:
            continue
        for region in mixed:
            if (region, "L") in weights and (region, "R") in weights:
                mixed[region] += 1
        # 肩线和大腿根常有跨侧过渡。仅一侧延伸到更远肢段时才进入复核清单。
        score = max(min(weights.get((far, side), 0.),
                        weights.get((far, other), 0.) + weights.get((near, other), 0.))
                    for far, near in (("arm", "shoulder"), ("lower_leg", "thigh"))
                    for side, other in (("L", "R"), ("R", "L")))
        if score:
            distal += 1
        if score + _WEIGHT_EPS >= _MIN_SIDE_WEIGHT:
            candidates.add(vi)

    # 整片鞋、裙边可以越过中心线。只有单侧顶点被至少三个对侧邻点包围才提示。
    # 已标为混合的顶点不重复计数。
    neighbors = {vi: set() for vi in crossing - candidates if lower_side[vi] in (1, 2)}
    if neighbors:
        for face in model.faces:
            for vi in face:
                if vi in neighbors:
                    neighbors[vi].update(face)
    isolated = []
    for vi, adjacent in neighbors.items():
        adjacent.discard(vi)
        if len(adjacent) >= 3 and all(lower_side[n] == 3 - lower_side[vi] for n in adjacent):
            isolated.append(vi)
    return dict(recognized_bones=len(regions), weighted_limb_vertices=evaluated,
                lower_leg_pairs=len(planes) // 2,
                mixed_vertices=mixed, mixed_distal_vertices=distal,
                mixed_candidates=len(candidates), mixed_examples=sorted(candidates)[:12],
                minimum_mixed_weight=_MIN_SIDE_WEIGHT,
                lower_leg_across_midline=len(crossing), isolated_opposite=len(isolated),
                isolated_examples=sorted(isolated)[:12])


def audit_source(model: PMXModel) -> dict:
    """返回可直接写 JSON 的诊断结果。只读，不推断或改写作者的设计意图。"""
    direct, cycles = _inheritance(model.bones)
    duplicates = _joint_names(model.joints)
    ik = _ik_chains(model.bones)
    live = {i for face in model.faces for i in face}
    if not model.faces:
        live = set(range(len(model.vertices)))
    watched = {row["index"]: {} for row in direct}
    sides = _side_weights(model, live, watched)
    usage = _grant_usage(model, watched, live, ik)
    warnings = []
    for row in direct:
        index = row["index"]
        row["usage"] = usage[index]
        channels = "、".join(label for key, label in (("rotation", "旋转"), ("translation", "移动"))
                            if row[key])
        warnings.append(f"源 PMX 骨骼 #{index}「{row['name']}」的{channels}付与指向自身，"
                        f"系数 {row['weight']:g}，影响 {row['usage']['mesh_vertices']} 个网格顶点。")
    if cycles:
        warnings.append(f"源 PMX 有 {len(cycles)} 条多骨付与环，需核对依赖关系。")
    if duplicates:
        warnings.append(f"源 PMX 有 {len(duplicates)} 组关节重名，需按索引和刚体端点区分。")
    for chain in ik:
        if chain["issues"]:
            outside = "、".join(f"#{i}" for i in chain["nonancestor_links"])
            reasons = "，".join(_IK_ISSUES[issue].format(outside=outside, **chain)
                               for issue in chain["issues"])
            warnings.append(f"源 PMX 的 IK #{chain['index']}「{chain['name']}」需复核，"
                            f"目标 #{chain['target_index']}，{reasons}。")
    count = sides["mixed_candidates"] + sides["isolated_opposite"]
    if count:
        warnings.append(f"源 PMX 有 {count} 个顶点可能跨侧绑定，请结合姿势和网格复核。")
    summary = dict(self_inheritance=len(direct), inheritance_cycles=len(cycles),
                   duplicate_joint_names=len(duplicates),
                   duplicate_joint_excess=sum(len(d["members"]) - 1 for d in duplicates),
                   ik_count=len(ik), ik_issues=sum(bool(chain["issues"]) for chain in ik),
                   mixed_distal_vertices=sides["mixed_distal_vertices"], side_weight_candidates=count)
    return dict(schema_version=1, summary=summary, self_inheritance=direct,
                inheritance_cycles=cycles, duplicate_joints=duplicates, ik=ik,
                side_weights=sides, warnings=warnings)
