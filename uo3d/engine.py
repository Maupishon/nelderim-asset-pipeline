"""UO layer renderer without Blender: skin an item onto the UO body (UO_Model3D .glb), render it with the UO camera, write a .vd."""
import math, os, time
import numpy as np

from . import raster as R
from .glbmodel import GLB
from . import statmesh
from . import weapons as wp
from . import vdread
from . import hang

# frames per action of the original body (anim 400); loop actions have 3 extra keys in the .glb that are not UO frames
ACTION_FRAMES = [10, 10, 10, 10, 1, 5, 5, 1, 1, 7, 7, 7, 7, 7, 7, 10, 7, 7, 7, 7, 5, 6, 6, 5, 5, 1, 5, 5, 7, 5, 5, 7, 5, 5, 5]
MOUNTED = {23, 24, 25, 26, 27, 28, 29}
CANVAS = (256, 256)
ANCHOR = (128.5, 192.0)          # measured: the UO anchor is the centre of pixel (128,192) horizontally (IoU 0.879 against the original body)

# z of the lowest / highest point of the ORIGINAL item in the rest pose (m), measured by UO_Model3D (uo_import_item.py)
EXTENTS = {"shirt": (0.999, 1.656), "plate": (0.651, 1.643), "arms": (0.929, 1.694), "pants": (0.057, 1.170),
           "legs": (-0.107, 1.138), "boots": (-0.069, 0.563), "gloves": (0.797, 1.245), "helm": (1.504, 1.903),
           "skirt": (0.026, 1.258), "cloak": (0.095, 1.675), "hair": (1.52, 1.89), "beard": (1.52, 1.72),
           "hat": (1.52, 1.92), "neck": (1.48, 1.64), "robe": (0.026, 1.719), "belt": (1.16, 1.24)}
GAP_BY_KIND = {"shirt": 0.015, "pants": 0.015, "boots": 0.015, "gloves": 0.015, "plate": 0.03, "legs": 0.03, "arms": 0.03,
               "helm": 0.03}
# kind -> (part, allowed joint name patterns). Weight of a joint that is not allowed moves to its nearest allowed ancestor.
PARTS = {
    "chest": ["pelvis", "spine", "chest", "neck", "clavicle", "upper_arm", "forearm"],
    "torso": ["pelvis", "spine", "chest", "neck"],
    "waist": ["pelvis", "spine", "chest", "clavicle.R", "clavicle.L", "neck", "upper_arm.R"],
    "shoulders": ["chest", "upper_arm", "clavicle"],
    "arms": ["upper_arm", "forearm"],
    "gloves": ["forearm", "hand", "finger"],
    "legs": ["pelvis", "thigh", "shin"],
    "boots": ["shin", "foot", "toe"],
    "helm": ["head"], "hair": ["head"], "beard": ["head"], "hat": ["head"],
    "neck": ["neck", "chest", "head"],
    "all": ["pelvis", "spine", "chest", "neck", "head", "clavicle", "upper_arm", "forearm", "hand", "finger", "thigh", "shin", "foot", "toe"],
}
# FOLLOW (UO_Model3D uo_bind_item.py): share of a limb bone's weight that stays on it, the rest goes to its parent; a tuple
# (share, t0, t1) ramps along the bone: `share` up to t0 of its length, 1.0 from t1. "chest": a tunic's hem near the hip follows the
# thigh only 30 %, the rest the pelvis, fully the thigh from 40 % of it down.
FOLLOW = {"chest": {"thigh": (0.3, 0.1, 0.4)}}
FOLLOW_PARENT = {"thigh": "pelvis", "shin": "thigh", "foot": "shin", "hand": "forearm", "forearm": "upper_arm", "upper_arm": "chest"}
KIND_PART = {"shirt": "chest", "plate": "chest", "arms": "arms", "pants": "legs", "legs": "legs", "boots": "boots", "gloves": "gloves",
             "helm": "helm", "hair": "hair", "beard": "beard", "hat": "hat", "neck": "neck", "robe": "all", "skirt": "skirt", "cloak": "cloak", "belt": "waist"}
FIT_KINDS = {"shirt", "plate", "arms", "pants", "legs", "boots", "gloves", "helm"}
RIGID = {"hair", "beard", "hat", "helm"}               # every vertex 100% on the head (UO draws them rigid)
OCCLUDER_JOINTS = ("head", "upper_arm", "forearm", "hand", "finger", "thigh", "shin", "foot", "toe")
TORSO_JOINTS = ("pelvis", "spine", "chest", "neck", "clavicle")


def say(msg):
    print("[uo3d] " + msg, flush=True)


def jbase(name):
    return name.split(".")[0].split("-")[0]


