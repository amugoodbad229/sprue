"""Does the way up that `strong` picks from the shape alone hold when the part is really clamped and loaded?

First eight parts, held and pushed the way they are used. Then these and all STL files that are named, each held by one of its flat
faces and pushed somewhere else, six times by chance. For that load the strength is computed for each way up; 100 is the best any flat
face gives. `strong` does not know the load.

    uv run python scripts/strength.py [part.stl ...]
"""
import sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np

from sprue import mesh, setup, strong


def blocks(*rows):
    """The surface of several boxes as one solid."""
    ends = [sorted({corner[k] for row in rows for corner in row}) for k in range(3)]
    out = []
    for i in np.ndindex(*(len(e) - 1 for e in ends)):
        low, high = np.array([ends[k][i[k]] for k in range(3)]), np.array([ends[k][i[k] + 1] for k in range(3)])
        if any((low >= a).all() and (high <= b).all() for a, b in np.array(rows, float)):
            out.append(mesh.box(low, high))
    faces = np.concatenate(out).reshape(-1, 6, 3)
    _, which, count = np.unique(np.round(faces.min(1) + faces.max(1), 4), axis=0, return_inverse=True, return_counts=True)
    return faces[count[which.ravel()] == 1].reshape(-1, 3, 3)


def load(hold, push, way):
    """`hold` and `push` say which points, by their place between 0 and 1 along each axis."""
    def case(p):
        q = (p - p.min(0)) / np.ptp(p, axis=0)
        f, on = np.zeros_like(p), push(q.T)
        f[on] = np.array(way, float) / on.sum()
        return f, hold(q.T)
    return case


low = lambda k: lambda q: q[k] < 1e-6
top = lambda k: lambda q: q[k] > 1 - 1e-6
PARTS = {
    "wall bracket, weight on its arm": (blocks(((0, 0, 0), (60, 20, 5)), ((0, 0, 0), (5, 20, 60))), low(0), top(0), (0, 0, -1)),
    "coat hook, coat on its tip": (blocks(((0, 0, 0), (5, 20, 80)), ((0, 0, 0), (40, 20, 6)), ((35, 0, 0), (40, 20, 25))), low(0), top(0), (0, 0, -1)),
    "foot with a post, pushed at the top": (blocks(((0, 0, 0), (60, 30, 5)), ((27, 0, 0), (33, 30, 50))), low(2), top(2), (1, 0, 0)),
    "lever, pushed at its end": (blocks(((0, 0, 0), (100, 12, 6))), low(0), top(0), (0, 0, 1)),
    "snap clip, bent open": (blocks(((0, 0, 0), (40, 10, 4)), ((0, 0, 0), (4, 10, 24)), ((0, 0, 20), (40, 10, 24))), lambda q: q[2] < 1e-6, lambda q: (q[0] > 1 - 1e-6) & (q[2] > 0.8), (0, 0, 1)),
    "box, side wall pushed out": (blocks(((0, 0, 0), (80, 50, 3)), ((0, 0, 0), (3, 50, 30)), ((77, 0, 0), (80, 50, 30)), ((0, 0, 0), (80, 3, 30)), ((0, 47, 0), (80, 50, 30))), low(2), lambda q: (q[1] < 1e-6) & (q[2] > 0.9) & (abs(q[0] - 0.5) < 0.2), (0, -1, 0)),
    "shelf arm with a rib, weight at its end": (blocks(((0, 0, 0), (6, 40, 60)), ((0, 0, 54), (80, 40, 60)), ((0, 18, 20), (40, 22, 60))), low(0), top(0), (0, 0, -1)),
    "drawer pull, pulled in the middle": (blocks(((0, 0, 0), (8, 12, 30)), ((92, 0, 0), (100, 12, 30)), ((0, 0, 22), (100, 12, 30))), low(2), lambda q: (q[2] > 1 - 1e-6) & (abs(q[0] - 0.5) < 0.1), (0, 0, 1)),
}


def chance(job):
    """Mean over six loads: (any way up, least support, strongest, the best one way up for all six)."""
    seed, tris = job
    ways, foot = setup._feet(tris)
    ways = np.unique(np.round(ways[(foot > 1) & (foot >= 0.05 * foot.max())], 6) + 0.0, axis=0)
    if len(ways) < 2:
        return None  # nothing to choose from
    rng, size, real = np.random.default_rng(seed), np.ptp(tris, axis=(0, 1)).max(), []
    for _ in range(6):
        way, by, spot = rng.normal(size=3), ways[rng.integers(len(ways))], rng.random()

        def case(p):
            deep = p @ by
            held = deep > deep.max() - 0.03 * size
            far = np.linalg.norm(p - p[held].mean(0), axis=1)
            far = np.flatnonzero(far > 0.5 * far.max())
            on = (np.linalg.norm(p - p[far[int(spot * len(far))]], axis=1) < 0.12 * size) & ~held
            return np.outer(on / max(on.sum(), 1), way), held
        real.append(strong.kept(strong.stresses(tris, 1500, case), -ways))
    real = np.array(real)
    real /= real.max(1, keepdims=True)
    of = lambda turn: real[:, (ways @ -turn[2]).argmax()].mean()
    least = -ways[setup.need(tris)(-ways).argmin()]
    return real.mean(), of(setup._down(-least)), of(setup.strongest(tris, strong.stresses(tris))), real.mean(0).max()


def main():
    rows = []
    for name, (tris, hold, push, way) in PARTS.items():
        real = strong.stresses(tris, 4000, load(hold, push, way))
        ways, foot = setup._feet(tris)
        all_ = strong.kept(real, -ways[foot > 1])
        turns = {"strongest": setup.strongest(tris, strong.stresses(tris)), "least support": setup.best(tris)}
        rows.append([100 * strong.kept(real, turn[2])[0] / all_.max() for turn in turns.values()] + [100 * all_.min() / all_.max()])
        print(f"{name:42s} strongest {rows[-1][0]:4.0f}   least support {rows[-1][1]:4.0f}   worst face {rows[-1][2]:4.0f}", flush=True)
    print(f"{'mean':42s} strongest {np.mean(rows, 0)[0]:4.0f}   least support {np.mean(rows, 0)[1]:4.0f}   worst face {np.mean(rows, 0)[2]:4.0f}")
    parts = [part[0] for part in PARTS.values()] + [mesh.read(file) for file in sys.argv[1:]]
    with ProcessPoolExecutor(6) as pool:
        seen = [row for row in pool.map(chance, enumerate(parts)) if row]
    print(f"\n{6 * len(seen)} loads by chance on {len(seen)} parts, mean")
    for name, share in zip(("any way up", "least support", "strongest", "best one could choose"), np.mean(seen, 0)):
        print(f"  {name:22s} {100 * share:4.0f}")


if __name__ == "__main__":
    main()
