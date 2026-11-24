"""uo3d/belt.py - a procedural belt for layer Belt2 (0x26): a broad leather band under the ribs with a brass buckle and studs, and a row of
throwing knives in sheaths (handle up, brass chape at the tip). Dark leather + brass (vertex colours), built on the cross-section of the UO body,
written as .glb with asset.extras.uo3d_rest = true (= already on the body in the rest pose; render: `nelderim.py uo3d --kind belt`).

    python nelderim.py belt --body UO_Body_0x190.glb --out DIR [--knives 6] [--y 1.03] [--height 0.06]

Axes of the body .glb: x sideways, y up, z forward (the belly is +z). Sizes are metres; the UO sprite is ~36 px/m, so the details are exaggerated a little
(a handle 8 cm, the band 6 cm) to stay readable at paperdoll scale.
"""
import argparse, json, math, os, sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

LEATHER = (0.42, 0.25, 0.13)
LEATHER_LIGHT = (0.46, 0.28, 0.15)
BRASS = (1.0, 0.76, 0.25)
WOOD = (0.30, 0.18, 0.10)
SHEATH = (0.14, 0.08, 0.05)


class Soup:
    """a triangle soup with flat normals and vertex colours"""
    def __init__(self):
        self.P, self.N, self.C, self.T = [], [], [], []

    def quad(self, a, b, c, d, col):
        a, b, c, d = (np.asarray(v, float) for v in (a, b, c, d))
        n = np.cross(b - a, c - a)
        n = n / max(np.linalg.norm(n), 1e-12)
        k = sum(len(p) for p in self.P)
        self.P.append(np.array([a, b, c, d])); self.N.append(np.tile(n, (4, 1))); self.C.append(np.tile(col, (4, 1)))
        self.T.append(np.array([[k, k + 1, k + 2], [k, k + 2, k + 3]]))

    def arrays(self):
        return np.concatenate(self.P), np.concatenate(self.N), np.concatenate(self.C), np.concatenate(self.T)


def frame(theta, c):
    """outward radial n, tangent t (anticlockwise seen from above), up u at the angle theta (0 = front, +z; + = towards the wearer's left, +x)"""
    n = np.array([math.sin(theta), 0.0, math.cos(theta)])
    t = np.array([math.cos(theta), 0.0, -math.sin(theta)])
    return n, t, np.array([0.0, 1.0, 0.0])


def prism(S, origin, n, t, u, hw_top, hw_bot, depth, y0, y1, col, cap=True):
    """a tapered block: origin on the belt surface, extends depth along n, half width hw (along t) from hw_top at y1 to hw_bot at y0"""
    def v(hw, y, d):
        return origin + t * hw + u * y + n * d
    for (a, b) in ((-1, 1),):
        pass
    corners = {}
    for sx in (-1, 1):
        for sy, hw in ((y0, hw_bot), (y1, hw_top)):
            for sd in (0.0, depth):
                corners[(sx, sy, sd)] = v(sx * hw, sy, sd)
    X = corners
    # faces: front(n), back, left, right, top, bottom
    S.quad(X[(-1, y0, depth)], X[(1, y0, depth)], X[(1, y1, depth)], X[(-1, y1, depth)], col)
    S.quad(X[(1, y0, 0.0)], X[(-1, y0, 0.0)], X[(-1, y1, 0.0)], X[(1, y1, 0.0)], col)
    S.quad(X[(1, y0, depth)], X[(1, y0, 0.0)], X[(1, y1, 0.0)], X[(1, y1, depth)], col)
    S.quad(X[(-1, y0, 0.0)], X[(-1, y0, depth)], X[(-1, y1, depth)], X[(-1, y1, 0.0)], col)
    if cap:
        S.quad(X[(-1, y1, depth)], X[(1, y1, depth)], X[(1, y1, 0.0)], X[(-1, y1, 0.0)], col)
        S.quad(X[(-1, y0, 0.0)], X[(1, y0, 0.0)], X[(1, y0, depth)], X[(-1, y0, depth)], col)


