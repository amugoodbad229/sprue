"""From which sides a part has to be milled, and what is left of the block after each of them.

Method: Savrasov et al., "MillBill: A Machining Agent with Geometric Feedback" (2026), arXiv 2611.22565, section 3.2, without its language
model: a side is chosen by what a tool in its holder can reach from there, not by what can be seen from there, and the next side is the one
that reaches most of the rest. Like there, every side is planned on the block the sides before it left.

Added to it: the width of the tool counts too, round holes count as reached by a drill, and there is an order that can be clamped. The part
grows out of a slab at the bottom of the block. The top comes first, then the sides, held and measured by the slab, and the underside
last, which takes the slab away.
"""
import math

import numpy as np

from . import check, mesh, mill, shapes as sh
from .check import wider
from .mill import HOLDER, REACH

# The turn that brings a side up. In the four upright ones the slab stands on the left, so that its corner is the zero point.
UP = {"top": [[1, 0, 0], [0, 1, 0], [0, 0, 1]], "right": [[0, 0, 1], [0, -1, 0], [1, 0, 0]], "left": [[0, 0, 1], [0, 1, 0], [-1, 0, 0]],
      "back": [[0, 0, 1], [1, 0, 0], [0, 1, 0]], "front": [[0, 0, 1], [-1, 0, 0], [0, -1, 0]], "underside": [[1, 0, 0], [0, -1, 0], [0, 0, -1]]}
UP = {name: np.array(turn, float) for name, turn in UP.items()}


def _lowest(tris, tools, cell):
    """How low the tools (diameter, reach) get over every cell round a part that stands at zero, and how many cells were added round it."""
    size = np.ptp(tris, axis=(0, 1))
    pad = math.ceil(max(d for d, _ in tools) / cell) + 2
    high = np.pad(check.surface(tris, size + 1e-6, cell), pad, constant_values=-np.inf)
    k = max(1, round(1.0 / cell))  # the holder is looked at on a coarser grid
    round_ = np.repeat(np.repeat(wider(check.coarse(high, k), HOLDER / (k * cell)), k, 0), k, 1)[:high.shape[0], :high.shape[1]]
    out = np.full(high.shape, np.inf)
    for d, reach in tools:
        r = d / 2 / cell
        tip = np.maximum(wider(high, r), round_ - reach)
        out = np.minimum(out, -wider(-tip, r))
    return out, pad


def choose(tris, rough, finish, again=True):
    """(the turn that brings the best side up, names of the sides in the order they are cut, mm3 no side reaches)."""
    low, size = tris.min((0, 1)), np.ptp(tris, axis=(0, 1))
    cell = size.max() / 100
    n = np.maximum(1, np.ceil(size / cell).astype(int))
    x, y, z = ((np.arange(k) + 0.5) * s / k for k, s in zip(n, size))
    flat = np.stack(np.meshgrid(x, y), -1).reshape(-1, 2)
    solid = np.stack([sh.within(flat, mesh.section(tris - low, h + 1.3e-5)) for h in z]).reshape(n[2], n[1], n[0])
    at = np.argwhere(~solid)  # the small cubes that have to go
    spots = np.c_[x[at[:, 2]], y[at[:, 1]], z[at[:, 0]]]
    got = {}
    for name, turn in UP.items():
        part = tris @ turn.T
        move = -part.min((0, 1))
        part, p = part + move, (spots + low) @ turn.T + move
        fine = cell / 3
        deep, pad = _lowest(part, [(rough, REACH * rough), (finish, REACH * finish)], fine)
        i = np.floor(p[:, :2] / fine).astype(int) + pad
        got[name] = p[:, 2] > deep[i[:, 1], i[:, 0]]
        block = mill.Block(part, short=True)
        for hx, hy, wide, high, bottom in mill.drills(block, finish):
            got[name] |= (np.hypot(p[:, 0] - hx - block.move[0], p[:, 1] - hy - block.move[1]) < wide / 2) & (p[:, 2] > bottom - block.move[2])

    def core(some):
        """Without the thin shells the grid leaves on slopes: only cubes with neighbours on two sides in every direction, or a drill's width."""
        full = np.zeros(np.array(solid.shape) + 2, bool)
        full[tuple(at[some].T + 1)] = True
        near = sum((full[1:-1, 1:-1, 1:-1] & np.roll(full, 1, a)[1:-1, 1:-1, 1:-1] & np.roll(full, -1, a)[1:-1, 1:-1, 1:-1]).astype(int) for a in range(3))
        return int((near == 3).sum())
    first = max(got, key=lambda name: (got[name].sum() * (1.05 if name == "top" else 1), name == "top"))
    if first != "top" and again:
        rest = choose(tris @ UP[first].T, rough, finish, False)
        return rest[0] @ UP[first], *rest[1:]
    done, names = got["top"] | got["underside"], []
    while len(names) < 4:
        new = {name: core(got[name] & ~done) for name in UP if name not in ("top", "underside", *names)}
        best = max(new, key=new.get)
        if new[best] < 2:
            break
        names.append(best)
        done |= got[best]
    left = ~done
    return np.eye(3), ["top", *names, "underside"], float(left.sum() * np.prod(size / n)) if core(left) else 0.0