class Body:
    def __init__(self, glb_path):
        self.g = GLB(glb_path)
        g = self.g
        self.names = g.joint_names
        self.parent = []                         # parent joint index (in joint list) or -1
        jn = {j: k for k, j in enumerate(g.joints)}
        for j in g.joints:
            p = g.parent[j]
            while p >= 0 and p not in jn:
                p = g.parent[p]
            self.parent.append(jn[p] if p >= 0 else -1)
        self.headpos = np.array([np.linalg.inv(m)[:3, 3] for m in g.ibm])      # joint head in bind space (glTF)
        # dominant joint of every body vertex -> kind of body part
        dom = g.jnt[np.arange(len(g.jnt)), np.argmax(g.wgt, axis=1)]
        self.dom_name = [self.names[k] for k in dom]
        self.dom = dom
        self.nframes = ACTION_FRAMES
        self.action_names = list(g.anims)
        self.chains = any(n.startswith(("skirt_", "cloak_")) for n in self.names)     # old models: cloth chains; v13+: none (uo3d.hang)
        if "weapon1h.R" in self.names and not g.baked:
            say("UWAGA: model v13+ bez wypieczonych póz (zwykły eksport glTF): do 2 px błędu w ruchu. "
                "Zrób .glb przez Ustawienia → Ciało 3D z pliku .blend (uo3d/body_export.py).")

    def joint_mask(self, patterns):
        return np.array([any(jbase(n) == p or n.startswith(p) for p in patterns) for n in self.names])

    def pose_matrices(self, action, k, sub=0):
        """(world matrices of all nodes, skinning matrices) at UO frame k of an action (sub = extra scene frames)."""
        W = self.g.pose(self.action_names[action], (1 + 3 * k + sub) / 24.0)
        return W, self.g.skin_matrices(W)

    def skin_body(self, SM):
        g = self.g
        P = np.zeros_like(g.pos); N = np.zeros_like(g.nrm); ph = np.c_[g.pos, np.ones(len(g.pos))]
        for k in range(g.jnt.shape[1]):
            w = g.wgt[:, k:k+1]
            M = SM[g.jnt[:, k]]
            P += w * np.einsum("nij,nj->ni", M[:, :3, :], ph)
            N += w * np.einsum("nij,nj->ni", M[:, :3, :3], g.nrm)
        N /= np.maximum(np.linalg.norm(N, axis=1, keepdims=True), 1e-9)
        return P, N


def _rot_xyz(deg):
    rx, ry, rz = (math.radians(float(v)) for v in deg)
    cx, sx, cy, sy, cz, sz = math.cos(rx), math.sin(rx), math.cos(ry), math.sin(ry), math.cos(rz), math.sin(rz)
    Rx = np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]]); Ry = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
    Rz = np.array([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]])
    return Rz @ Ry @ Rx


def apply_adjust(P, N, adj):
    """Manual slot fit after the automatic placement: rotate (deg, about the item's centre), scale (factor), offset (m).
    Axes are glTF: X = character's left->right, Y = up, Z = towards the front."""
    if not adj:
        return P, N
    rot = adj.get("rot") or (0, 0, 0)
    scl = float(adj.get("scl", 1.0) or 1.0)
    off = np.array(adj.get("off") or (0, 0, 0), float)
    if not any(rot) and scl == 1.0 and not off.any():
        return P, N
    c = (P.min(0) + P.max(0)) / 2
    R = _rot_xyz(rot)
    P = (P - c) @ R.T * scl + c + off
    if N is not None:
        N = N @ R.T
    return P, N


def nearest(points, ref, chunk=2000):
    """index and distance of the nearest ref point for each point (brute force, chunked)."""
    out_i = np.zeros(len(points), int); out_d = np.zeros(len(points))
    r2 = (ref ** 2).sum(1)
    for s in range(0, len(points), chunk):
        p = points[s:s+chunk]
        d = (p ** 2).sum(1)[:, None] + r2[None, :] - 2 * p @ ref.T
        i = np.argmin(d, axis=1)
        out_i[s:s+chunk] = i; out_d[s:s+chunk] = np.sqrt(np.maximum(d[np.arange(len(p)), i], 0))
    return out_i, out_d


def pre_rotate(m, deg):
    """orient a model that is not glTF Y-up: rotate the whole mesh (degrees about X, then Y, then Z, right-handed)
    before anything else. A weapon must end up standing along +Y with its hilt at the bottom."""
    rx, ry, rz = (math.radians(float(a)) for a in deg)
    cx, sx, cy, sy, cz, sz = math.cos(rx), math.sin(rx), math.cos(ry), math.sin(ry), math.cos(rz), math.sin(rz)
    Rx = np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]])
    Ry = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
    Rz = np.array([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]])
    R = Rz @ Ry @ Rx
    m.pos = m.pos @ R.T
    m.nrm = m.nrm @ R.T
    return m


def align_long_axis(m):
    """rotate the mesh so its long axis (PCA) stands along +Y with the hilt at the bottom. The hilt end is the end
    nearest to the widest cross-section (the guard); returns the rotation matrix that was applied."""
    P = m.pos
    c = P.mean(0)
    w, V = np.linalg.eigh(np.cov((P - c).T))
    a = V[:, int(np.argmax(w))]                          # long axis
    t = (P - c) @ a
    u = np.cross(a, [0.0, 1.0, 0.0]) if abs(a[1]) < 0.9 else np.cross(a, [1.0, 0.0, 0.0])
    u = u / np.linalg.norm(u)
    v = np.cross(a, u)
    n = 24
    edges = np.linspace(t.min(), t.max(), n + 1)
    best, width = 0, -1.0
    for i in range(n):
        s = (t >= edges[i]) & (t <= edges[i + 1])
        if s.sum() < 3:
            continue
        q = (P[s] - c) - np.outer(t[s], a)
        wd = float(max(np.ptp(q @ u), np.ptp(q @ v)))     # extent of this slab (its own centre, so a curved or tilted blade does not look wide)
        if wd > width:
            width, best = wd, 0.5 * (edges[i] + edges[i + 1])
    if abs(best - t.min()) > abs(best - t.max()):        # the guard is near the max end: that end becomes the hilt
        a = -a
    up = np.array([0.0, 1.0, 0.0])
    v = np.cross(a, up)
    s_, c_ = np.linalg.norm(v), float(a @ up)
    if s_ < 1e-9:
        R = np.eye(3) if c_ > 0 else np.diag([1.0, -1.0, -1.0])
    else:
        k = v / s_
        K = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
        R = np.eye(3) + s_ * K + (1 - c_) * (K @ K)
    # the tip goes to +Y: a (hilt -> tip) must map to +Y
    m.pos = (m.pos - c) @ R.T
    m.nrm = m.nrm @ R.T
    return R


