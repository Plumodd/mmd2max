"""批量索引 PMX 父链。骨尾用原始层级，挂父和蒙皮按合并后的层级查找。"""
from __future__ import annotations

from typing import Mapping, Sequence


def _check_index(i: int, count: int) -> None:
    if not isinstance(i, int) or not 0 <= i < count:
        raise ValueError(f"骨骼序号 {i!r} 越界，骨骼数为 {count}")


def _parent_order(parents: Sequence[int]) -> list[int]:
    """父骨在前的迭代遍历。每条父边只访问一次，深链不依赖递归深度。"""
    count = len(parents)
    state = bytearray(count)  # 0 未访问，1 在当前路径上，2 已排好顺序
    order = []
    for start in range(count):
        if state[start]:
            continue
        path = []
        i = start
        while i != -1 and state[i] == 0:
            path.append(i)
            state[i] = 1
            i = parents[i]
            if i != -1:
                _check_index(i, count)
        if i != -1 and state[i] == 1:
            raise ValueError(f"骨骼父链存在环（节点 {i}）")
        for i in reversed(path):
            state[i] = 2
            order.append(i)
    return order


def first_kept_descendants(parents: Sequence[int], kept: Sequence[int]) -> list[int | None]:
    """每根原骨在 kept 排序中最靠前的严格后代，返回原骨号，无后代为 None。

    旧导出器按 kept 顺序逐个检查候选者的整条父链。这里从叶子反推每棵子树
    的最优候选，比较的是 kept 的顺序，不是骨号或层级距离。O(n + len(kept))。
    """
    rank = {}
    for i, old in enumerate(kept):
        _check_index(old, len(parents))
        if old in rank:
            raise ValueError(f"保留骨骼序号 {old} 重复")
        rank[old] = i
    first = [None] * len(parents)
    for child in reversed(_parent_order(parents)):
        parent = parents[child]
        if parent == -1:
            continue
        best = first[child]
        if child in rank and (best is None or rank[child] < rank[best]):
            best = child
        if best is not None and (first[parent] is None or rank[best] < rank[first[parent]]):
            first[parent] = best
    return first


def nearest_kept_indices(parents: Sequence[int], old_to_new: Mapping[int, int],
                         bone_redirect: Mapping[int, int] | None = None) -> list[int]:
    """每根原骨向上能命中的第一个保留骨（含自身），返回新骨号，未命中为 -1。

    挂父时用原骨的父序号查询，顶点权重和刚体则用原骨自身查询。
    D 骨仅在被剔除时跳到对应标准骨，全骨模式仍保留自身和原父。
    """
    count = len(parents)
    nearest = [-1] * count
    for old, new in old_to_new.items():
        _check_index(old, count)
        if not isinstance(new, int) or new < 0:
            raise ValueError(f"骨骼 {old} 的导出序号 {new!r} 无效")
        nearest[old] = new
    if bone_redirect:
        # 两张图均须无环。改挂可能造成“原骨经其后代指回自身”的新环。
        _parent_order(parents)
        effective = list(parents)
        for src, dst in bone_redirect.items():
            _check_index(src, count)
            _check_index(dst, count)
            if src not in old_to_new:
                effective[src] = dst
        parents = effective
    for i in _parent_order(parents):
        if nearest[i] < 0 and parents[i] != -1:
            nearest[i] = nearest[parents[i]]
    return nearest