class Left:
    """What is still there of a block, as the heights that every side left behind. What one side took is gone for all of them."""

    def __init__(self, low, high):
        self.low, self.high, self.cuts = np.asarray(low, float), np.asarray(high, float), []  # cuts: (turn, move, heights, cell)

    def there(self, p):
        ok = ((p > self.low) & (p < self.high)).all(1)
        for turn, move, height, cell in self.cuts:
            q = p[ok] @ turn.T + move
            i = np.clip(np.floor(q[:, :2] / cell).astype(int), 0, np.array(height.shape[::-1]) - 1)
            ok[ok] = height[i[:, 1], i[:, 0]] > q[:, 2]
        return ok


def stock(tris, side, base):
    """The block the part is cut from with the slab under it: (what is left of it, the slab as triangles)."""
    low, high = tris.min((0, 1)), tris.max((0, 1))
    left = Left(low - (side, side, base), high + (side, side, 1.0))
    return left, mesh.box(left.low, (*left.high[:2], low[2]))


def setup(name, left, slab):
    """What `mill.plan` has to know about a side besides the part turned that way."""
    turn = UP[name]
    ends = np.array([left.low, left.high]) @ turn.T
    return {"short": True, "box": (ends.min(0), ends.max(0)), "slab": slab @ turn.T if name not in ("top", "underside") else None,
            "view": (lambda block: View(left, turn, block)) if left.cuts else None}