def thin_mask(m, slabs=48):
    """per-vertex 1 on the thin shaft, 0 on wide parts (a staff head, a guard), eased in between.
    The model stands along +Y; a slab is thin when its widest point is within ~2x of the shaft width (the 20th percentile of the
    non-empty slabs: a head that fills a third of the staff would pull a median up to its own width), wide from ~4x."""
    y = m.pos[:, 1]
    c = np.array([np.median(m.pos[:, 0]), np.median(m.pos[:, 2])])
    r = np.sqrt(((m.pos[:, [0, 2]] - c) ** 2).sum(1))
    edges = np.linspace(y.min(), y.max() + 1e-9, slabs + 1)
    idx = np.clip(np.searchsorted(edges, y, side="right") - 1, 0, slabs - 1)
    w = np.array([r[idx == i].max() if (idx == i).any() else 0.0 for i in range(slabs)])
    ref = np.percentile(w[w > 0], 20)
    t = np.clip((4.0 * ref - w) / (2.0 * ref), 0.0, 1.0)                    # 1 = thin slab (<= 2x the shaft), 0 = >= 4x
    t = np.convolve(np.pad(t, 2, mode="edge"), np.ones(5) / 5, mode="valid")  # no steps between slabs
    return t[idx]


def thin_factor(m, k, slabs=48):
    """per-vertex thickening factor: k on the thin shaft, 1 on wide parts, eased in between."""
    return 1.0 + (k - 1.0) * thin_mask(m, slabs)


def fatten(m, k, thin_only=False, head_scale=1.0):
    """scale the two axes perpendicular to the blade (X and Z) by k about the blade axis; Y (length) is untouched.
    thin_only: only the thin shaft (a staff with a wide head keeps its head).
    head_scale: the wide parts (staff head) are scaled by this on top (< 1 = smaller head), the shaft is not."""
    if abs(k - 1.0) < 1e-9 and abs(head_scale - 1.0) < 1e-9:
        return m
    c = m.pos.mean(0)
    f = thin_factor(m, k) if thin_only else k
    if abs(head_scale - 1.0) > 1e-9:
        f = f * (1.0 - (1.0 - head_scale) * (1.0 - thin_mask(m)))
    m.pos[:, 0] = (m.pos[:, 0] - c[0]) * f + c[0]
    m.pos[:, 2] = (m.pos[:, 2] - c[2]) * f + c[2]
    return m


