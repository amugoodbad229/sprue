"""Flat outlines: lists of closed loops, counter-clockwise round material and clockwise round holes."""
import numpy as np
from raygeo.geo.algo.simplify import simplify_polyline
from raygeo.geo.shape import polygon as pg

from .mesh import area


def plain(loops):
    return [[(float(x), float(y)) for x, y in loop] for loop in loops if len(loop) > 2]


def union(loops):
    return pg.get_polygons_union(plain(loops)) if len(loops) else []


def minus(a, b):
    return pg.get_polygons_group_difference(plain(a), plain(b)) if len(b) else plain(a)


def both(a, b):
    return pg.get_polygons_group_intersection(plain(a), plain(b)) if len(a) and len(b) else []


def grow(loops, by):
    """Every edge moved outwards by `by`, or inwards when it is negative; corners stay as far away as the edges."""
    if not len(loops) or abs(by) < 1e-9:
        return plain(loops)
    # A ring round the edge, added or taken away: this keeps holes and touching parts right in one step.
    ring = union([p for loop in plain(loops) for p in pg.offset_polyline([*loop, loop[0]], abs(by), pg.JoinStyle.ROUND, pg.EndStyle.ROUND)])
    out = union([*loops, *ring]) if by > 0 else minus(loops, ring)
    return plain([_lean(loop) for loop in out])  # round corners gain points at every step otherwise


def _lean(loop, tolerance=0.003):
    """The same closed loop with fewer points."""
    loop = np.asarray(loop)
    far = int(np.hypot(*(loop - loop[0]).T).argmax())
    return np.concatenate([thin(loop[:far + 1], tolerance)[:-1], thin(np.concatenate([loop[far:], loop[:1]]), tolerance)[:-1]])


def box(low, high):
    return [(low[0], low[1]), (high[0], low[1]), (high[0], high[1]), (low[0], high[1])]


def inside(point, loops):
    return sum(pg.is_point_inside_polygon((float(point[0]), float(point[1])), loop) for loop in plain(loops)) % 2 == 1


def pieces(loops):
    """[(outer, [holes])] of loops that belong together."""
    outers = [loop for loop in plain(loops) if area(loop) > 0]
    holes = [loop for loop in plain(loops) if area(loop) < 0]
    out = [(outer, []) for outer in sorted(outers, key=lambda o: area(o))]
    for hole in holes:
        for outer, own in out:  # the smallest outline round it owns it
            if pg.is_point_inside_polygon(hole[0], outer):
                own.append(hole)
                break
    return out[::-1]


def thin(path, tolerance):
    """The flat path without points that lie on the line between their neighbours."""
    return np.array(simplify_polyline([tuple(p) for p in np.asarray(path, float).tolist()], tolerance), float)


def within(points, loops):
    """Which of the points (n, 2) lie inside the loops."""
    points = np.asarray(points, float)
    count = np.zeros(len(points), int)
    for loop in loops:
        a = np.asarray(loop, float)
        b = np.roll(a, -1, axis=0)
        # Only the edges a point could cross, a block of points at a time.
        for at in range(0, len(points), 4096):
            x, y = points[at:at + 4096].T
            over = (a[:, 1, None] > y) != (b[:, 1, None] > y)
            with np.errstate(divide="ignore", invalid="ignore"):
                cross = a[:, 0, None] + (y - a[:, 1, None]) * (b[:, 0] - a[:, 0])[:, None] / (b[:, 1] - a[:, 1])[:, None]
            count[at:at + 4096] += (over & (x < cross)).sum(0)
    return count % 2 == 1


def spaced(loop, step):
    """A closed loop as points no more than `step` apart, the first one again at the end."""
    loop = np.asarray([*loop, loop[0]], float)
    out = [loop[:1]]
    for a, b in zip(loop, loop[1:]):
        n = max(1, int(np.ceil(np.linalg.norm(b - a) / step)))
        out.append(a + (b - a) * (np.arange(1, n + 1) / n)[:, None])
    return np.concatenate(out)


def runs(path, keep):
    """The pieces of a path that are kept, each with a point more at its ends."""
    if keep.all():
        return [path]
    keep = keep | np.r_[keep[1:], False] | np.r_[False, keep[:-1]]
    edge = np.flatnonzero(np.diff(np.r_[False, keep, False].astype(int)))
    return [path[a:b] for a, b in zip(edge[::2], edge[1::2]) if b - a > 1]


def track(path, width):
    """The outline of a line that is `width` wide."""
    return pg.offset_polyline(np.asarray(path, float).tolist(), width / 2, pg.JoinStyle.ROUND, pg.EndStyle.ROUND)


def front(done, before, room, step):
    """The parts of the edge of `done` that reach into the material, as open paths."""
    inner = grow(room, -0.03)
    out = []
    for loop in done:
        path = spaced(loop, step)
        new = within(path, inner) & ~within(path, before)
        if new.all():
            out.append(path)
            continue
        # Start at a gap, so that no path is broken where the loop happens to begin.
        first = int(np.argmin(new))
        path, new = np.roll(path[:-1], -first, axis=0), np.roll(new[:-1], -first)
        edges = np.flatnonzero(np.diff(np.r_[False, new, False].astype(int)))
        out += [path[a:b] for a, b in zip(edges[::2], edges[1::2]) if b - a > 1]
    return out
