"""Sets the feed of a flat tool by the force on it: slower where it bites wide or deep, faster where it only scrapes.

Method: Zeng et al., "Optimization method of milling feed rate for complex tool path trajectories based on a constant cutting force
prediction model", Chinese Journal of Mechanical Engineering (2025) 100102, doi 10.1016/j.cjme.2025.100102. Like there, the block is a grid
of heights that the tool eats away step by step, which gives the width and the depth of every bite.

The force follows F = C * depth * width ** WIDTH * feed ** FEED. The two powers come from a fit to the 36 forces measured in the paper's
table 1 (aluminium 6061, 10 mm tool, up to 1.2 mm wide): 5 % mean error on points the fit had not seen. C drops out, because only the
ratio to the bite the tool was given its feed for counts.
"""
import math

import numpy as np

WIDTH, FEED = 0.771, 0.602
FASTEST, SLOWEST = 1.5, 0.25  # times the usual feed
STEP = 0.1  # smaller changes than this are not worth a new speed


def _bites(rows, height, cell, r, size):
    """Cuts along the moves: [(row, share of the row where it ends, length, area of the cross-section, width of the bite)]."""
    out = []
    ny, nx = height.shape
    for k in range(1, len(rows)):
        a, b = rows[k - 1], rows[k]
        way = math.dist(a[:3], b[:3])
        if b[3] == 0 or way < 1e-9:
            continue
        n = max(1, math.ceil(way / size))
        for i in range(n):
            p, q = a[:3] + (b[:3] - a[:3]) * i / n, a[:3] + (b[:3] - a[:3]) * (i + 1) / n
            z = min(p[2], q[2])
            area = wide = 0.0
            x0, y0 = max(0, int((min(p[0], q[0]) - r) / cell)), max(0, int((min(p[1], q[1]) - r) / cell))
            x1, y1 = min(nx, int((max(p[0], q[0]) + r) / cell) + 1), min(ny, int((max(p[1], q[1]) + r) / cell) + 1)
            if z < 0 and x1 > x0 and y1 > y0:
                part = height[y0:y1, x0:x1]
                x, y = (np.arange(x0, x1) + 0.5) * cell - p[0], ((np.arange(y0, y1) + 0.5) * cell - p[1])[:, None]
                dx, dy = q[0] - p[0], q[1] - p[1]
                t = np.clip((x * dx + y * dy) / max(dx * dx + dy * dy, 1e-12), 0, 1)
                hit = ((x - t * dx) ** 2 + (y - t * dy) ** 2 <= r * r) & (part > z + 1e-4)  # the grid keeps fewer digits
                cells = int(hit.sum())
                if cells:
                    area = float((part[hit] - z).sum()) * cell * cell * n / way
                    wide = min(cells * cell * cell * n / way, 2 * r)
                    part[hit] = z
            out.append((k, (i + 1) / n, way / n, area, wide))
    return out


def even(size, jobs, most, bite, roof=None):
    """Changes the feeds of the flat tools in `jobs`; returns {title: what it did}.

    size: of the block; most: the fastest the machine cuts, mm/min; bite: width the usual feed is for, as a share of the diameter;
    roof: gives the height of the block at points (x, y) when it is no longer whole."""
    told = {}
    flat = [job for job in jobs if job.tool["kind"] == "flat"]
    if not flat:
        return told
    cell = max(min(job.tool["diameter"] for job in flat) / 16, math.sqrt(size[0] * size[1] / 1_000_000))
    height = np.zeros(tuple(np.ceil(np.asarray(size[:2]) / cell).astype(int)[::-1]), np.float32)
    if roof:
        j, i = np.indices(height.shape)
        height[:] = roof((i + 0.5) * cell, (j + 0.5) * cell)
    for job in flat:
        spec, rows = job.tool, np.asarray(job.rows, float)
        r, usual = spec["diameter"] / 2, float(spec["feed"])
        # A finishing cut never runs faster than usual: the faster, the rougher the wall.
        top = min(most, usual * FASTEST) if job.title == "Clear the bulk" else usual
        bites = _bites(rows, height, cell, r, max(1.0, r / 2))
        if not bites:
            continue
        way, area, wide = (np.array([b[i] for b in bites]) for i in (2, 3, 4))
        was = np.array([rows[b[0], 3] for b in bites])
        # The grid is coarse beside one bite: look at a little more than a radius of the way at once.
        ends = np.cumsum(way)
        first, last = np.searchsorted(ends, ends - r), np.minimum(np.searchsorted(ends, ends + r), len(ends) - 1) + 1
        mean = lambda v: (np.r_[0, np.cumsum(v * way)][last] - np.r_[0, np.cumsum(v * way)][first]) / (np.r_[0, np.cumsum(way)][last] - np.r_[0, np.cumsum(way)][first])
        area, wide = np.maximum(area, mean(area)), np.maximum(wide, mean(wide))
        load = area * np.maximum(wide, 1e-6) ** (WIDTH - 1) / (spec["down"] * (bite * spec["diameter"]) ** WIDTH)  # 1 at the usual feed
        fit = usual * np.clip(np.maximum(load, 1e-9) ** (-1 / FEED), SLOWEST, top / usual)
        fit = np.where(was < usual - 1, np.minimum(was, fit), fit)  # going down keeps its own slow feed
        fit = np.minimum(fit, np.r_[fit[1:], fit[-1]])  # slow down before the bite, not in it
        now = fit[0]
        for i in range(len(fit)):  # hold a speed until a slower one is needed or a clearly faster one will do
            if fit[i] < now or fit[i] > now * (1 + STEP):
                now = fit[i]
            fit[i] = now
        fit = np.maximum(np.floor(fit / 5) * 5, 5)
        new, at = [tuple(rows[0])], 0
        for k in range(1, len(rows)):
            begin = at
            while at < len(bites) and bites[at][0] == k:
                at += 1
            if begin == at:
                new.append(tuple(rows[k]))
            for i in range(begin, at):
                if i + 1 == at or fit[i + 1] != fit[i]:
                    new.append((*(rows[k - 1, :3] + (rows[k, :3] - rows[k - 1, :3]) * bites[i][1]), float(fit[i])))
        job.rows = new
        push = load * (was / usual) ** FEED, load * (fit / usual) ** FEED
        told[job.title] = {"minutes_before": round(float((way / was).sum()), 2), "minutes": round(float((way / fit).sum()), 2),
                           "highest_load_before": round(float(np.percentile(push[0], 99.9)), 2), "highest_load": round(float(np.percentile(push[1], 99.9)), 2)}
    return told
