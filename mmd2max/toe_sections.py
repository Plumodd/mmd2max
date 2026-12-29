"""沿脚掌到鞋尖的方向切三角网格，量每个有效截面的左右、上下边界。"""
from bisect import bisect_left, bisect_right
from math import inf, isfinite


def toe_sections(pts, faces, ball, ux, uy, t_hi, x_half, z_cap, planes):
    """返回 (t, x_lo, x_hi, z_lo, z_hi)，不移动脚掌支点或网格。

    主流程传入 Max 世界坐标和 Toe0 的实际支点。每个面只与它沿脚轴
    投影覆盖到的平面求交。逐面更新边界，不复制多份面表。
    """
    if planes < 2 or not isfinite(t_hi) or t_hi < 0:
        raise ValueError("鞋尖截面需要至少两层平面和有限、非负的采样长度")

    cuts = [t_hi * k / (planes - 1) for k in range(planes)]
    limits = [(inf, -inf, inf, -inf)] * planes
    ts = [(x - ball[0]) * ux + (y - ball[1]) * uy for x, y, _ in pts]
    # 保留原采样窗口。三个顶点都在窗外的长三角形不参与。
    inside = [-0.5 <= t <= t_hi + 0.5 for t in ts]
    for face in faces:
        i, j, k = face
        if not (inside[i] or inside[j] or inside[k]):
            continue
        # 端点落在切面上也要计入。左右边界分别用 left 和 right。
        left = bisect_left(cuts, min(ts[i], ts[j], ts[k]))
        right = bisect_right(cuts, max(ts[i], ts[j], ts[k]))
        for index in range(left, right):
            cut = cuts[index]
            segment = []
            for edge in range(3):
                u, v = face[edge], face[(edge + 1) % 3]
                a, b = ts[u], ts[v]
                if a == b or (a - cut) * (b - cut) > 0.0:
                    continue
                ratio = (cut - a) / (b - a)
                p, q = pts[u], pts[v]
                x = p[0] + (q[0] - p[0]) * ratio
                z = p[2] + (q[2] - p[2]) * ratio
                if abs(x - ball[0]) <= x_half and z <= z_cap:
                    segment.append((x, z))
            if len(segment) < 2:
                continue  # 单个端点被窗口截断，不能算完整截线。
            x_lo, x_hi, z_lo, z_hi = limits[index]
            for x, z in segment:
                x_lo, x_hi = min(x_lo, x), max(x_hi, x)
                z_lo, z_hi = min(z_lo, z), max(z_hi, z)
            limits[index] = x_lo, x_hi, z_lo, z_hi

    return [(cut, *box) for cut, box in zip(cuts, limits) if box[0] != inf]
