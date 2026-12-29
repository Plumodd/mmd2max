"""在膝铰链坐标系中拟合内侧接触面，再逆蒙皮到绑定帧。

只用标准库。导出的稀疏位移随 Max 的局部屈曲角插值，不依赖帧号和世界朝向。
"""
from __future__ import annotations

import math
from collections import defaultdict
from statistics import median

from .coords import convert_vec
from .knee_cloth import knee_cloth_binding, knee_cloth_offsets
from .knee_profile import _dot, _smooth, _sub
from .rigid_accessories import _protected_vertices

HEADER = "side\tthigh\tcalf\tfoot\tbegin_deg\tpeak_deg\tend_deg\tvertex_index\tdx\tdy\tdz"
# 角度节点独立于验证姿势。深屈膝加密，以避免线性插值导致接触面交错。
KNOTS = (12, 30, 47, 60, 72, 83, 94, 104, 114, 123, 131, 139, 147, 154)


def _transform(angle, calf, helper, dq):
    """以复数表示矢状面上的旋转和缩放，去掉公共半角。"""
    t = math.radians(angle * .5)
    sign = 2. * calf + helper - 1.
    linear = complex((1. - helper) * math.cos(t) + helper, sign * math.sin(t))
    # 仅在同轴、同心、旋转继承为半角时才能用这个闭式解。
    rotation = complex((1. - helper) * math.cos(.5 * t) + helper, sign * math.sin(.5 * t))
    return linear * (1. - dq) + dq * rotation / rotation.conjugate()


def _calf_contour(angle, pos, goal, root, rear, cos, sin, length):
    """先在小腿自己的截面里恢复后缘，再在两条腿段之间限制接触深度。"""
    x, y, z = pos
    # 贴合发生前只有膝窝该缩短。把整个后侧都拉向平分面会削薄小腿肚。
    strength = (_smooth((angle - KNOTS[0]) / 24.) * _smooth((113. - angle) / 34.)
                * _smooth((rear - .10) / .62))
    if not strength:
        return goal
    if z >= root:
        # 对面的上唇也应顺着大腿逐渐展开，避免在折根上方形成一块平面。
        lip = (_smooth((z - root - .10) / .40) * _smooth((2.6 - z) / 1.2)
               * _smooth((angle - 42.) / 17.) * (.052 + .026 * _smooth((z - .5) / .5)))
        return goal + 1j * strength * lip

    a = -z
    fade = _smooth((root - z) / .29) * _smooth((a - .18) / .6)
    fade *= _smooth((min(4., .50 * length) - a) / .85)
    if not fade:
        return goal
    # 半角坐标中 (cos,sin) 指向小腿背面。依据原半径，膝下两倍膝半径处
    # 允许肌腹轻微隆起。越靠近折根，越需为大腿后侧留出挤压空间。
    belly = .082 * math.exp(-((a - 2.30) / 1.19) ** 2)
    hollow = .25 * math.exp(-((a - .43) / .95) ** 2)
    radial = y + rear * (belly - hollow)
    correction = radial - cos * goal.real - sin * goal.imag
    shifted = goal + complex(cos, sin) * correction
    # 用光滑的上限约束小腿上缘，避免内侧鼓出后穿过大腿，并在深屈前交回接触解。
    limit = .042 * (shifted.real - .7) - .042 - .24 * _smooth((abs(x) - .42) / .54)
    distance = limit - shifted.imag
    k = .29
    t = min(1., max(0., (distance + k) / (2. * k)))
    contact = limit - max(0., distance - k) - k * t * t
    fade *= 1. - .43 * _smooth((angle - 63.) / 25.) * _smooth((2.62 - a) / 1.2)
    return goal + strength * fade * (complex(shifted.real, contact) - goal)


