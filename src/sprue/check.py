"""Runs a mill program on a block of material in the computer and compares what is left with the part."""
import math

import numpy as np

from . import mesh, mill, shapes as sh
from .mesh import normals

RAPID = 3000.0  # mm/min, for the time estimate


def samples(rows, step):
    """Points no more than `step` apart along every move: (points (n, 3), number of the move, rapid or not)."""
    rows = np.asarray(rows, float)
    a, b = rows[:-1, :3], rows[1:, :3]
    n = np.maximum(1, np.ceil(np.linalg.norm(b - a, axis=1) / step).astype(int))
    move = np.repeat(np.arange(len(n)), n)
    part = (np.arange(len(move)) - np.repeat(np.cumsum(n) - n, n) + 1) / np.repeat(n, n)
    return a[move] + (b - a)[move] * part[:, None], move, rows[1:, 3][move] == 0


def profile(spec, away):
    """How far the cutting surface is above the tip at a distance from the axis; infinite outside the tool."""
    r = spec["diameter"] / 2
    inside = away <= r
    if spec["kind"] == "ball":
        up = r - np.sqrt(np.maximum(r * r - away ** 2, 0))
    elif spec["kind"] == "drill":  # 118 degree point
        up = away / math.tan(math.radians(59))
    else:
        up = np.zeros_like(away)
    return np.where(inside, up, np.inf)


def wider(image, r):
    """The largest value within r cells of every cell."""
    n = int(r)
    pad = np.pad(image, n, constant_values=False if image.dtype == bool else -np.inf)
    out = image.copy()
    ny, nx = image.shape
    for dy in range(-n, n + 1):
        half = int(math.sqrt(r * r - dy * dy))
        for dx in range(-half, half + 1):
            np.maximum(out, pad[n + dy:n + dy + ny, n + dx:n + dx + nx], out=out)
    return out


def coarse(image, k):
    """The largest value of every k x k cells."""
    ny, nx = (math.ceil(n / k) for n in image.shape)
    return np.pad(image, ((0, ny * k - image.shape[0]), (0, nx * k - image.shape[1])), constant_values=-np.inf).reshape(ny, k, nx, k).max((1, 3))


class Material:
    """What is left of the block, as the height of its surface on a grid."""

    def __init__(self, size, cell):
        self.cell, self.size = cell, size
        self.shape = tuple(np.ceil(size[:2] / cell).astype(int)[::-1])
        self.height = np.zeros(self.shape, np.float32)

    def cut(self, points, spec):
        """Takes away what the tool sweeps with its tip at the points."""
        reach = math.ceil(spec["diameter"] / 2 / self.cell)
        ny, nx = self.shape
        tip = np.full((ny + 2 * reach, nx + 2 * reach), np.inf, np.float32)
        ij = np.floor(points[:, :2] / self.cell).astype(int) + reach
        ok = (ij >= 0).all(1) & (ij[:, 0] < nx + 2 * reach) & (ij[:, 1] < ny + 2 * reach)
        np.minimum.at(tip, (ij[ok, 1], ij[ok, 0]), points[ok, 2].astype(np.float32))
        for dy in range(-reach, reach + 1):
            for dx in range(-reach, reach + 1):
                up = float(profile(spec, np.array(math.hypot(dx, dy) * self.cell)))
                if up < np.inf:
                    np.minimum(self.height, tip[reach + dy:reach + dy + ny, reach + dx:reach + dx + nx] + up, out=self.height)