def waist_profile(body, y, band=0.05, bins=96):
    """radius of the torso skin about the point (0, zc) for bins angles at the height y: (zc, r[bins]) (angle 0 = front)"""
    g = body.g
    tor = np.array([n.split(".")[0].split("-")[0] in ("pelvis", "spine", "chest") for n in body.dom_name])
    m = tor & (np.abs(g.pos[:, 1] - y) < band)
    P = g.pos[m]
    zc = float((P[:, 2].max() + P[:, 2].min()) / 2)
    ang = np.arctan2(P[:, 0], P[:, 2] - zc)
    rad = np.hypot(P[:, 0], P[:, 2] - zc)
    th = (np.arange(bins) + 0.5) / bins * 2 * math.pi - math.pi
    r = np.zeros(bins)
    for k, a in enumerate(th):
        d = np.abs(np.angle(np.exp(1j * (ang - a))))
        w = d < (2 * math.pi / bins) * 1.6
        r[k] = rad[w].max() if w.any() else np.nan
    ok = ~np.isnan(r)
    r = np.interp(np.arange(bins), np.arange(bins)[ok], r[ok], period=bins)
    k = np.ones(5) / 5
    rp = np.r_[r[-2:], r, r[:2]]
    r = np.convolve(rp, k, "valid")
    return zc, th, r