def _round_belly(angle, pos, goal, rear, cos, sin, length):
    """深屈时把肌腹最高点分散到相邻截面，留出大腿的接触空间。"""
    x, y, z = pos
    a = -z
    strength = (_smooth((angle - 82.) / 27.) * _smooth((a - 2.03) / .65)
                * _smooth((min(length * .5, 4.76) - a) / .52)
                * _smooth((rear - .19) / .68))
    if not strength:
        return goal
    radial = cos * goal.real + sin * goal.imag
    # 取相同的折痕曲线作为上界，向侧面逐渐收窄，避免把尖点移到相邻的面。
    m = goal.real
    plane = .042 * (m - .7) + .0095 * ((m - 1.45) ** 2 - 1.4)
    cap = radial + (plane - .038 - goal.imag) / sin - .14 * _smooth((abs(x) - .39) / .52)
    late = _smooth((angle - 116.) / 15.)
    # 近端受压时向远端让出体积。在极深屈膝时收回额外的隆起。
    fullness = .15 * math.exp(-((a - 3.65) / 1.22) ** 2)
    fullness += (.036 - .104 * late) * math.exp(-((a - 3.48) / .41) ** 2)
    fullness *= 1. - _smooth((angle - 131.) / 12.) * _smooth((a - 3.54) / .62)
    k = .39
    target = y + fullness
    rounded = min(cap, target) - max(0., k - abs(cap - target)) ** 2 / (4. * k)
    strength *= 1. - .31 * late * math.exp(-((a - 2.76) / .35) ** 2)
    return goal + strength * (rounded - radial) * complex(cos, sin)


def _goal(angle, pos, base, root, length):
    """pos 为横、后、上三个方向，均以本侧实测膝半径归一化。"""
    x, y, z = pos
    a = abs(z)
    cos = math.cos(math.radians(.5 * angle))
    sin = math.sin(math.radians(.5 * angle))
    rear = max(0., y / max(1e-6, math.hypot(x, y)))
    # 只修改后侧。向膝两侧、肢段两端渐弱，髌骨与胫骨脊仍由 Skin 处理。
    wrap = _smooth((angle - 90.) / 26.)
    falloff = (_smooth((y + .16) / (.55 - .11 * wrap)) * _smooth((.50 * length - a) / 1.48)
               * _smooth((angle - 12.) / 56.) * _smooth((rear + .10) / (.56 - .10 * wrap)))
    if falloff <= 0.:
        return x, base
    tension = _smooth((angle - 32.) / 65.)
    deep = _smooth((angle - 72.) / 64.)
    # 选择最靠近膝心的后侧布线作短褶。沿内角平分线重排两壁，保留外端切线。
    along = math.hypot((.92 + .08 * y) * rear, sin * z) + .155 * min(1., a) * rear
    along -= .34 * (1. - deep) * _smooth((1.47 - a) / 1.34) * rear
    along += (sin * a + cos * y - along) * _smooth((a - 1.02) / 1.62)
    shift = z - root
    crease = math.exp(-(shift / .205) ** 2)
    along -= (.27 + .52 * deep) * crease * rear
    along += .14 * deep * _smooth((z - .38) / .69) * _smooth((2.42 - z) / 1.19) * rear
    # 距折根越远，越迟进入接触。二次过渡让外口处的两条轮廓逐渐分开。
    tissue = rear * (1. + .40 * (1. - rear)) * (.76 + .245 * tension + .425 * deep)
    thick = tissue + (y - tissue) * _smooth((a - 1.35) / 2.3)
    distance = (cos * along - thick) / max(sin, .23)
    distance -= (.125 * (1. - deep) * rear * _smooth((a - 1.26) / .90)
                 * _smooth((3.55 - a) / 1.12))
    distance -= .22 * deep * _smooth((a - 1.95) / .80) * _smooth((3.8 - a) / .72) * rear
    k = .25 + .365 * (1. - deep)
    f = min(1., max(0., (distance + k) / (2. * k)))
    clearance = .00125 + .002 * _smooth((a - .55) / 1.8)
    across = math.tanh(shift / .165) * (clearance + k * f * f + max(0., distance - k))
    # 离中轴越远，折唇越早分开。只按后向法线衰减会在稀疏三角面里留下空腔。
    across += (math.tanh(shift / .32) * _smooth((abs(x) - .42) / .54)
               * (.02 + .095 * min(2.5, a)))
    # 中等角度的折唇保留圆角。随着屈曲，圆角向外移动，避免根部成平台。
    lip = (.11 * _smooth((along - .4) / .50) * _smooth((1.8 - along) / .76)
           * _smooth((93. - angle) / 26.)
           + .097 * _smooth((along - .85) / .62) * _smooth((2.3 - along) / .9)
           * _smooth((angle - 65.) / 24.) * _smooth((115. - angle) / 25.))
    across += math.tanh(shift / .19) * lip * rear
    # 同一条缓弧控制两个接触面，避免分别平滑造成穿插。
    midline = .042 * (along - .7) + deep * .0095 * ((along - 1.45) ** 2 - 1.4)
    across += midline * _smooth((4.85 - a) / 1.98)
    across += (base.imag - across) * _smooth((a - 2.18) / 1.95) * (1. - deep)
    spread = .07 * deep * _smooth((3.5 - a) / 1.2)
    side = -.18 * _smooth((y + .18) / .54) * _smooth((angle - 28.) / 92.)
    side *= math.exp(-(shift / .30) ** 2) * _smooth((1. - rear) / .45)
    side += (.052 * _smooth((angle - 75.) / 54.) * _smooth((y + .36) / .64)
             * _smooth((3. - a) / 1.1) * _smooth(a / .8))
    goal = base + falloff * (complex(along, across) - base)
    goal = _calf_contour(angle, pos, goal, root, rear, cos, sin, length)
    return (x * (1. + falloff * (spread - .165 * crease) + side),
            _round_belly(angle, pos, goal, rear, cos, sin, length))


