"""uo3d.belt: geometry helpers (the full build needs the UO body .glb, which is not in the repo)."""
import math
import numpy as np

from uo3d import belt


def test_prism_faces_point_outwards_and_have_flat_normals():
    S = belt.Soup()
    n, t, u = belt.frame(0.0, None)
    belt.prism(S, np.array([0.0, 1.0, 0.1]), n, t, u, 0.01, 0.01, 0.01, -0.02, 0.02, belt.BRASS)
    P, N, C, T = S.arrays()
    assert len(T) == 12 and len(P) == 24            # 6 faces, 2 triangles each, flat shading
    c = P.mean(0)
    for tri in T:
        a, b, d = P[tri]
        nrm = np.cross(b - a, d - a)
        assert np.dot(nrm, (a + b + d) / 3 - c) > 0   # every face looks away from the centre


def test_frame_is_orthonormal():
    for th in (-2.0, 0.0, 0.7, 3.0):
        n, t, u = belt.frame(th, None)
        assert abs(np.dot(n, t)) < 1e-9 and abs(np.linalg.norm(n) - 1) < 1e-9 and abs(np.dot(n, u)) < 1e-9