class Item:
    def __init__(self, path, kind, body, turn=0, scale=0.0, skip=(), saturation=1.0, metal=None, shift=(0.0, 0.0, 0.0),
                 motion=None, shield_keys=None, ref=None, roll_deg=None, adjust=None, pre_rot=None, fatten_k=1.0, flip=False, fatten_thin=False, head_scale=1.0):
        self.kind = kind
        self.body = body
        self.rigid = None
        self.cloth = None
        self.cloth_t = None
        self.hang = None
        self.adjust = adjust or {}
        m = statmesh.load(path, skip)
        if pre_rot == "auto":
            align_long_axis(m)
        elif pre_rot and any(abs(float(a)) > 1e-9 for a in pre_rot):
            m = pre_rotate(m, pre_rot)
        if flip:                                             # hilt and tip the wrong way round: turn the model upside down
            m.pos = m.pos * np.array([-1.0, -1.0, 1.0])
            m.nrm = m.nrm * np.array([-1.0, -1.0, 1.0])
        if (fatten_k and abs(float(fatten_k) - 1.0) > 1e-9) or abs(float(head_scale) - 1.0) > 1e-9:
            fatten(m, float(fatten_k or 1.0), fatten_thin, float(head_scale))
        self.mesh = m
        P = m.pos.copy()
        if kind in wp.CLASS_OF_KIND or kind == "shield":
            self._init_held(P, m, kind, turn, scale, motion, shield_keys, ref, roll_deg)
            self.prepare_materials(saturation, metal)
            return
        if kind not in EXTENTS:
            raise ValueError(f"Rodzaj '{kind}' nie jest obsługiwany.")
        if m.extras.get("uo3d_rest"):                       # made from a .vd: already on the body in the rest pose
            P, N = apply_adjust(P, m.nrm.copy(), self.adjust)
            self.scale = 1.0
            self.pos = P; self.nrm = N
            self.tri = m.tri
            if kind in FIT_KINDS and self.adjust.get("fit", True):
                self.fit(GAP_BY_KIND.get(kind, 0.015))
            self.bind_weights()
            self.prepare_materials(saturation, metal)
            return
        lo, hi = EXTENTS[kind]
        # turn about the vertical axis (glTF Y up)
        th = math.radians(turn); c, s = math.cos(th), math.sin(th)
        Rm = np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])
        P = P @ Rm.T; N = m.nrm @ Rm.T
        h0, h1 = np.percentile(P[:, 1], [0.5, 99.5])
        sc = float(scale) if scale and scale > 0 else (hi - lo) / max(h1 - h0, 1e-6)
        P = P * sc
        h0, h1 = np.percentile(P[:, 1], [0.5, 99.5])
        P[:, 1] += lo - h0                                   # lowest point at the original item's height
        # centre sideways and front-back on the body at that height
        g = body.g
        band = (g.pos[:, 1] >= lo) & (g.pos[:, 1] <= hi)
        cx = g.pos[band, 0].mean() if band.any() else 0.0
        cz = g.pos[band, 2].mean() if band.any() else 0.0
        P[:, 0] += cx - (P[:, 0].min() + P[:, 0].max()) / 2 + shift[0]
        P[:, 2] += cz - (P[:, 2].min() + P[:, 2].max()) / 2 + shift[2]
        P[:, 1] += shift[1]
        P, N = apply_adjust(P, N, self.adjust)
        self.scale = sc
        self.pos = P; self.nrm = N
        self.tri = m.tri
        if kind in FIT_KINDS and self.adjust.get("fit", True):
            self.fit(GAP_BY_KIND.get(kind, 0.015))
        self.bind_weights()
        self.prepare_materials(saturation, metal)

    def _init_held(self, P, m, kind, turn, scale, motion, shield_keys, ref, roll_deg):
        """weapons (rigid on the weapon bone of their class) and shields (rigid on shield.L)."""
        th = math.radians(turn); c, s = math.cos(th), math.sin(th)
        Rm = np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])
        P = P @ Rm.T; N = m.nrm @ Rm.T
        length = max(P[:, 1].max() - P[:, 1].min(), 1e-6)
        self.raw_nrm = N.copy()
        if kind == "shield":
            if not shield_keys:
                raise ValueError("Brak danych tarczy (pipeline/uo_shield_keys.py projektu UO_Model3D).")
            self.rigid = wp.Shield(self.body, shield_keys)
            sc = float(scale) if scale and scale > 0 else 0.55 / length          # a heater shield is about 55 cm tall
            P = P * sc
            Q = self.rigid.place(P)
        else:
            if not motion:
                raise ValueError("Brak pliku pipeline/weapon_motion.json projektu UO_Model3D (potrzebny do broni).")
            self.rigid = wp.Weapon(self.body, motion, wp.CLASS_OF_KIND[kind])
            sc = float(scale) if scale and scale > 0 else self.rigid.class_length() / length
            P = P * sc
            Q = self.rigid.place(P, ref=ref, roll_deg=roll_deg)
        Q, _ = apply_adjust(Q, None, self.adjust)
        self.raw_pos = P.copy()                                  # upright, butt lowest, scaled: the paperdoll gump (uo3d.gump)
        self.scale = sc
        # normals follow the same rotation as the vertices (place() is rigid): recompute from the geometry
        self.pos = Q
        self.nrm = N
        self.tri = m.tri
        self.nrm = _vertex_normals(Q, m.tri)
        self.jnt = np.zeros((len(Q), 4), int); self.wgt = np.zeros((len(Q), 4)); self.wgt[:, 0] = 1.0
        self.worn = set()

    # ---- keep the item out of the body (rest pose); smooth push like uo_fit_item.py but simpler
    def fit(self, gap, iters=6):
        g = self.body.g
        nb = [np.concatenate([self.tri[:, a], self.tri[:, b]]) for a, b in ((0, 1), (1, 2), (2, 0))]
        src = np.concatenate([self.tri[:, 1], self.tri[:, 2], self.tri[:, 0]])
        dst = np.concatenate([self.tri[:, 0], self.tri[:, 1], self.tri[:, 2]])
        cnt = np.maximum(np.bincount(np.concatenate([src, dst]), minlength=len(self.pos)), 1).astype(float)
        for _ in range(iters):
            ni, nd = nearest(self.pos, g.pos)
            n = g.nrm[ni]
            d = ((self.pos - g.pos[ni]) * n).sum(1)
            push = np.where((nd < 0.15) & (d < gap), gap - d, 0.0)
            if push.max() < 0.002:
                break
            vec = n * push[:, None]
            for _ in range(8):                                   # spread the push over the neighbourhood (no bumps)
                acc = vec.copy()
                np.add.at(acc, dst, vec[src]); np.add.at(acc, src, vec[dst])
                sm = acc / (cnt[:, None] + 1)
                vec = 0.5 * vec + 0.5 * sm
                along = (vec * n).sum(1)                         # never less than the push the vertex itself needs
                vec = vec + n * np.maximum(push - along, 0)[:, None]
            self.pos = self.pos + vec

    def bind_weights(self):
        b = self.body; g = b.g
        kind = self.kind
        J = len(b.names)
        if kind in RIGID:
            W = np.zeros((len(self.pos), J)); W[:, b.names.index("head")] = 1.0
        else:
            ni, nd = nearest(self.pos, g.pos)
            # weights of the nearest 3 body vertices
            W = np.zeros((len(self.pos), J))
            near3 = self._near_k(3)
            for kk in range(near3[0].shape[1]):
                idx = near3[0][:, kk]; wt = 1.0 / (near3[1][:, kk] + 0.01)
                for c in range(g.jnt.shape[1]):
                    np.add.at(W, (np.arange(len(W)), g.jnt[idx, c]), wt * g.wgt[idx, c])
            W /= np.maximum(W.sum(1, keepdims=True), 1e-9)
            part = KIND_PART[kind]
            if not b.chains and kind in ("robe", "skirt", "cloak"):
                # v13+: the hanging part follows the pelvis (legs' weight goes to it), the legs push it out per frame (uo3d.hang)
                legs = [b.names.index(n) if n in b.names else None for n in hang.LEG_BONES]
                leg_w = np.stack([W[:, j] if j is not None else np.zeros(len(W)) for j in legs], 1)
                W = self.restrict(W, ["pelvis", "spine", "chest", "neck", "head", "clavicle", "upper_arm", "forearm"])
                self.hang = hang.Hang(b, self.pos, "cloak" if kind == "cloak" else "robe", leg_w)
            elif part in ("skirt", "cloak"):
                W = self.cloth_weights(part, W)
            elif kind == "robe":
                W = self.cloth_weights("skirt", W, base=["pelvis", "spine", "chest", "neck", "clavicle", "upper_arm", "forearm", "thigh", "shin"],
                                       sleeves=True)
            else:
                fol = FOLLOW.get(part, {})
                W = self.restrict(W, PARTS[part] + list(fol))
                W = self.follow(W, fol)
        # keep the 4 strongest
        top = np.argsort(-W, axis=1)[:, :4]
        wv = np.take_along_axis(W, top, 1)
        wv /= np.maximum(wv.sum(1, keepdims=True), 1e-9)
        self.jnt = top; self.wgt = wv
        # which body parts this item is skinned to (they never hide it)
        used = np.unique(top[wv > 0.2])
        self.worn = set(jbase(b.names[k]) for k in used)

    def follow(self, W, fol):
        """FOLLOW: move part of a limb bone's weight to its parent bone (ramp along the bone)"""
        b = self.body
        for base, f in fol.items():
            for j, nm in enumerate(b.names):
                if jbase(nm) != base:
                    continue
                side = nm[len(base):]
                par = FOLLOW_PARENT[base] + ("" if FOLLOW_PARENT[base] in ("pelvis", "chest") else side)
                if par not in b.names:
                    continue
                pj = b.names.index(par)
                if isinstance(f, tuple):
                    h = b.headpos[j]
                    bone = b.g.bones.get(nm)
                    if bone:
                        t_ = np.array(bone["tail"])
                    else:
                        ch = [k for k, p in enumerate(b.parent) if p == j]
                        t_ = b.headpos[ch[0]] if ch else h + np.array([0.0, -0.4, 0.0])
                    ab = t_ - h
                    t = ((self.pos - h) @ ab) / max(float(ab @ ab), 1e-12)
                    share = f[0] + (1.0 - f[0]) * np.clip((t - f[1]) / max(f[2] - f[1], 1e-6), 0, 1)
                else:
                    share = np.full(len(W), float(f))
                mv = W[:, j] * (1 - share)
                W[:, j] -= mv
                W[:, pj] += mv
        return W

    def _near_k(self, k):
        g = self.body.g; pts = self.pos
        idx = np.zeros((len(pts), k), int); dist = np.zeros((len(pts), k))
        r2 = (g.pos ** 2).sum(1)
        for s in range(0, len(pts), 2000):
            p = pts[s:s+2000]
            d = (p ** 2).sum(1)[:, None] + r2[None, :] - 2 * p @ g.pos.T
            part = np.argpartition(d, k, axis=1)[:, :k]
            dd = np.take_along_axis(d, part, 1)
            o = np.argsort(dd, axis=1)
            idx[s:s+2000] = np.take_along_axis(part, o, 1); dist[s:s+2000] = np.sqrt(np.maximum(np.take_along_axis(dd, o, 1), 0))
        return idx, dist

    def restrict(self, W, patterns):
        b = self.body
        allowed = b.joint_mask(patterns)
        remap = np.arange(len(b.names))
        for j in range(len(b.names)):
            k = j
            while k >= 0 and not allowed[k]:
                k = b.parent[k]
            remap[j] = k
        out = np.zeros_like(W)
        for j in range(W.shape[1]):
            if remap[j] >= 0:
                out[:, remap[j]] += W[:, j]
        s = out.sum(1)
        bad = s < 1e-6
        if bad.any():                                     # nothing allowed near: use the first allowed joint
            out[bad, np.flatnonzero(allowed)[0]] = 1.0
        return out / np.maximum(out.sum(1, keepdims=True), 1e-9)

    def cloth_weights(self, part, W_body, base=None, sleeves=False):
        """skirt / cloak: follow the cloth chains of the model (skirt_K_S / cloak_K_S) by distance; above the chains: the body."""
        b = self.body
        pref = part + "_"
        ch = [k for k, n in enumerate(b.names) if n.startswith(pref)]
        if not ch:
            return self.restrict(W_body, PARTS["all"])
        hp = b.headpos[ch]
        top = hp[:, 1].max()
        band = 0.25
        Wc = np.zeros_like(W_body)
        d = np.linalg.norm(self.pos[:, None, :] - hp[None, :, :], axis=2)
        near = np.argsort(d, axis=1)[:, :3]
        wt = 1.0 / (np.take_along_axis(d, near, 1) + 0.02)
        for c in range(3):
            np.add.at(Wc, (np.arange(len(Wc)), np.array(ch)[near[:, c]]), wt[:, c])
        Wc /= np.maximum(Wc.sum(1, keepdims=True), 1e-9)
        t = np.clip((top - self.pos[:, 1]) / band, 0, 1)[:, None]
        if sleeves:                                        # robe sleeves always follow the arms
            arm = self.body.joint_mask(["upper_arm", "forearm", "hand", "finger", "clavicle"])
            t = t * (1 - np.clip((W_body[:, arm].sum(1)) * 2, 0, 1))[:, None]
        Wb = self.restrict(W_body, base or (["pelvis", "spine", "chest", "neck", "clavicle"] if part == "cloak" else ["pelvis", "spine"]))
        self.cloth_t = t[:, 0].copy()
        return (1 - t) * Wb + t * Wc

    def prepare_materials(self, saturation, metal):
        self.saturation = saturation
        self.metal = metal

    def pose(self, action, k, W, SM):
        """vertices and normals at a UO frame: rigid bone (weapon, shield), cloth simulation, or linear blend skinning."""
        if self.rigid is not None:
            M = self.rigid.matrix(W, self.rigid.basis(action, k))
            return self.pos @ M[:3, :3].T + M[:3, 3], self.nrm @ M[:3, :3].T
        P, N = self.skin(SM)
        if self.cloth is not None and (action, k) in self.cloth:
            t = self.cloth_t
            P = P + (self.cloth[(action, k)] - P) * t[:, None]
        if self.hang is not None:
            P = P + self.hang.displacement(action, k, SM)
        return P, N

    def skin(self, SM):
        P = np.zeros_like(self.pos); N = np.zeros_like(self.nrm)
        ph = np.c_[self.pos, np.ones(len(self.pos))]
        for k in range(4):
            w = self.wgt[:, k:k+1]
            M = SM[self.jnt[:, k]]
            P += w * np.einsum("nij,nj->ni", M[:, :3, :], ph)
            N += w * np.einsum("nij,nj->ni", M[:, :3, :3], self.nrm)
        N /= np.maximum(np.linalg.norm(N, axis=1, keepdims=True), 1e-9)
        return P, N