def _sites(plan, region, protected):
    """沿经过验证的膝部面片向两端扩展，不能误带另一条腿或同材质悬空饰品。"""
    basis = region.axis, region.back, region.up
    radius = region.radius
    allowed = {region.thigh, region.calf}
    helpers = [i for i, d in plan.knee_drivers.items() if d.thigh == region.thigh]
    if helpers:
        h = helpers[0]
        if math.dist(plan.heads[h], region.pivot) > .10 * radius:
            return {}
        allowed.add(h)
    origin = region.pivot
    points, by_pos = {}, defaultdict(list)
    edges = defaultdict(set)
    bands = set(region.vertices)
    start = 0
    for m, mat in enumerate(plan.model.materials):
        end = start + mat.index_count // 3
        if m in region.materials:
            for face in plan.faces[start:end]:
                active = []
                for i in face:
                    if i not in points:
                        row = plan.deform[i]
                        p = plan.positions[i]
                        if (i in protected or not row or any(b not in allowed for b, _ in row)):
                            points[i] = None
                            continue
                        vec = _sub(convert_vec(p, plan.scale), origin)
                        x, y, z = (_dot(vec, ax) / radius for ax in basis)
                        if (abs(z) >= .5 * region.length / radius or y < -.22
                                or math.hypot(x, y) > 2.45):
                            points[i] = None
                            continue
                        points[i] = (x, y, z)
                        by_pos[p].append(i)
                    if points[i] is not None:
                        active.append(plan.positions[i])
                for p in active:
                    edges[p].update(active)
        start = end
    todo = [plan.positions[i] for i in bands if points.get(i) is not None]
    found = set(todo)
    while todo:
        for p in edges[todo.pop()]:
            if p not in found:
                found.add(p)
                todo.append(p)
    # 所有 UV 副本和完全重合的层必须同步，拒绝只改一份。
    blocked = {p for i, p in enumerate(plan.positions) if p in found and not points.get(i)}
    return {i: points[i] for i in sorted(j for p in found - blocked for j in by_pos[p])}


def knee_pose_lines(plan, regions):
    protected = _protected_vertices(plan.model, plan.vert_remap)
    rows = []
    for r in regions:
        sites = _sites(plan, r, protected)
        near = [(abs(z), z) for x, y, z in sites.values()
                if y > .48 and abs(x) < .55 and abs(z) < .50]
        if not near:
            continue
        closest = min(near)[1]
        root = median(z for _, z in near if abs(z - closest) < .16)
        binding = knee_cloth_binding(plan, r)
        for j, angle in enumerate(KNOTS[1:], 1):
            left, right = KNOTS[j - 1], KNOTS[min(j + 1, len(KNOTS) - 1)]
            prefix = f"{r.side}\t{r.thigh}\t{r.calf}\t{r.foot}\t{left}\t{angle}\t{right}"
            offsets = {}
            for i, pos in sites.items():
                x, y, z = pos
                row = dict(plan.deform[i])
                helper = sum(w for b, w in row.items() if b in plan.knee_drivers)
                transform = _transform(angle, row.get(r.calf, 0.), helper, plan.joint_blend.get(i, 0.))
                point = complex(y, z)
                x1, goal = _goal(angle, pos, transform * point, root, r.length / r.radius)
                offset = goal / transform - point
                if max(abs(x1 - x), abs(offset)) < 1e-6:
                    continue
                offsets[i] = tuple(r.radius * ((x1 - x) * a + offset.real * b + offset.imag * u)
                                   for a, b, u in zip(r.axis, r.back, r.up))
            if binding is not None:
                offsets.update(knee_cloth_offsets(plan, r, angle, offsets, binding=binding))
            for i, v in sorted(offsets.items()):
                if max(map(abs, v)) < 1e-7:
                    continue
                rows.append(f"{prefix}\t{i}\t" + "\t".join(f"{n:.7f}" for n in v))
    return rows