class View:
    """What is left of the block as one side sees it: heights as in the programs, zero on top and down negative."""

    def __init__(self, left, turn, block):
        self.left, self.turn, self.move, self.size = left, turn, block.move, block.size
        self.cell = max(0.4, max(self.size[:2]) / 400)
        self.shape = tuple(np.ceil(self.size[:2] / self.cell).astype(int)[::-1])
        j, i = np.indices(self.shape)
        self.spots = np.c_[((i + 0.5) * self.cell).ravel(), ((j + 0.5) * self.cell).ravel()]
        self.images, self.last = {}, (None, None)

    def there(self, p):
        return self.left.there((p - self.move) @ self.turn)

    def solid(self, z, up):
        """Where anything is left between z and `up` above it, as an image."""
        out = np.zeros(self.shape, bool)
        for h in np.unique(np.round(np.minimum(np.r_[z + 0.05, np.arange(z + 0.5, z + up, 0.7), z + up - 0.05], -0.01), 2)):
            if h not in self.images:
                self.images[h] = self.there(np.c_[self.spots, np.full(len(self.spots), h)]).reshape(self.shape)
            out |= self.images[h]
        return out

    def outline(self, z, up):
        """The same as outlines, up to a cell too large."""
        image = wider(self.solid(z, up), 1.5)
        rows, open_ = [], {}
        for j in range(self.shape[0] + 1):  # equal pieces of neighbouring rows become one rectangle
            edge = np.flatnonzero(np.diff(np.r_[False, image[j], False].astype(int))) if j < self.shape[0] else []
            now = set(zip(edge[::2], edge[1::2]))
            rows += [sh.box((a * self.cell, begin * self.cell), (b * self.cell, j * self.cell)) for (a, b), begin in open_.items() if (a, b) not in now]
            open_ = {piece: open_.get(piece, j) for piece in now}
        return sh.union(rows)

    def needed(self, path, dark, z, up, r):
        """The pieces of a path at z that meet material beside the part (dark: the part from above), up to `up` above the tip."""
        path = np.asarray(path, float)
        pad = math.ceil(r / self.cell) + 2  # the middle of a tool may be beside the block
        if self.last[0] != (z, up, r):
            free = ~wider(sh.within(self.spots, dark).reshape(self.shape), 1.5)
            self.last = (z, up, r), wider(np.pad(self.solid(z, up) & free, pad), r / self.cell + 1)
        found = self.last[1]
        i = np.floor(path[:, :2] / self.cell).astype(int) + pad
        ok = ((i >= 0) & (i < found.shape[::-1])).all(1)
        ok[ok] = found[i[ok, 1], i[ok, 0]]
        return sh.runs(path, ok)

    def touched(self, tips, r):
        """At which tips a ball of radius r reaches into material."""
        a = np.arange(8) * np.pi / 4
        ways = np.r_[[[0, 0, -1]], np.c_[np.cos(a), np.sin(a), -np.ones(8)] / math.sqrt(2), np.c_[np.cos(a), np.sin(a), 0 * a]]
        out = np.zeros(len(tips), bool)
        for way in ways:
            p = tips[~out] + (0, 0, r) + way * (r - 0.15)
            out[~out] = (p[:, 2] < 0) & self.there(p)
        return out

    def top(self, x, y):
        """The highest that is left at these points, to 0.02 mm."""
        x, y = (np.ravel(v).astype(float) for v in np.broadcast_arrays(x, y))
        out, open_ = np.full(len(x), -self.size[2]), np.arange(len(x))
        step = 0.3
        for z in np.arange(-0.01, -self.size[2], -step):
            hit = self.there(np.c_[x[open_], y[open_], np.full(len(open_), z)])
            low, high = np.full(hit.sum(), z), np.full(hit.sum(), min(z + step, 0.0))
            at = open_[hit]
            for _ in range(4):
                middle = (low + high) / 2
                on = self.there(np.c_[x[at], y[at], middle])
                low, high = np.where(on, middle, low), np.where(on, high, middle)
            out[at], open_ = high, open_[~hit]
        return out

    def roof(self, x, y):
        """The same quickly, up to a millimetre too high or beside."""
        if not hasattr(self, "_roof"):
            j, i = np.indices(tuple(np.ceil(self.size[1::-1] * 2).astype(int)))
            self._roof = wider(self.top((i + 0.5) / 2, (j + 0.5) / 2).reshape(j.shape), 1.5)
        i, j = (np.clip(np.floor(np.asarray(v) * 2).astype(int), 0, n - 1) for v, n in ((x, self._roof.shape[1]), (y, self._roof.shape[0])))
        return self._roof[j, i]


def finished(tris, setups, near=0.1, count=20000, points=False):
    """The share of the part's surface with nothing left standing more than `near` over it, tested exactly against every move of every side.

    setups: [(turn, move, jobs)]."""
    from .stock import sweep
    n, size = mesh.normals(tris)
    dice = np.random.default_rng(0)
    pick = dice.choice(len(tris), count, p=size / size.sum())
    a, b = np.sort(dice.random((2, count)), 0)
    p = np.einsum("nk,nkc->nc", np.c_[a, b - a, 1 - b], tris[pick]) + near * n[pick]
    left = np.arange(count)
    for turn, move, jobs in setups:
        for job in jobs:
            q = p[left] @ turn.T + move
            order = np.argsort(q[:, 0])
            left, q = left[order], q[order]
            gone, r = np.zeros(len(left), bool), job.tool["diameter"] / 2
            rows = np.asarray(job.rows, float)[:, :3]
            low, high = np.minimum(rows[:-1], rows[1:]), np.maximum(rows[:-1], rows[1:])
            first, last = np.searchsorted(q[:, 0], low[:, 0] - r), np.searchsorted(q[:, 0], high[:, 0] + r)
            for k in np.flatnonzero((last > first) & (low[:, 2] < 0)):
                s = slice(first[k], last[k])
                z, gap = sweep(job.tool, rows[k], rows[k + 1], q[s, 0], q[s, 1])
                gone[s] |= (gap < 0) & (z < q[s, 2])
            left = left[~gone]
    return (1 - len(left) / count, p[left]) if points else 1 - len(left) / count