def _vertex_normals(P, tri):
    a, b, c = P[tri[:, 0]], P[tri[:, 1]], P[tri[:, 2]]
    fn = np.cross(b - a, c - a)
    acc = np.zeros_like(P)
    for k in range(3):
        np.add.at(acc, tri[:, k], fn)
    return acc / np.maximum(np.linalg.norm(acc, axis=1, keepdims=True), 1e-12)


def shade(item, tid, W, H, xy, nrm_view, direction=None):
    """RGBA uint8 image of the item pixels (UO look: albedo x (0.08 + 0.92 * max(N.L, 0)); light at the camera)."""
    m = item.mesh
    ys, xs = np.nonzero(tid >= 0)
    t = tid[ys, xs]
    tri = item.tri[t]
    a, b, c = xy[tri[:, 0]], xy[tri[:, 1]], xy[tri[:, 2]]
    fx, fy = xs + 0.5, ys + 0.5
    ar = (b[:, 0]-a[:, 0])*(c[:, 1]-a[:, 1]) - (c[:, 0]-a[:, 0])*(b[:, 1]-a[:, 1])
    ar = np.where(np.abs(ar) < 1e-12, 1e-12, ar)
    w0 = ((b[:, 0]-fx)*(c[:, 1]-fy) - (c[:, 0]-fx)*(b[:, 1]-fy)) / ar
    w1 = ((c[:, 0]-fx)*(a[:, 1]-fy) - (a[:, 0]-fx)*(c[:, 1]-fy)) / ar
    w2 = 1 - w0 - w1
    n = w0[:, None]*nrm_view[tri[:, 0]] + w1[:, None]*nrm_view[tri[:, 1]] + w2[:, None]*nrm_view[tri[:, 2]]
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-9)
    # two-sided: flip the normal when it faces away from the camera
    L = np.array([0.0, -math.cos(R.ELEV), math.sin(R.ELEV)])
    ndl = n @ L
    ndl = np.abs(ndl)
    uv = w0[:, None]*m.uv[tri[:, 0]] + w1[:, None]*m.uv[tri[:, 1]] + w2[:, None]*m.uv[tri[:, 2]]
    col = np.ones((len(t), 4))
    mat_id = m.mat_of_tri[t]
    for mi in np.unique(mat_id):
        sel = mat_id == mi
        mat = m.mats[mi]
        cc = np.tile(mat.color, (sel.sum(), 1))
        if mat.tex is not None:
            th, tw = mat.tex.shape[:2]
            u = np.mod(uv[sel, 0], 1.0); v = np.mod(uv[sel, 1], 1.0)
            cc = cc * mat.tex[np.minimum((v*th).astype(int), th-1), np.minimum((u*tw).astype(int), tw-1)]
        col[sel] = cc
    if m.vcol is not None:
        vc = w0[:, None]*m.vcol[tri[:, 0]] + w1[:, None]*m.vcol[tri[:, 1]] + w2[:, None]*m.vcol[tri[:, 2]]
        col = col * vc
    rgb = col[:, :3]
    if item.saturation != 1.0:
        grey = rgb.mean(1, keepdims=True)
        rgb = grey + (rgb - grey) * item.saturation
    rgb = np.clip(rgb, 0.02, 0.98)
    lit = 0.08 + 0.92 * ndl
    metal = item.metal
    if metal is None:
        metal = np.array([m.mats[i].metal >= 0.5 for i in mat_id])
    spec = np.where(metal, ndl ** 16, 0.0)
    out = np.clip(rgb * lit[:, None] + (rgb * spec[:, None]), 0, 1)
    img = np.zeros((H, W, 4), np.uint8)
    img[ys, xs, :3] = (out ** (1/1.0) * 255 + 0.5).astype(np.uint8)
    img[ys, xs, 3] = np.where(col[:, 3] >= 0.5, 255, 0)
    return img


