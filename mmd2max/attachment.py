"""附属骨在 Max 里的父级。PMX 父级和权重保持原样，只有链根能改挂。"""
from __future__ import annotations

from collections import defaultdict
from math import dist

from .semantic import CENTER_CHAIN_TARGETS


def _keep_shared_panels(column, roots, parents, deform):
    """多条同父骨链共用一块布时，不能让其中几条单独跟着另一节躯干动。"""
    # 只检查决策不一致的同父链。大多数模型没有候选改挂，不必遍历顶点。
    choices = defaultdict(set)
    for root in roots:
        choices[parents[root]].add(column[root])
    split = {p for p, targets in choices.items() if len(targets) > 1}
    if not split:
        return

    # 共享权重常在裙摆中段，单看链根（甚至没有蒙皮）会漏掉。
    children = defaultdict(list)
    for i, p in enumerate(parents):
        children[p].append(i)
    owner = {}
    for root in roots:
        if parents[root] in split:
            stack = [root]
            while stack:
                i = stack.pop()
                if i not in owner:
                    owner[i] = root
                    stack.extend(children[i])

    # 同一个顶点受 A 和 B 两链影响，就连 A-B。共享关系可传递，
    # 不能只恢复接缝两侧的相邻两条，留下另一道新的接缝。
    edges = defaultdict(set)
    for row in deform:
        if len(row) < 2:
            continue
        first = {}
        for bone, weight in row:
            root = owner.get(bone)
            if root is None or weight <= 0.0:
                continue
            other = first.setdefault(parents[root], root)
            if root != other:
                edges[root].add(other)
                edges[other].add(root)

    seen = set()
    for root in edges:
        if root in seen:
            continue
        group = set()
        stack = [root]
        while stack:
            i = stack.pop()
            if i not in group:
                group.add(i)
                stack.extend(edges[i])
        seen.update(group)
        if len({column[i] for i in group}) > 1:
            for i in group:
                column[i] = -1


def accessory_parent_column(kept, old_to_new, parents, heads, biped_mapping,
                            policy: str, *, deform=None) -> list[int]:
    """返回 bones.tsv 的 max_parent，-1 沿用原父。所有输出索引均为导出后的索引。

    nearest 只允许腰、骨盆的独立附属链往躯干上方提级。手指、锁骨、头颈等
    有明确的动画跟随关系，不能因为相邻手指或手臂更近就跨链吸附。
    deform 可选，传入最终导出权重时同时保护共享布面。
    """
    column = [-1] * len(kept)
    if policy != "nearest" or not biped_mapping:
        return column

    targets = [biped_mapping.get(old) for old in kept]
    rank = {name: i for i, name in enumerate(CENTER_CHAIN_TARGETS)}
    centers = [(rank[t], old_to_new[old]) for old, t in biped_mapping.items()
               if t in rank and old in old_to_new]
    if len(centers) < 2:
        return column

    # 未映射到 Biped 的骨有时是躯干中间关节（如倒序编号的上半身3）。
    # 若它下方还有 Biped 目标，它不是附属链，绝不能被挂到自己的后代。
    anchors = set()
    for index, target in enumerate(targets):
        if target:
            node = index
            while 0 <= node < len(kept) and node not in anchors:
                anchors.add(node)
                node = parents[node]

    roots = []
    for i, parent in enumerate(parents):
        if i in anchors or not 0 <= parent < len(kept):
            continue
        parent_target = targets[parent]
        if parent_target not in CENTER_CHAIN_TARGETS[:2]:
            continue
        roots.append(i)
        # 距离相同保留 PMX 原父。选择仅限骨盆与脊柱，不得挂去颈、头或四肢。
        nearest_rank, nearest = min(
            centers, key=lambda c: (dist(heads[i], heads[c[1]]), c[1] != parent, c))
        if nearest_rank > rank[parent_target]:
            column[i] = nearest

    if deform is not None:
        _keep_shared_panels(column, roots, parents, deform)
    return column
