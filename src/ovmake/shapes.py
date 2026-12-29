"""Flat outlines: lists of closed loops, counter-clockwise round material and clockwise round holes."""
import numpy as np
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
    """The path without points that lie on the line between their neighbours."""
    path = np.asarray(path, float)
    keep = np.zeros(len(path), bool)
    keep[[0, -1]] = True
    todo = [(0, len(path) - 1)]
    while todo:
        a, b = todo.pop()
        if b - a < 2:
            continue
        way = path[b] - path[a]
        size = np.linalg.norm(way)
        off = path[a + 1:b] - path[a]
        if size > 1e-9:
            along = np.clip(off @ way / size, 0, size)
            off = off - along[:, None] * way / size
        far = np.linalg.norm(off, axis=1)
        k = int(far.argmax())
        if far[k] > tolerance:
            keep[a + 1 + k] = True
            todo += [(a, a + 1 + k), (a + 1 + k, b)]
    return path[keep]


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