def outline(img, factor, floor=0):
    """darken the pixels on the silhouette edge (UO-style 1 px outline); `floor` (0-255): the edge is never darker than this per
    channel (a black item gets a soft dark-grey rim instead of a hole-like black line, UO_Model3D EDGE_FLOOR, e.g. 24)."""
    if factor >= 1.0:
        return img
    a = img[..., 3] > 0
    p = np.pad(a, 1)
    inner = p[1:-1, 1:-1] & p[:-2, 1:-1] & p[2:, 1:-1] & p[1:-1, :-2] & p[1:-1, 2:]
    edge = a & ~inner
    img = img.copy()
    img[edge, :3] = (img[edge, :3] * factor).astype(np.uint8)
    if floor > 0:
        img[edge, :3] = np.maximum(img[edge, :3], int(floor))
    return img


def contrast(img, k, pivot=0.49):
    """contrast curve on the item's own pixels: rgb = pivot + k (rgb - pivot). UO robes are painted with dark creases and bright
    lights: brightness spread in the sleeves 31 -> 45 (k 1.5) -> 52 (k 1.8), original robe 469: 54 (UO_Model3D uo_contrast)."""
    if abs(k - 1.0) < 1e-6:
        return img
    a = img[..., 3] > 0
    img = img.copy()
    rgb = img[a, :3].astype(np.float32) / 255.0
    img[a, :3] = (np.clip(pivot + k * (rgb - pivot), 0, 1) * 255 + 0.5).astype(np.uint8)
    return img


def _erode(m, n):
    return ~_dilate(~m, n) if n > 0 else m


def _near(src, width):
    """(1 - d / width)^2 within `width` px of the mask `src` (d = 8-neighbour ring distance), 0 farther away"""
    out = np.zeros(src.shape, np.float32)
    if not src.any():
        return out
    reach = src.copy()
    out[src] = 1.0
    for r in range(1, int(np.ceil(width)) + 1):
        p = np.pad(reach, 1)
        nxt = reach.copy()
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                nxt |= p[1 + dy:p.shape[0] - 1 + dy, 1 + dx:p.shape[1] - 1 + dx]
        ring = nxt & ~reach
        out[ring] = max(0.0, 1.0 - r / width) ** 2
        reach = nxt
    return out


