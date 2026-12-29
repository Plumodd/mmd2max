"""用闭合腿筒的截面拟合膝前、膝窝两种渐变。输入和返回的下标均为导出号。"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import math
from statistics import median

from .coords import convert_vec
from .rigid_accessories import _protected_vertices, consistent_material, single_fan


_SKIN = frozenset("腿 腿部 小腿 大腿 肌 肌肤 皮肤 皮膚 身体 身體 素体 "
                  "skin body leg legs thigh thighs calf calves knee knees".split())
_BODY = _SKIN | {"体", "體"}
_OVERLAY = frozenset("袜+ 襪+ 袜 襪 丝袜 絲襪 靴下 tights stockings".split())
_BOUND = .277  # 小于任一侧骨长的这一比例，余下骨段不动


@dataclass(frozen=True)
class KneeRegion:
    side: str
    thigh: int
    calf: int
    foot: int
    pivot: tuple[float, float, float]
    axis: tuple[float, float, float]
    up: tuple[float, float, float]
    back: tuple[float, float, float]
    radius: float
    length: float
    vertices: tuple[int, ...]
    materials: tuple[int, ...]


def _sub(a, b):
    return tuple(x - y for x, y in zip(a, b))


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _frame(hip, knee, ankle):
    a, b, span = math.dist(hip, knee), math.dist(knee, ankle), math.dist(hip, ankle)
    if not (min(a, b) > max(1e-8, .5 * max(a, b)) and span > .97 * (a + b)):
        return None
    up = tuple(x / span for x in _sub(hip, ankle))
    if not up[2] > .9:
        return None
    # Max 里正向屈曲的小腿向 +Y 转，Biped 按两段骨长把膝心放在髋踝连线的前侧。
    x, y, z = up
    n = math.hypot(x, z)
    axis = (z / n, 0., -x / n)
    back = (-x * y / n, n, -z * y / n)
    along = _dot(_sub(knee, hip), up)
    center = tuple(p + along * u for p, u in zip(hip, up))
    depth = math.dist(knee, center)
    pivot = tuple(p - depth * d for p, d in zip(center, back))
    return pivot, axis, up, back, min(a, b)


def _closed_sections(faces, coords, length, radius):
    # 三个横截面都应绕轴闭合。用穿越边作为交点的拓扑键，避免插值误差造成假裂缝。
    for level in (-.12 * length, 0., .12 * length):
        links = []
        cuts = {}
        for a, b, c in faces:
            crossing = []
            for i, j in ((a, b), (a, c), (b, c)):
                x, y, z = coords[i]
                u, v, w = coords[j]
                if (z > level) != (w > level):
                    t = (level - z) / (w - z)
                    cuts[i, j] = (x + t * (u - x), y + t * (v - y))
                    crossing.append((i, j))
            if crossing:
                links.append(crossing)
        if len(cuts) < 8 or not single_fan(links, closed=True):
            return False
        if any(not .42 * radius < math.hypot(*p) < 1.85 * radius for p in cuts.values()):
            return False
        angles = sorted(math.atan2(y, x) for x, y in cuts.values())
        if max(b - a for a, b in zip(angles, angles[1:] + [angles[0] + math.tau])) > math.pi / 2:
            return False
        # 星形截面沿圆周只转一圈。交叉的衣褶即使连成闭环，也不能用同一个径向渐变。
        travel = 0.
        for i, j in links:
            (x, y), (u, v) = cuts[i], cuts[j]
            travel += abs(math.atan2(x * v - y * u, x * u + y * v))
        if not math.isclose(travel, math.tau, abs_tol=1e-6):
            return False
    return True


def _radius(faces, coords, weights, active, length):
    radii = [math.hypot(*coords[p][:2]) for p in active if abs(coords[p][2]) < .075 * length]
    if len(radii) < 8:
        return None
    radius = median(radii)
    if not .055 * length < radius < .18 * length:
        return None
    for p in active:
        x, y, z = coords[p]
        if not .4 * radius < math.hypot(x, y) < 1.85 * radius:
            return None
        if (z > .1 * length and weights[p] > .3) or (z < -.1 * length and weights[p] < .7):
            return None

    # UV 缝按精确同位还原，仅当点周围是单个闭扇、整个区域连通时才扩大单骨点支撑域。
    fans = defaultdict(list)
    steep = False
    for i, j, k in faces:
        for a, b, c in ((i, j, k), (j, k, i), (k, i, j)):
            if a in active:
                fans[a].append((b, c))
            if a in active and b in active:
                wa, wb = weights[a], weights[b]
                if (wa - .5) * (wb - .5) <= 0 and (
                        abs(wa - wb) * radius > .65 * math.dist(coords[a], coords[b])):
                    steep = True
    if not steep or not all(single_fan(fans[p], closed=True) for p in active):
        return None
    unseen = set(active)
    todo = [unseen.pop()]
    for p in todo:
        for pair in fans[p]:
            for q in pair:
                if q in unseen:
                    unseen.remove(q)
                    todo.append(q)
    if unseen or not _closed_sections(faces, coords, length, radius):
        return None
    return radius


def _transition_faces(faces, rows):
    # 同一个身体材质有时还包括绑死在小腿上的独立饰件。只从跨权重的面向外走，
    # 完全断开的单一权重岛没有过渡，既不传权，也不参与两层表面的匹配。
    by_site = defaultdict(list)
    todo = []
    for face in faces:
        for p in face:
            by_site[p].append(face)
        a, b, c = face
        if not rows[a] == rows[b] == rows[c]:
            todo.append(a)
    connected = set()
    for p in todo:
        for face in by_site.pop(p, ()):
            if face not in connected:
                connected.add(face)
                todo.extend(face)
    return connected


def _intact_source(plan, vertices, helper):
    # PMX 的变形用足 D 骨可能重定向到同侧 Biped；骨号会改变，但原权重应保留。
    # 若剪枝、缺失或合并丢了影响，不能仅凭导出时剩下的两根骨推断皮肤。
    seen = set()
    for i, source in zip(plan.vert_remap, plan.model.vertices):
        if i not in vertices:
            continue
        if i in seen or source.deform_type not in ("BDEF1", "BDEF2", "BDEF4"):
            return False
        seen.add(i)
        row = plan.deform[i]
        raw = source.weights
        if len(raw) != len(row) or sorted(w for _, w in raw) != sorted(w for _, w in row):
            return False
        if helper is not None:
            h = dict(row).get(helper, 0.)
            if h > .5 or h != sum(w for b, w in raw if plan.old_to_new.get(b) == helper):
                return False
    return seen == vertices


def _band(plan, bones, frame, helper, protected):
    thigh, calf, foot = bones
    pivot, axis, up, back, length = frame
    allowed = {thigh, calf}
    if helper is not None:
        allowed.add(helper)
    positions = plan.positions
    coords = {}

    def project(p):
        d = _sub(convert_vec(p, plan.scale), pivot)
        return _dot(d, axis), _dot(d, back), _dot(d, up)

    near = set()
    for i, row in enumerate(plan.deform):
        if any(b in allowed for b, _ in row):
            x, y, z = project(positions[i])
            if abs(z) < _BOUND * length and math.hypot(x, y) < .22 * length:
                near.add(i)
                coords[positions[i]] = x, y, z
    if not near:
        return None

    layers, kinds = [], []
    reference = None
    rows = {}
    vertices, excluded = set(), set()
    start = 0
    for m, mat in enumerate(plan.model.materials):
        end = start + mat.index_count // 3
        selected = []
        for n in range(start, end):
            a, b, c = plan.faces[n]
            if a in near or b in near or c in near:
                selected.append((a, b, c))
        start = end
        if not selected:
            continue
        kind = next((k for k, names in enumerate((_SKIN, _BODY, _OVERLAY))
                     if consistent_material(mat.name, mat.name_en, names)), None)
        if kind is None or not mat.diffuse[3] >= .999:
            excluded.update(i for face in selected for i in face)
            continue
        # 两层材质只有在整个局部三角网格和原权重完全相同的情况下才可同步。
        faces = set()
        for face in selected:
            if min(face) < 0 or max(face) >= len(positions):
                return None
            triangle = tuple(sorted(positions[i] for i in face))
            if len(set(triangle)) < 3 or triangle in faces:
                return None
            faces.add(triangle)
            for i in face:
                p = positions[i]
                row = tuple(sorted(plan.deform[i]))
                if (not row or not dict(row).keys() <= allowed or len(dict(row)) != len(row)
                        or any(not 0. < v <= 1. for _, v in row)
                        or abs(sum(v for _, v in row) - 1.) > 1e-5
                        or rows.setdefault(p, row) != row):
                    return None
                if i in near:
                    vertices.add(i)
                elif p not in coords:
                    coords[p] = project(p)
        faces = _transition_faces(faces, rows)
        if not faces:
            continue
        if reference is not None and reference != faces:
            return None
        layers.append(m)
        kinds.append(kind)
        reference = faces
    if not layers or len(layers) > 2 or min(kinds) == 2 or (len(layers) == 1 and kinds[0]):
        return None
    sites = {p for face in reference for p in face}
    vertices = {i for i in vertices if positions[i] in sites}
    if not vertices.isdisjoint(protected | excluded) or not _intact_source(plan, vertices, helper):
        return None
    active = {positions[i] for i in vertices}
    if any(p in active and i not in vertices for i, p in enumerate(positions)):
        return None
    weights = {p: dict(row).get(calf, 0.) + .5 * dict(row).get(helper, 0.)
               for p, row in rows.items()}
    radius = _radius(reference, coords, weights, active, length)
    if radius is None:
        return None
    return tuple(sorted(vertices)), tuple(layers), coords, radius


def _smooth(x):
    x = min(1., max(0., x))
    return x * x * (3. - 2. * x)


def _curve(z, width, offset, center, skew, dq, lower, upper):
    # 以半径为单位，形状项在支撑域两端归零，正负两侧允许不同的 DQ 衰减。
    t = min(1., max(-1., (offset - z) / width))
    t = min(1., max(-1., t + (center + skew * t) * t * (1. - t * t)))
    return t, dq - abs(t) * (lower if t > 0 else upper)


def _fit(y, z, radius, length, original, half):
    # 膝前保体积，膝窝放宽支撑域并适当压缩。前后两条曲线在侧面平滑连接。
    front, qf = _curve(z / radius, 2.17, -.21, 0., .22, 1., .55, .34)
    rear, qr = _curve(z / radius, 3.10, .26, .38, -.08, .66, .65, .57)
    f = _smooth(.5 + y / (2.2 * radius))
    target = .5 * (1. + front + f * (rear - front) - half)
    fade = _smooth((_BOUND * length - abs(z)) / (.47 * radius))
    available = 1. - half
    low = min(1e-5, original)
    high = available - min(1e-5, max(0., available - original))
    w = min(high, max(low, original + fade * (target - original)))
    return w, qf + f * (qr - qf)


def knee_profile_updates(plan):
    """返回 (权重行, DQ 混合值, 可选动态校正区域)。各侧独立判定，输入保持不变。"""
    updates, dq, regions = {}, {}, []
    if (len(plan.positions) != len(plan.deform) or not plan.scale > 0
            or any(m.index_count < 0 or m.index_count % 3 for m in plan.model.materials)
            or sum(m.index_count for m in plan.model.materials) != 3 * len(plan.faces)):
        return updates, dq, regions
    targets = {}
    for old, name in plan.biped_mapping.items():
        if old in plan.old_to_new:
            targets[name] = plan.old_to_new[old] if name not in targets else None
    protected = _protected_vertices(plan.model, plan.vert_remap)
    for side in ("L", "R"):
        bones = tuple(targets.get(f"Bip001 {side} {s}") for s in ("Thigh", "Calf", "Foot"))
        if len(set(bones)) != 3 or any(b is None or not 0 <= b < len(plan.heads) for b in bones):
            continue
        frame = _frame(*(plan.heads[b] for b in bones))
        if frame is None:
            continue
        thigh, calf, foot = bones
        drivers = [(i, d) for i, d in getattr(plan, "knee_drivers", {}).items()
                   if d.thigh == thigh or d.calf == calf]
        helper = None
        if drivers:
            helper, driver = drivers[0]
            if (len(drivers) != 1 or helper in bones or not 0 <= helper < len(plan.heads)
                    or (driver.thigh, driver.calf, driver.foot) != bones
                    or not math.isclose(driver.fraction, .5, abs_tol=1e-6)):
                continue
        band = _band(plan, bones, frame, helper, protected)
        if band is None:
            continue
        vertices, materials, coords, radius = band
        pivot, axis, up, back, length = frame
        regions.append(KneeRegion(side, *bones, pivot, axis, up, back, radius, length, vertices, materials))
        for i in vertices:
            _, y, z = coords[plan.positions[i]]
            row = dict(plan.deform[i])
            half, original = row.get(helper, 0.), row.get(calf, 0.)
            w, q = _fit(y, z, radius, length, original, half)
            if abs(w - original) >= 1e-5:
                row[thigh], row[calf] = 1. - half - w, w
                updates[i] = sorted(((b, v) for b, v in row.items() if v > 0.),
                                    key=lambda pair: (-pair[1], pair[0]))
            else:
                w = original
            if 1e-5 < w + .5 * half < 1. - 1e-5:
                dq[i] = q
    return updates, dq, regions