def surface(tris, size, cell):
    """The highest point of the part over every cell of the grid; -inf where there is none."""
    up = tris[normals(tris)[0][:, 2] > 1e-6]
    out = np.full(tuple(np.ceil(size[:2] / cell).astype(int)[::-1]), -np.inf, np.float32)
    if not len(up):
        return out
    edge = np.linalg.norm(np.roll(up, -1, axis=1) - up, axis=2)
    first = edge.argmax(1)  # points in rows along the longest edge, as many rows as the triangle is high
    up, longest = up[np.arange(len(up))[:, None], (first[:, None] + [0, 1, 2]) % 3], edge.max(1)
    across = 2 * normals(up)[1] / longest
    steps = 2 ** np.ceil(np.log2(np.maximum(1, np.c_[longest, across] / (0.5 * cell)))).astype(int)
    for n, m in np.unique(steps, axis=0):
        i, j = (v.ravel() for v in np.meshgrid(np.arange(n + 1) / n, np.arange(m + 1) / m))
        w = np.c_[(1 - i) * (1 - j), i * (1 - j), j]
        group, block = up[(steps == (n, m)).all(1)], max(1, 2_000_000 // len(w))
        for at in range(0, len(group), block):
            p = np.einsum("wk,tkc->twc", w, group[at:at + block]).reshape(-1, 3)
            ij = np.floor(p[:, :2] / cell).astype(int)
            ok = (ij >= 0).all(1) & (ij[:, 0] < out.shape[1]) & (ij[:, 1] < out.shape[0])
            np.maximum.at(out, (ij[ok, 1], ij[ok, 0]), p[ok, 2].astype(np.float32))
    return out


def crashes(jobs, roof=None):
    """For every operation its rapid moves that go down into material: [(row, how deep)]. roof: as in feeds.even."""
    past, out = [], []
    for job in jobs:
        rows = np.asarray(job.rows, float)
        points, move, _ = samples(rows, 0.5)
        found = []
        r = job.tool["diameter"] / 2
        a = np.linspace(0, 2 * np.pi, 12, endpoint=False)
        spots = np.r_[[[0, 0]], np.c_[np.cos(a), np.sin(a)] * 0.5 * r, np.c_[np.cos(a), np.sin(a)] * 0.95 * r]
        for k in np.flatnonzero((rows[1:, 3] == 0) & (rows[1:, 2] < 0)):
            x, y, z = rows[k + 1, :3]
            here = spots + (x, y)
            low = roof(*here.T) if roof else np.zeros(len(here))
            for spec, cut in [(job.tool, points[: np.searchsorted(move, k)]), *past[::-1]]:
                if (low - z).max() <= 0.05:
                    break
                near = cut[(abs(cut[:, 0] - x) < r + spec["diameter"]) & (abs(cut[:, 1] - y) < r + spec["diameter"])]
                if len(near):
                    away = np.hypot(here[:, None, 0] - near[None, :, 0], here[:, None, 1] - near[None, :, 1])
                    low = np.minimum(low, (near[None, :, 2] + profile(spec, np.maximum(away - 0.25, 0))).min(1))
            if (low - z).max() > 0.05:
                found.append((int(k) + 1, round(float((low - z).max()), 2)))
        out.append(found)
        past.append((job.tool, points))
    return out


def hidden(tris, both_sides=False, slices=48):
    """How much of the space beside the part (mm3) lies under the part itself, where no tool from above reaches; with both sides, from neither."""
    low, high = tris[..., 2].min(), tris[..., 2].max()
    step = (high - low) / slices
    at = low + step * (np.arange(slices) + 0.5) + 1.7e-5  # beside level faces, not on them
    cuts = [mesh.section(tris, z) for z in at]

    def shade(cuts):
        """What a light from the first slice on would leave dark at every slice."""
        dark, out = [], []
        for cut in cuts:
            dark = sh.union([*dark, *cut]) if len(cut) else dark
            out.append(dark)
        return out
    above = shade(cuts[::-1])[::-1]
    dark = [sh.both(a, b) for a, b in zip(above, shade(cuts))] if both_sides else above
    return max(0.0, float(sum(sum(map(mesh.area, sh.minus(d, cut))) for d, cut in zip(dark, cuts) if len(d)) * step))


def run(block, jobs, cell=None):
    """Everything there is to know about a program before a machine runs it."""
    size = block.size
    cell = cell or max(0.2, math.sqrt(size[0] * size[1] / 250_000))
    stuff, part = Material(size, cell), surface(block.tris, size, cell)
    if block.view:
        j, i = np.indices(stuff.shape)
        stuff.height[:] = block.view.top((i + 0.5) * cell, (j + 0.5) * cell).reshape(stuff.shape)
    states, deepest, seconds, out_by = [stuff.height.copy()], 0.0, [], []
    k = max(1, round(1 / cell))
    solid = mill.surface(block.tris)
    for job in jobs:
        rows = np.asarray(job.rows, float)
        points, _, _ = samples(rows, 0.5 * cell)
        stuff.cut(points[points[:, 2] < 0], job.tool)
        states.append(stuff.height.copy())
        way = np.linalg.norm(np.diff(rows[:, :3], axis=0), axis=1)
        seconds.append(float((way / np.where(rows[1:, 3] > 0, rows[1:, 3], RAPID)).sum() * 60))
        # What stands within reach of the holder after the operation, against the height of the tip.
        round_ = wider(np.pad(coarse(stuff.height, k), 10, constant_values=-size[2]), mill.HOLDER / (k * cell) - 1.5)  # both ends are rounded to the grid
        at = np.floor(points[:, :2] / (k * cell)).astype(int) + 10
        near = ((at >= 0) & (at < round_.shape[::-1])).all(1)
        out_by.append(max(0.0, float((round_[at[near, 1], at[near, 0]] - points[near, 2]).max(initial=0))))
        if job.tool["kind"] != "drill":  # exactly, on the real surface: may the tip be this low here?
            points, _, _ = samples(rows, 0.4)
            points = points[points[:, 2] < 0]
            if len(points):
                lowest, _ = mill.drop(solid, mill.cutter(job.tool, -0.02), points[:, :2])
                deepest = max(deepest, float((lowest - points[:, 2]).max()))
    there = np.isfinite(part)
    beside = wider(np.where(there, part, -size[2]), 1.5)  # next to a wall a cell may show either side of it
    left = np.where(there, stuff.height - beside, 0)
    return {
        "cut_into_part_mm": round(deepest, 3),
        "rapid_into_material": sum(map(len, crashes(jobs, block.view and block.view.roof))),
        "left_on_part_mm": round(float(np.percentile(left[there], 99.5)), 3),
        "left_on_part_share": round(float((left > 0.1).sum() / max(1, there.sum())), 4),
        "left_on_part_mm3": round(float(np.maximum(left, 0).sum() * cell * cell), 1),
        "seconds": [round(s) for s in seconds], "stick_out": [math.ceil(v) for v in out_by],
        "lowest_z": round(min(float(np.min(np.asarray(job.rows)[:, 2])) for job in jobs), 3),
    }, states, part, left, cell