def build(body_glb, out_glb, y=1.20, height=0.085, knives=6, thick=0.010, gap=0.006, sheath=0.14, extras=None):
    from uo3d.engine import Body
    from uo3d.fromvd import write_glb
    body = Body(body_glb)
    zc, th, r = waist_profile(body, y)
    bins = len(th)

    def rad(theta):
        a = (theta + math.pi) / (2 * math.pi) * bins - 0.5
        i0 = int(math.floor(a)) % bins; i1 = (i0 + 1) % bins; f = a - math.floor(a)
        return r[i0] * (1 - f) + r[i1] * f

    def surf(theta, off=0.0, yy=0.0):
        n, t, u = frame(theta, None)
        return np.array([0.0, y + yy, zc]) + n * (rad(theta) + gap + off)

    S = Soup()
    y0, y1 = y - height / 2, y + height / 2
    # the band: outer + inner surface + top / bottom edge
    N = 120
    for k in range(N):
        a0 = -math.pi + 2 * math.pi * k / N; a1 = -math.pi + 2 * math.pi * (k + 1) / N
        o0, o1 = surf(a0, thick), surf(a1, thick); i0, i1 = surf(a0), surf(a1)
        col = LEATHER_LIGHT if (k // 2) % 2 == 0 else LEATHER           # a faint stitched look
        up = np.array([0, height / 2, 0.0]); dn = -up
        S.quad(o0 + dn, o1 + dn, o1 + up, o0 + up, LEATHER)               # outside (counter-clockwise seen from outside)
        S.quad(i1 + dn, i0 + dn, i0 + up, i1 + up, LEATHER)               # inside
        S.quad(o0 + up, o1 + up, i1 + up, i0 + up, LEATHER_LIGHT)         # top edge
        S.quad(i0 + dn, i1 + dn, o1 + dn, o0 + dn, LEATHER)               # bottom edge
    # brass studs
    for k in range(24):
        a = -math.pi + 2 * math.pi * (k + 0.5) / 24
        if abs(a) < 0.34 or any(abs(a - s * (0.55 + 0.38 * j)) < 0.13 for s in (-1, 1) for j in range(max(knives // 2, 1))):
            continue
        n, t, u = frame(a, None)
        prism(S, surf(a, thick), n, t, u, 0.0065, 0.0065, 0.004, -0.0065, 0.0065, BRASS)
    # the buckle at the front: a brass frame round a dark window, with a tongue
    n, t, u = frame(0.0, None)
    o = surf(0.0, thick)
    bw, bh, bar = 0.034, 0.058, 0.0095
    prism(S, o, n, t, u, bw, bw, 0.011, -bh / 2, -bh / 2 + bar, BRASS)
    prism(S, o, n, t, u, bw, bw, 0.011, bh / 2 - bar, bh / 2, BRASS)
    prism(S, o + t * (bw - bar / 2), n, t, u, bar / 2, bar / 2, 0.011, -bh / 2, bh / 2, BRASS)
    prism(S, o - t * (bw - bar / 2), n, t, u, bar / 2, bar / 2, 0.011, -bh / 2, bh / 2, BRASS)
    prism(S, o, n, t, u, 0.0045, 0.0045, 0.013, -bh / 2 + bar, bh / 2 - bar, BRASS)           # tongue
    # the free end of the strap lies beside the buckle with a brass tip and a keeper loop
    n, t, u = frame(-0.30, None)
    prism(S, surf(-0.30, thick), n, t, u, 0.018, 0.018, 0.005, -height / 2, height / 2, LEATHER_LIGHT)
    n, t, u = frame(-0.47, None)
    prism(S, surf(-0.47, thick + 0.004), n, t, u, 0.0085, 0.0085, 0.006, -height / 2 - 0.004, height / 2 + 0.004, BRASS)
    # the knives: sheaths hang from the band, handles stick up above it
    half = max(knives // 2, 1)
    angles = []
    for j in range(half):
        a = 0.55 + 0.38 * j
        angles += [a, -a]
    if knives % 2:
        angles = angles[:knives]
    for a in angles[:knives]:
        n, t, u = frame(a, None)
        o = surf(a, thick)
        # sheath strap (dark leather, tapered) with a brass chape at the tip
        prism(S, o, n, t, u, 0.016, 0.0125, 0.016, y1 - y - sheath, y1 - y + 0.008, SHEATH)
        prism(S, o, n, t, u, 0.0125, 0.0095, 0.0185, y1 - y - sheath, y1 - y - sheath + 0.045, BRASS)
        # a strap across the sheath
        prism(S, o, n, t, u, 0.0175, 0.0175, 0.019, y1 - y - 0.07, y1 - y - 0.052, LEATHER)
        # handle (wood) with a brass cross guard and a pommel
        prism(S, o, n, t, u, 0.0095, 0.0095, 0.014, y1 - y + 0.008, y1 - y + 0.09, WOOD)
        prism(S, o, n, t, u, 0.0235, 0.0235, 0.017, y1 - y + 0.008, y1 - y + 0.021, BRASS)
        prism(S, o, n, t, u, 0.0115, 0.0115, 0.0165, y1 - y + 0.09, y1 - y + 0.104, BRASS)
    P, Nn, C, T = S.arrays()
    ex = {"uo3d_rest": True, "kind": "belt", "name": "belt", "y": y, "height": height, "knives": knives}
    ex.update(extras or {})
    os.makedirs(os.path.dirname(os.path.abspath(out_glb)), exist_ok=True)
    write_glb(out_glb, P, Nn, C, T, ex)
    return {"glb": out_glb, "triangles": int(len(T)), "vertices": int(len(P)), "y": y, "zc": zc, "height": height,
            "waist_radius_front_m": float(rad(0.0)), "waist_radius_side_m": float(rad(math.pi / 2))}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--body", required=True, help="UO_Body_0x190.glb")
    ap.add_argument("--out", required=True, help="output folder (gets belt.glb)")
    ap.add_argument("--knives", type=int, default=6)
    ap.add_argument("--y", type=float, default=1.20, help="m, height of the middle of the band: 1.20 = under the ribs (the pelvis joint is at 0.98, the navel ~1.10, the chest joint 1.21; the lowest ribs ~1.25)")
    ap.add_argument("--height", type=float, default=0.085, help="m, width of the band (a broad band under the ribs)")
    ap.add_argument("--sheath", type=float, default=0.14, help="m, how far the sheaths hang below the band")
    a = ap.parse_args(argv)
    res = build(a.body, os.path.join(a.out, "belt.glb"), y=a.y, height=a.height, knives=a.knives, sheath=a.sheath)
    print("RESULT_JSON " + json.dumps(res))
    return 0


if __name__ == "__main__":
    sys.exit(main())
