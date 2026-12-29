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
    longest = np.sqrt(((up - np.roll(up, 1, axis=1)) ** 2).sum(2).max(1))
    count = np.maximum(1, np.ceil(longest / (0.5 * cell)).astype(int))
    for n in np.unique(count):
        i, j = np.meshgrid(np.arange(n + 1), np.arange(n + 1))
        keep = i + j <= n
        w = np.c_[i[keep], j[keep], n - i[keep] - j[keep]] / n
        group, block = up[count == n], max(1, 2_000_000 // len(w))
        for at in range(0, len(group), block):
            p = np.einsum("wk,tkc->twc", w, group[at:at + block]).reshape(-1, 3)
            ij = np.floor(p[:, :2] / cell).astype(int)
            ok = (ij >= 0).all(1) & (ij[:, 0] < out.shape[1]) & (ij[:, 1] < out.shape[0])
            np.maximum.at(out, (ij[ok, 1], ij[ok, 0]), p[ok, 2].astype(np.float32))
    return out


def crashes(jobs):
    """For every operation its rapid moves that go down into material: [(row, how deep)]."""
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
            low = np.zeros(len(here))
            for spec, cut in [*past, (job.tool, points[: np.searchsorted(move, k)])]:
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
    states, deepest, seconds = [stuff.height.copy()], 0.0, []
    solid = mill.surface(block.tris)
    for job in jobs:
        rows = np.asarray(job.rows, float)
        points, _, _ = samples(rows, 0.5 * cell)
        stuff.cut(points[points[:, 2] < 0], job.tool)
        states.append(stuff.height.copy())
        way = np.linalg.norm(np.diff(rows[:, :3], axis=0), axis=1)
        seconds.append(float((way / np.where(rows[1:, 3] > 0, rows[1:, 3], RAPID)).sum() * 60))
        if job.tool["kind"] != "drill":  # exactly, on the real surface: may the tip be this low here?
            points, _, _ = samples(rows, 0.4)
            points = points[points[:, 2] < 0]
            if len(points):
                lowest, _ = mill.drop(solid, mill.cutter(job.tool, -0.02), points[:, :2])
                deepest = max(deepest, float((lowest - points[:, 2]).max()))
    there = np.isfinite(part)
    pad = np.pad(np.where(there, part, -size[2]), 1, mode="edge")  # next to a wall a cell may show either side of it
    beside = np.max([pad[1 + dy:pad.shape[0] - 1 + dy, 1 + dx:pad.shape[1] - 1 + dx] for dy in (-1, 0, 1) for dx in (-1, 0, 1)], 0)
    left = np.where(there, stuff.height - beside, 0)
    return {
        "cut_into_part_mm": round(deepest, 3),
        "rapid_into_material": sum(map(len, crashes(jobs))),
        "left_on_part_mm": round(float(np.percentile(left[there], 99.5)), 3),
        "left_on_part_share": round(float((left > 0.1).sum() / max(1, there.sum())), 4),
        "left_on_part_mm3": round(float(np.maximum(left, 0).sum() * cell * cell), 1),
        "seconds": [round(s) for s in seconds],
        "lowest_z": round(min(float(np.min(np.asarray(job.rows)[:, 2])) for job in jobs), 3),
    }, states, part, left, cell