def contact_shade(img, hidden, s, width):
    """smooth contact shadow of the body parts in front of the item: item pixels within `width` px of what the body hides are darkened
    by up to `s` (UO_Model3D uo_shade_body). hidden = item pixels the body removed."""
    if s <= 0 or not hidden.any():
        return img
    a = img[..., 3] > 0
    f = 1.0 - s * _near(hidden, width)
    img = img.copy()
    img[a, :3] = (img[a, :3] * f[a][:, None]).astype(np.uint8)
    return img


def smooth_alpha(img, passes=1):
    """smooth a ragged silhouette (saw teeth, 1 px spikes and notches): a pixel is kept when at least 5 of the 9 pixels
    around it (itself included) are opaque. Pixels that appear take the mean colour of their opaque neighbours."""
    img = img.copy()
    for _ in range(int(passes)):
        a = img[..., 3] > 0
        p = np.pad(a.astype(np.int16), 1)
        cnt = sum(p[1 + dy:p.shape[0] - 1 + dy, 1 + dx:p.shape[1] - 1 + dx] for dy in (-1, 0, 1) for dx in (-1, 0, 1))
        new = cnt >= 5
        gained = new & ~a
        if gained.any():
            pc = np.pad(img[..., :3].astype(np.float32) * a[..., None], ((1, 1), (1, 1), (0, 0)))
            s = sum(pc[1 + dy:pc.shape[0] - 1 + dy, 1 + dx:pc.shape[1] - 1 + dx] for dy in (-1, 0, 1) for dx in (-1, 0, 1))
            cn = np.maximum(cnt, 1)                  # the pixel itself is not opaque, so cnt = opaque neighbours
            img[gained, :3] = (s[gained] / cn[gained][:, None]).astype(np.uint8)
            img[gained, 3] = 255
        img[a & ~new, 3] = 0
        img[a & ~new, :3] = 0
    return img


def lift_dark(img, floor):
    """no near-black pixels: every opaque pixel gets at least `floor` in each channel (edges of a dark item stay visible)."""
    if floor <= 0:
        return img
    a = img[..., 3] > 0
    img = img.copy()
    img[a, :3] = np.maximum(img[a, :3], int(floor))
    return img


def clean(img, fill=4, min_piece=8):
    """fill tiny holes, drop tiny detached bits (needs scipy for the second; skipped without it)."""
    a = img[..., 3] > 0
    try:
        from scipy import ndimage as ndi
    except Exception:  # noqa: BLE001
        return img
    if fill:
        holes = ndi.binary_fill_holes(a) & ~a
        lab, n = ndi.label(holes)
        if n:
            sizes = ndi.sum(holes, lab, range(1, n+1))
            for i, sz in enumerate(sizes, 1):
                if sz <= fill:
                    m = lab == i
                    k = ndi.binary_dilation(m) & a
                    if k.any():
                        img[m, :3] = img[k, :3].mean(0).astype(np.uint8); img[m, 3] = 255
    a = img[..., 3] > 0
    if min_piece:
        lab, n = ndi.label(a)
        if n > 1:
            sizes = ndi.sum(a, lab, range(1, n+1))
            keep = int(np.argmax(sizes)) + 1
            for i, sz in enumerate(sizes, 1):
                if i != keep and sz < min_piece:
                    img[lab == i] = 0
    return img


def _dilate(m, n=1):
    for _ in range(n):
        p = np.pad(m, 1)
        m = m | p[:-2, 1:-1] | p[2:, 1:-1] | p[1:-1, :-2] | p[1:-1, 2:]
    return m


HORSE_ACTION = {23: 0, 24: 1, 25: 2, 26: 2, 27: 2, 28: 2, 29: 2}      # rider action -> action of the horse sprite (walk, run, stand)


# per-item render options (UO_Model3D render_uo_layer.py scene properties of the same names, measured there):
#   contrast / contrast_pivot  uo_contrast: curve on the item's pixels (robe / skirt default 1.5)
#   edge_floor                 uo_edge_floor: the outline is never darker than this (0-255; 24 for black items)
#   hide_erode                 uo_hide_erode: hands and head hide the item this many px less (fewer skin holes at cuffs and collar; 1 for robes)
#   legs_under                 uo_legs_under: the legs never hide the item (a long robe)
#   shade_body / shade_width   uo_shade_body: contact shadow next to the body parts that hide the item (0..1, px)
#   own_side / occlude_torso   a decal on ONE limb (tattoo): only the limbs of that side ("R" / "L") are the item's own and do not hide it,
#                              the other limbs and (occlude_torso) the torso hide it - the far arm does not show through the body
RENDER_DEFAULTS = dict(contrast=1.0, contrast_pivot=0.49, edge_floor=0, hide_erode=0, legs_under=False, shade_body=0.0, shade_width=3.0,
                       own_side="", occlude_torso=False)
KIND_RENDER = {"robe": dict(contrast=1.5), "skirt": dict(contrast=1.5)}
HANDHEAD = ("hand", "finger", "head")
LEGS = ("thigh", "shin", "foot", "toe")


def render_options(kind, opts=None):
    o = dict(RENDER_DEFAULTS)
    o.update(KIND_RENDER.get(kind, {}))
    o.update({k: v for k, v in (opts or {}).items() if v is not None and k in RENDER_DEFAULTS})
    return o


