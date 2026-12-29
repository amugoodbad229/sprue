"""The block of material while a tool runs through it, as a surface that can be drawn at any moment.

Heights are kept on a grid. Where a tool leaves an upright wall between two grid points, the place of the wall on the line between
them is kept too, so walls come out smooth and in the right place and not as stairs.
"""
import math

import numpy as np


def sweep(spec, a, b, x, y):
    """A tool moving straight from a to b: (lowest height it reaches over the points, distance to its way minus its radius)."""
    r = spec["diameter"] / 2
    way = b[:2] - a[:2]
    long = math.hypot(*way)
    along, side = x - a[0], y - a[1]
    if long > 1e-9:
        u = way / long
        along, side = along * u[0] + side * u[1], side * u[0] - along * u[1]
        slope = (b[2] - a[2]) / long
        base = a[2]
    else:
        slope, base = 0.0, min(a[2], b[2])
    away = np.hypot(along - np.clip(along, 0, long), side)
    kind = spec["kind"]
    if kind == "drill":  # goes straight down; 118 degree point
        return base + away / math.tan(math.radians(59)), away - r
    half = np.sqrt(np.maximum(r * r - side ** 2, 0))
    if kind == "ball":
        s = np.clip(along - slope * half / math.sqrt(1 + slope * slope), 0, long)
        return base + slope * s + r - np.sqrt(np.maximum(r * r - side ** 2 - (along - s) ** 2, 0)), away - r
    s = np.clip(along - half if slope > 0 else along + half, 0, long) if slope else 0.0
    return np.broadcast_to(base + slope * s, away.shape), away - r


