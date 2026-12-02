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


def body_surfaces(g, x_range=(-0.26, 0.26), y_range=(0.9, 1.62)):
    """front and back depth maps of the body: (gx, gy, Zfront[y, x], Zback[y, x]) (z of the skin, 1 mm cells)"""
    from uo3d import tattoo as T
    gx, gy, Zf = T.front_surface(g, 0.001, x_range, y_range)

    class Flipped:
        pass
    f = Flipped(); f.pos = g.pos * np.array([1.0, 1.0, -1.0]); f.tri = g.tri[:, ::-1]
    _, _, Zb = T.front_surface(f, 0.001, x_range, y_range)
    return gx, gy, Zf, -Zb


def strap(S, surf_maps, pts, width, col, lift=0.007, crest=0.022):
    """a leather ribbon lying on the skin along the (x, y) path pts (front part, then over the shoulder, then the back part).
    pts = ([(x, y), ...] on the front, [(x, y), ...] on the back, from the shoulder down)"""
    gx, gy, Zf, Zb = surf_maps
    cell = gx[1] - gx[0]

    def at(Z, x, y):
        i = int(np.clip(round((x - gx[0]) / cell), 1, len(gx) - 2)); j = int(np.clip(round((y - gy[0]) / cell), 1, len(gy) - 2))
        d = 6
        dzdx = (Z[j, min(i + d, len(gx) - 1)] - Z[j, max(i - d, 0)]) / (2 * d * cell)
        dzdy = (Z[min(j + d, len(gy) - 1), i] - Z[max(j - d, 0), i]) / (2 * d * cell)
        return float(Z[j, i]), dzdx, dzdy

    path = []
    front, back = pts
    for (x, y) in front:
        z, a, b = at(Zf, x, y)
        n = np.array([-a, -b, 1.0]); n /= np.linalg.norm(n)
        path.append((np.array([x, y, z]) + n * lift, n))
    xs, ys = front[-1]
    zf = at(Zf, xs, ys)[0]; xb, yb = back[0]; zb = at(Zb, xb, yb)[0]
    for k in range(1, 4):                                                    # over the top of the shoulder
        f = k / 4.0
        z = zf + (zb - zf) * f
        y = ys + (yb - ys) * f + crest * math.sin(math.pi * f)
        path.append((np.array([xs + (xb - xs) * f, y, z]) + np.array([0.0, lift, 0.0]), np.array([0.0, 1.0, 0.0])))
    for (x, y) in back:
        z, a, b = at(Zb, x, y)
        n = np.array([a, b, -1.0]); n /= np.linalg.norm(n)
        path.append((np.array([x, y, z]) + n * lift, n))
    for k in range(len(path) - 1):
        (p0, n0), (p1, n1) = path[k], path[k + 1]
        d = p1 - p0; d /= max(np.linalg.norm(d), 1e-9)
        l0 = np.cross(n0, d); l0 /= max(np.linalg.norm(l0), 1e-9)
        l1 = np.cross(n1, d); l1 /= max(np.linalg.norm(l1), 1e-9)
        a, b, c, e = p0 - l0 * width / 2, p0 + l0 * width / 2, p1 + l1 * width / 2, p1 - l1 * width / 2
        S.quad(a, b, c, e, col if k % 2 == 0 else LEATHER_LIGHT)
        S.quad(a + n0 * 0.0, e, c, b, col if k % 2 == 0 else LEATHER_LIGHT)        # both sides
    return path


def waist_profile(body, y, band=0.05, bins=96, slope=0.0):
    """radius of the torso skin about the point (0, zc) for bins angles at the height y: (zc, r[bins]) (angle 0 = front)"""
    g = body.g
    tor = np.array([n.split(".")[0].split("-")[0] in ("pelvis", "spine", "chest") for n in body.dom_name])
    m = tor & (np.abs(g.pos[:, 1] - (y + slope * g.pos[:, 0])) < band)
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