class FrameRenderer:
    """Renders single frames of the item layer (shared by the full render and the live previews of the app)."""

    def __init__(self, body, item, margin=0.01, outline_f=0.38, body_masks=None, horse_masks=None, smooth=0, min_dark=0, opts=None):
        self.body, self.item = body, item
        self.smooth, self.min_dark = smooth, min_dark
        self.margin, self.outline_f = margin, outline_f
        self.body_masks, self.horse_masks = body_masks, horse_masks
        self.o = render_options(item.kind, opts)
        g = body.g
        joints = [j for j in OCCLUDER_JOINTS if not (self.o["legs_under"] and j in LEGS)]
        occl = body.joint_mask(joints)
        worn = item.worn
        side = self.o["own_side"]
        if side:                                                   # own limbs: worn joints of that side only
            occ_vert = np.array([occl[j] and not (jbase(body.names[j]) in worn and body.names[j].endswith("." + side)) for j in body.dom])
        else:
            occ_vert = np.array([jbase(body.names[j]) not in worn and occl[j] for j in body.dom])
        hh_vert = np.array([jbase(body.names[j]) in HANDHEAD for j in body.dom])
        torso_vert = np.array([body.names[j].split(".")[0] in TORSO_JOINTS for j in body.dom])
        if self.o["hide_erode"] > 0:                               # hands / head are rastered apart: their hiding area is shrunk
            self.occ_tri = g.tri[(occ_vert & ~hh_vert)[g.tri].all(1)]
            self.hh_tri = g.tri[(occ_vert & hh_vert)[g.tri].all(1)]
        else:
            self.occ_tri = g.tri[occ_vert[g.tri].all(1)]
            self.hh_tri = None
        self.tors_tri = g.tri[torso_vert[g.tri].all(1)]
        if self.o["occlude_torso"]:
            self.occ_tri = np.concatenate([self.occ_tri, self.tors_tri])
        self.pelvis = body.names.index("pelvis")

    def posed(self, a, k):
        Wp, SM = self.body.pose_matrices(a, k)
        Pb, Nb = self.body.skin_body(SM)
        Pi, Ni = self.item.pose(a, k, Wp, SM)
        return Wp, Pb, Nb, Pi, Ni

    def frame(self, a, k, d, posed=None, poke=False):
        """-> (RGBA canvas 256x256 uint8, poke pixel count or None)"""
        W, H = CANVAS
        g = self.body.g
        Wp, Pb, Nb, Pi, Ni = posed or self.posed(a, k)
        xyb, zb = R.camera(Pb, d, CANVAS, ANCHOR)
        xyi, zi = R.camera(Pi, d, CANVAS, ANCHOR)
        tid, dep = R.raster(xyi, zi, self.item.tri, W, H)
        if not (tid >= 0).any():
            return np.zeros((H, W, 4), np.uint8), (0 if poke else None)
        img = shade(self.item, tid, W, H, xyi, R.rotate_normals(Ni, d))
        _, bdep = R.raster(xyb, zb, self.occ_tri, W, H)
        hide = bdep < dep - self.margin
        if self.hh_tri is not None and len(self.hh_tri):
            _, hdep = R.raster(xyb, zb, self.hh_tri, W, H)
            hide |= _erode(hdep < dep - self.margin, int(self.o["hide_erode"]))
        if self.item.kind == "cloak":
            _, tdep = R.raster(xyb, zb, self.tors_tri, W, H)
            hide |= tdep < dep - 0.12
        ob = self.body_masks.get((a, d)) if self.body_masks else None
        if ob is not None and k < len(ob):
            hide = _dilate(hide, 1) & ob[k]
        if self.horse_masks and a in HORSE_ACTION:
            hm = self.horse_masks.get((HORSE_ACTION[a], d))
            if hm:
                hmk = hm[min(k, len(hm) - 1)]
                pel = Wp[g.joints[self.pelvis]][:3, 3]
                pelz = float(R.camera(pel[None, :], d, CANVAS, ANCHOR)[1][0])
                behind = hmk & (dep >= pelz - 0.02)
                if ob is not None and k < len(ob):
                    behind &= ~_dilate(ob[k], 2)
                hide = hide | behind
        npoke = None
        if poke:                                                  # body (any part) poking through the item
            _, adep = R.raster(xyb, zb, g.tri, W, H)
            npoke = int(((adep < dep - 0.003) & (tid >= 0)).sum())
        o = self.o
        hidden = hide & (img[..., 3] > 0)
        img[hide] = 0
        img = contact_shade(img, hidden, float(o["shade_body"]), float(o["shade_width"]))
        if self.smooth:
            img = smooth_alpha(img, self.smooth)
        img = contrast(outline(img, self.outline_f, int(o["edge_floor"])), float(o["contrast"]), float(o["contrast_pivot"]))
        img = lift_dark(clean(img), self.min_dark)
        return img, npoke


def render_layer(body, item, actions, out_path, outline_f=0.38, margin=0.01, progress=None, body_masks=None, horse_masks=None,
                 cloth_sim=None, smooth=0, min_dark=0, opts=None):
    """Render the item layer of every (action, direction, frame) to a .vd.
    body_masks: {(action, dir): [bool mask]} silhouettes of the original body (anim 400): the body hides the item exactly along them (EXACT_BODY).
    horse_masks: same for the original horse (mounted actions): the horse hides the part of the item behind the saddle."""
    from .vdwrite import write_vd
    fr = FrameRenderer(body, item, margin, outline_f, body_masks, horse_masks, smooth, min_dark, opts)
    blocks = {}
    total = sum(5 * ACTION_FRAMES[a] for a in actions); done = 0; t0 = time.time()
    for a in actions:
        if cloth_sim is not None:
            cloth_sim(a)
        for k in range(ACTION_FRAMES[a]):
            posed = fr.posed(a, k)
            for d in range(5):
                img, _ = fr.frame(a, k, d, posed)
                blocks.setdefault((a, d), []).append(img)
                done += 1
            if progress:
                progress(done, total)
    write_vd(out_path, blocks, anim_type=2, anchor=(128, 192))
    say(f"zapisano {out_path} ({done} klatek, {time.time()-t0:.0f} s)")
    return blocks