class Stock:
    def __init__(self, size, cell):
        self.size = np.asarray(size, float)
        self.n = np.maximum(2, np.ceil(self.size[:2] / cell).astype(int)) + 1
        self.x, self.y = np.linspace(0, self.size[0], self.n[0]), np.linspace(0, self.size[1], self.n[1])
        self.step = (self.x[1], self.y[1])
        self.height = np.zeros((self.n[1], self.n[0]))
        # Per grid line between neighbours: where a wall crosses it, 0..1 from the lower number; NaN for none.
        self.walls = [np.full((self.n[1], self.n[0] - 1), np.nan), np.full((self.n[1] - 1, self.n[0]), np.nan)]

    def move(self, a, b, spec):
        a, b = np.asarray(a, float), np.asarray(b, float)
        if min(a[2], b[2]) >= 0:
            return
        r = spec["diameter"] / 2
        low, high = np.minimum(a, b)[:2] - r, np.maximum(a, b)[:2] + r
        i0, j0 = (max(0, int(low[k] / self.step[k]) - 1) for k in (0, 1))
        i1, j1 = (min(int(self.n[k]), int(max(high[k], -9) / self.step[k]) + 3) for k in (0, 1))
        if i1 - i0 < 1 or j1 - j0 < 1 or high.min() < 0:
            return
        new, gap = sweep(spec, a, b, self.x[None, i0:i1], self.y[j0:j1, None])
        old = self.height[j0:j1, i0:i1]
        reach = gap < 0
        cut = reach & (new < old - 1e-6)
        same = reach & (new < old + 1e-3)
        if not same.any():
            return
        edge = {"ball": r, "drill": r / math.tan(math.radians(59))}.get(spec["kind"], 0.0)  # the rim of these is higher than the tip
        rim = max(a[2], b[2]) + edge
        for walls, p, q in ((self.walls[0][j0:j1, i0:i1 - 1], np.s_[:, :-1], np.s_[:, 1:]), (self.walls[1][j0:j1 - 1, i0:i1], np.s_[:-1], np.s_[1:])):
            for inner, outer, flip in ((p, q, False), (q, p, True)):
                on = same[inner] & ~reach[outer] & (old[outer] > (rim if edge else new[inner]) + 0.01)
                if not on.any():
                    continue
                g = -gap[inner][on] / np.maximum(gap[outer][on] - gap[inner][on], 1e-12)  # from the inner point outwards
                was = np.where(np.isnan(walls[on]), 0, 1 - walls[on] if flip else walls[on])
                g = np.where(cut[inner][on] & (old[inner][on] - new[inner][on] > 1e-3), g, np.maximum(g, was))
                walls[on] = 1 - g if flip else g
            if edge:  # one smooth face over both ends: no wall there any more
                close = reach & (new < old + 0.05)
                walls[close[p] & close[q]] = np.nan
        old[cut] = new[cut]

    def run(self, rows, spec, stops=()):
        """All moves of an operation; yields the row number after each of the stops."""
        rows = np.asarray(rows, float)[:, :3]
        stops = iter(sorted(stops))
        stop = next(stops, None)
        for k in range(1, len(rows)):
            self.move(rows[k - 1], rows[k], spec)
            if k == stop:
                yield k
                stop = next(stops, None)

    def mesh(self):
        """What is left, as (points, normals, triangles), closed all round."""
        h, floor = np.maximum(self.height, -self.size[2]), -self.size[2]
        ny, nx = h.shape
        wx, wy = (np.where(np.abs(np.diff(h, axis=1 - k)) > 0.01, w, np.nan) for k, w in enumerate(self.walls))
        split = ~np.isnan(wx[:-1]) | ~np.isnan(wx[1:]) | ~np.isnan(wy[:, :-1]) | ~np.isnan(wy[:, 1:])
        gone = np.maximum.reduce([h[:-1, :-1], h[:-1, 1:], h[1:, :-1], h[1:, 1:]]) <= floor + 1e-6

        # Slopes at the grid points, never across a wall.
        def tilt(axis, walls):
            d = np.where(np.isnan(walls), np.diff(h, axis=axis) / self.step[1 - axis], 0)
            pads = ((0, 0), (1, 1)) if axis else ((1, 1), (0, 0))
            ok = np.pad(np.isnan(walls).astype(float), pads)
            d = np.pad(d, pads)
            cut = (np.s_[:, :-1], np.s_[:, 1:]) if axis else (np.s_[:-1], np.s_[1:])
            return (d[cut[0]] + d[cut[1]]) / np.maximum(ok[cut[0]] + ok[cut[1]], 1)
        slope = np.dstack([tilt(1, wx), tilt(0, wy)])
        up = np.dstack([-slope, np.ones_like(h)])
        up /= np.linalg.norm(up, axis=2, keepdims=True)
        spots = np.dstack([*np.meshgrid(self.x, self.y), h])

        points, normals, faces, count = [], [], [], 0

        def add(p, n, quads):
            nonlocal count
            points.append(p.reshape(-1, 3)); normals.append(np.broadcast_to(n, p.shape).reshape(-1, 3)); faces.append(quads + count)
            count += len(points[-1])

        def patches(p, n):  # (m, 4, 3) each its own four corners, counter-clockwise
            if len(p):
                k = np.arange(len(p))[:, None] * 4
                add(p, n, np.concatenate([k + [0, 1, 2], k + [0, 2, 3]]))

        def merged(flat, same, h, spots, look):
            first, last = np.argwhere(flat & ~same[:, :-1]), np.argwhere(flat & ~same[:, 1:])
            if len(first):
                j, i0, i1 = first[:, 0], first[:, 1], last[:, 1] + 1
                turn = np.lexsort((j, np.round(h[j, i0], 5), i1, i0))
                j, i0, i1 = j[turn], i0[turn], i1[turn]
                new = np.r_[True, (np.diff(j) != 1) | (np.diff(i0) != 0) | (np.diff(i1) != 0) | (abs(np.diff(h[j, i0])) > 1e-5)]
                top = j[np.r_[new[1:], True]] + 1
                j, i0, i1 = j[new], i0[new], i1[new]
                patches(np.stack([spots[j, i0], spots[j, i1], spots[top, i1], spots[top, i0]], 1), np.array([0.0, 0, look]))

        # Level stretches of a row become one long face, and equal ones on top of each other one large face.
        level = (np.ptp(np.stack([h[:-1, :-1], h[:-1, 1:], h[1:, :-1], h[1:, 1:]]), axis=0) < 1e-6) & ~split & ~gone
        same = np.zeros((ny - 1, nx), bool)
        same[:, 1:-1] = level[:, 1:] & level[:, :-1]
        merged(level, same, h, spots, 1.0)
        # The underside, open where the block is cut through.
        below = np.dstack([spots[..., :2], np.full_like(h, floor)])
        same = np.zeros((ny - 1, nx), bool)
        same[:, 1:-1] = ~gone[:, 1:] & ~gone[:, :-1]
        merged(~gone, same, below[..., 2], below, -1.0)
        # Everything smooth, on shared points.
        j, i = np.nonzero(~level & ~split & ~gone)
        if len(j):
            at = j * nx + i
            quads = np.concatenate([np.c_[at, at + 1, at + nx + 1], np.c_[at, at + nx + 1, at + nx]])
            used, quads = np.unique(quads, return_inverse=True)
            add(spots.reshape(-1, 3)[used], up.reshape(-1, 3)[used], quads.reshape(-1, 3))
        # Squares with a wall through them: a piece for each corner, and the wall between two pieces.
        j, i = np.nonzero(split & ~gone)
        if len(j):
            corner = np.stack([spots[j, i], spots[j, i + 1], spots[j + 1, i + 1], spots[j + 1, i]], 1)
            tip = np.stack([up[j, i], up[j, i + 1], up[j + 1, i + 1], up[j + 1, i]], 1)
            place = np.stack([wx[j, i], wy[j, i + 1], 1 - wx[j + 1, i], 1 - wy[j, i]], 1)  # along each side, going round
            wall = ~np.isnan(place)
            after = np.roll(corner, -1, 1)
            side = corner + (after - corner) * np.where(wall, place, 0.5)[..., None]
            middle = (side * wall[..., None]).sum(1) / wall.sum(1)[:, None]
            # Corners without a wall between them share the height in the middle.
            heights = corner[..., 2]
            lean = np.stack([slope[j, i], slope[j, i + 1], slope[j + 1, i + 1], slope[j + 1, i]], 1)

            def reach(p, k):  # the face at corner k carried on to p
                return np.maximum(heights[:, k] + (lean[:, k] * (p[:, :2] - corner[:, k, :2])).sum(1), floor)
            joined = np.eye(4, dtype=bool)[None].repeat(len(j), 0)
            for k in range(4):
                joined[:, k, (k + 1) % 4] = joined[:, (k + 1) % 4, k] = ~wall[:, k]
            joined = (joined.astype(int) @ joined.astype(int) @ joined.astype(int)) > 0
            inner = np.stack([reach(middle, k) for k in range(4)], 1)
            total = (joined * inner[:, None]).sum(2) / joined.sum(2)
            near = np.stack([reach(side[:, k], k) for k in range(4)], 1)  # both faces that end at a wall
            far = np.stack([reach(side[:, k], (k + 1) % 4) for k in range(4)], 1)

            def lift(p, z):
                return np.concatenate([p[..., :2], np.asarray(z)[..., None]], -1)
            for k in range(4):
                b, n = (k - 1) % 4, (k + 1) % 4
                mine = np.where(wall[:, k], near[:, k], side[:, k, 2])
                back = np.where(wall[:, b], far[:, b], side[:, b, 2])
                keep = np.maximum(heights[:, k], total[:, k]) > floor + 1e-6
                patches(np.stack([corner[:, k], lift(side[:, k], mine), lift(middle, total[:, k]), lift(side[:, b], back)], 1)[keep], tip[keep, k][:, None])
            # The normals of a round wall run on from one square to the next.
            q, k = np.nonzero(wall)
            foot, end = side[q, k], middle[q]
            face = np.c_[end[:, 1] - foot[:, 1], foot[:, 0] - end[:, 0], np.zeros(len(q))]
            size = np.linalg.norm(face, axis=1)
            face /= np.maximum(size, 1e-12)[:, None]
            # Out of the material: from the corners that stand higher than the middle of this wall to the lower ones.
            low = heights[q] < ((heights[q, k] + heights[q, (k + 1) % 4]) / 2)[:, None]
            spot = corner[q][..., :2]
            out = (spot * low[..., None]).sum(1) / low.sum(1)[:, None] - (spot * ~low[..., None]).sum(1) / (~low).sum(1)[:, None]
            face *= np.where((face[:, :2] * out).sum(1) < 0, -1, 1)[:, None]
            jj, ii = j[q], i[q]
            line = np.select([k == 0, k == 1, k == 2], [(jj * nx + ii) * 2, (jj * nx + ii + 1) * 2 + 1, ((jj + 1) * nx + ii) * 2], (jj * nx + ii) * 2 + 1)
            summed = np.zeros((ny * nx * 2, 3))
            np.add.at(summed, line, face * size[:, None])
            soft = summed[line] / np.maximum(np.linalg.norm(summed[line], axis=1), 1e-12)[:, None]
            soft = np.where((soft * face).sum(1, keepdims=True) > 0.7, soft, face)
            z0, z1 = near[q, k], far[q, k]
            m0, m1 = total[q, k], total[q, (k + 1) % 4]
            quad = np.stack([lift(foot, z0), lift(end, m0), lift(end, m1), lift(foot, z1)], 1)
            # As many normals as there are kinds of points: the outer ones soft, the middle one the square's own mean.
            mean = np.zeros((len(j), 3))
            np.add.at(mean, q, face)
            mean = mean[q] / np.maximum(np.linalg.norm(mean[q], axis=1), 1e-12)[:, None]
            mean = np.where((mean * face).sum(1, keepdims=True) > 0.7, mean, face)
            patches(quad, np.stack([soft, mean, mean, soft], 1))
        # The four sides of the block.
        for line, walls, n in ((spots[0], wx[0], (0, -1, 0)), (spots[-1], wx[-1], (0, 1, 0)), (spots[:, 0], wy[:, 0], (-1, 0, 0)), (spots[:, -1], wy[:, -1], (1, 0, 0))):
            a, b = line[:-1], line[1:]
            has = ~np.isnan(walls)
            mid = a + (b - a) * np.where(has, walls, 0.5)[:, None]
            low = np.maximum(np.where(has[:, None], np.c_[a[:, 2], b[:, 2]], mid[:, 2:]), floor)
            for p, q in ((a, np.c_[mid[:, :2], low[:, 0]]), (np.c_[mid[:, :2], low[:, 1]], b)):
                foot = np.array([1.0, 1, 0]), np.array([0, 0, floor])
                patches(np.stack([p * foot[0] + foot[1], q * foot[0] + foot[1], q, p], 1), np.array(n, float))
        if not points:
            return np.zeros((0, 3)), np.zeros((0, 3)), np.zeros((0, 3), int)
        points, normals, faces = np.concatenate(points), np.concatenate(normals), np.concatenate(faces)
        # Every triangle looks the way its normal points.
        t = points[faces]
        turned = np.einsum("ij,ij->i", np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]), normals[faces[:, 0]]) < 0
        faces[turned] = faces[turned][:, ::-1]
        solid = np.linalg.norm(np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]), axis=1) > 1e-9
        # The same point with the same normal is kept once.
        key = np.round(np.c_[points * 1e4, normals * 200]).astype(np.int32)
        _, first, again = np.unique(key.view(np.dtype((np.void, 24))).ravel(), return_index=True, return_inverse=True)
        return points[first], normals[first], again[faces[solid]]