def build(body_glb, out_glb, y=1.20, height=0.075, knives=0, pouch_knives=3, thick=0.010, gap=0.006, sheath=0.10, pouch=0.13, tilt=18.0,
          side_bulge=0.03, harness=True, harness_x=0.07, shoulder_x=0.12, strap_w=0.055, extras=None):
    from uo3d.engine import Body
    from uo3d.fromvd import write_glb
    body = Body(body_glb)
    slope = math.tan(math.radians(tilt))              # the band lies in the plane y = y0 + slope * x (higher on the wearer's left, +x)
    zc, th, r = waist_profile(body, y, slope=slope)
    bins = len(th)

    def rad(theta):
        a = (theta + math.pi) / (2 * math.pi) * bins - 0.5
        i0 = int(math.floor(a)) % bins; i1 = (i0 + 1) % bins; f = a - math.floor(a)
        return r[i0] * (1 - f) + r[i1] * f + side_bulge * math.sin(theta) ** 2     # a little wider at the sides: the band runs under the arms

    def surf(theta, off=0.0, yy=0.0):
        n, t, u = frame(theta, None)
        p = np.array([0.0, y + yy, zc]) + n * (rad(theta) + gap + off)
        p[1] += slope * p[0]
        return p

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
    hang = height / 2 + 0.03                           # the hanging things start this far below the middle of the band (straps)
    PAS = [-0.72, 0.72]                                 # one pouch on each hip: UO mirrors directions 0-2 from 4-6, so the item must be left-right symmetric
    SA = [0.30, 0.52, 0.74][:max(knives, 0)]            # single sheaths on the high side
    busy = PAS + SA
    # brass studs
    for k in range(0):
        a = -math.pi + 2 * math.pi * (k + 0.5) / 24
        if abs(a) < 0.34 or 1.05 < abs(a) < 2.9 or any(abs(a - s) < 0.17 for s in busy):
            continue            # no brass at the sides: the plain leather runs under the arms
        n, t, u = frame(a, None)
        prism(S, surf(a, thick), n, t, u, 0.0065, 0.0065, 0.004, -0.0065, 0.0065, BRASS)
    # the buckle at the front: a brass frame round a dark window, with a tongue
    n, t, u = frame(0.0, None)
    o = surf(0.0, thick)
    bw, bh, bar = 0.032, min(0.052, height * 0.9), 0.0095
    prism(S, o, n, t, u, bw, bw, 0.011, -bh / 2, -bh / 2 + bar, BRASS)
    prism(S, o, n, t, u, bw, bw, 0.011, bh / 2 - bar, bh / 2, BRASS)
    prism(S, o + t * (bw - bar / 2), n, t, u, bar / 2, bar / 2, 0.011, -bh / 2, bh / 2, BRASS)
    prism(S, o - t * (bw - bar / 2), n, t, u, bar / 2, bar / 2, 0.011, -bh / 2, bh / 2, BRASS)
    prism(S, o, n, t, u, 0.0045, 0.0045, 0.013, -bh / 2 + bar, bh / 2 - bar, BRASS)           # tongue
    # the free end of the strap lies beside the buckle with a brass tip

    def knife(o, n, t, u, tx, y_sheath_top, sheath_len, handle=0.075):
        """a sheathed knife: tapered sheath ending in a brass chape, wooden handle with a brass guard and pommel above it"""
        y0s = y_sheath_top - sheath_len
        prism(S, o + t * tx, n, t, u, 0.0155, 0.0115, 0.016, y0s, y_sheath_top, SHEATH)
        prism(S, o + t * tx, n, t, u, 0.0125, 0.0095, 0.0185, y0s, y0s + 0.04, BRASS)
        prism(S, o + t * tx, n, t, u, 0.0095, 0.0095, 0.014, y_sheath_top, y_sheath_top + handle, WOOD)
        prism(S, o + t * tx, n, t, u, 0.0235, 0.0235, 0.017, y_sheath_top, y_sheath_top + 0.013, BRASS)
        prism(S, o + t * tx, n, t, u, 0.0115, 0.0115, 0.0165, y_sheath_top + handle, y_sheath_top + handle + 0.013, BRASS)

    # single hanging sheaths (a strap from the band, then the sheath dangling in front of the hip)
    for a in SA:
        n, t, u = frame(a, None)
        o = surf(a, thick) + n * 0.012
        prism(S, surf(a, thick), n, t, u, 0.0075, 0.0075, 0.031, -height / 2 - 0.035, -height / 2 + 0.004, LEATHER)      # strap
        knife(o, n, t, u, 0.0, -height / 2 - 0.028, sheath)
    # the pouch (saszetka) with knife handles sticking out of its top, hung from the band on two straps
    for PA in PAS:
        n, t, u = frame(PA, None)
        base = surf(PA, thick)
        o = base + n * 0.022
        top = -height / 2 - 0.03
        for sx in (-0.03, 0.03):
            prism(S, base + t * sx, n, t, u, 0.0065, 0.0065, 0.044, top - 0.002, -height / 2 + 0.004, LEATHER)
        prism(S, o, n, t, u, 0.055, 0.047, 0.038, top - pouch, top, LEATHER)                          # body
        prism(S, o + n * 0.001, n, t, u, 0.0575, 0.0575, 0.041, top - pouch * 0.5, top - 0.006, LEATHER_LIGHT)   # flap
        prism(S, o + n * 0.004, n, t, u, 0.0095, 0.0095, 0.04, top - pouch * 0.5 - 0.004, top - pouch * 0.5 + 0.01, BRASS)   # clasp
        prism(S, o, n, t, u, 0.055, 0.055, 0.04, top - 0.008, top, BRASS)                               # brass rim of the mouth
        for j in range(max(pouch_knives, 0)):
            tx = (j - (pouch_knives - 1) / 2.0) * 0.026
            prism(S, o + n * 0.004 + t * tx, n, t, u, 0.0,0.0,0.0,0.0,0.0,WOOD) if False else None
            prism(S, o + n * 0.003 + t * tx, n, t, u, 0.0085, 0.0085, 0.013, top, top + 0.078, WOOD)
            prism(S, o + n * 0.002 + t * tx, n, t, u, 0.0105, 0.0105, 0.016, top + 0.078, top + 0.09, BRASS)
    body_maps = body_surfaces(body.g) if harness else None
    for sgn in ((-1, 1) if harness else ()):               # two straps (a V on the chest, a V on the back): symmetric, so the mirrored directions look right too
        maps = body_maps
        yb = lambda x: y + slope * x + height / 2          # the top edge of the band at x
        top_y = 1.505
        front = [(sgn * harness_x + sgn * (shoulder_x - harness_x) * f, yb(sgn * harness_x) + (top_y - yb(sgn * harness_x)) * f) for f in np.linspace(0.0, 1.0, 14)]
        back = [(sgn * shoulder_x + sgn * (harness_x - shoulder_x) * f, top_y + (yb(sgn * harness_x) - top_y) * f) for f in np.linspace(0.0, 1.0, 14)]
        path = strap(S, maps, (front, back), strap_w, LEATHER)
        # brass fittings: a plate where the strap joins the band (front and back), a slide ring in the middle of the chest strap
        for (p, nrm) in (path[0], path[-1]):
            tg = np.cross(nrm, np.array([0.0, 1.0, 0.0])); tg /= max(np.linalg.norm(tg), 1e-9)
            up = np.cross(tg, nrm)
            for sx, sy, hw, hh in ((0, 0, 0.022, 0.016),):
                c = p + nrm * 0.004
                S.quad(c - tg * hw - up * hh, c + tg * hw - up * hh, c + tg * hw + up * hh, c - tg * hw + up * hh, BRASS)
        p, nrm = path[7]
        tg = np.cross(nrm, np.array([0.0, 1.0, 0.0])); tg /= max(np.linalg.norm(tg), 1e-9)
        up = np.cross(tg, nrm)
        c = p + nrm * 0.004
        for hw, hh, col in ((0.021, 0.017, BRASS), (0.012, 0.009, LEATHER)):
            S.quad(c - tg * hw - up * hh, c + tg * hw - up * hh, c + tg * hw + up * hh, c - tg * hw + up * hh, col); c = c + nrm * 0.001
    P, Nn, C, T = S.arrays()
    ex = {"uo3d_rest": True, "kind": "belt", "name": "belt", "y": y, "height": height, "knives": knives, "pouch_knives": pouch_knives, "tilt": tilt}
    ex.update(extras or {})
    os.makedirs(os.path.dirname(os.path.abspath(out_glb)), exist_ok=True)
    write_glb(out_glb, P, Nn, C, T, ex)
    return {"glb": out_glb, "triangles": int(len(T)), "vertices": int(len(P)), "y": y, "zc": zc, "height": height,
            "waist_radius_front_m": float(rad(0.0)), "waist_radius_side_m": float(rad(math.pi / 2))}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--body", required=True, help="UO_Body_0x190.glb")
    ap.add_argument("--out", required=True, help="output folder (gets belt.glb)")
    ap.add_argument("--knives", type=int, default=0, help="single knives in sheaths hanging on the high side")
    ap.add_argument("--pouch-knives", type=int, default=3, help="knife handles sticking out of each pouch (saszetka)")
    ap.add_argument("--pouch", type=float, default=0.13, help="m, height of the pouch")
    ap.add_argument("--no-harness", action="store_true", help="without the chest strap")
    ap.add_argument("--harness-x", type=float, default=0.07, help="m, distance from the middle where the two shoulder straps leave the band")
    ap.add_argument("--shoulder-x", type=float, default=0.12, help="m, distance from the middle where they cross the shoulders")
    ap.add_argument("--side-bulge", type=float, default=0.03, help="m, the band is this much wider at the sides (reaches under the arms)")
    ap.add_argument("--y", type=float, default=1.20, help="m, height of the middle of the band: 1.20 = under the ribs (the pelvis joint is at 0.98, the navel ~1.10, the chest joint 1.21; the lowest ribs ~1.25)")
    ap.add_argument("--height", type=float, default=0.075, help="m, width of the band under the ribs")
    ap.add_argument("--tilt", type=float, default=18.0, help="deg, the band runs aslant: higher on the wearer's left (+), lower on the right; 0 = level")
    ap.add_argument("--sheath", type=float, default=0.10, help="m, length of the hanging sheaths")
    a = ap.parse_args(argv)
    res = build(a.body, os.path.join(a.out, "belt.glb"), y=a.y, height=a.height, knives=a.knives, pouch_knives=a.pouch_knives, sheath=a.sheath, pouch=a.pouch, tilt=a.tilt, side_bulge=a.side_bulge, harness=not a.no_harness, harness_x=a.harness_x, shoulder_x=a.shoulder_x)
    print("RESULT_JSON " + json.dumps(res))
    return 0


if __name__ == "__main__":
    sys.exit(main())
