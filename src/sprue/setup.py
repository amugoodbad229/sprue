"""Before a print: the part on the bed of the chosen printer, turned the way it will be printed. Looking at it changes nothing on a machine."""
import math

import numpy as np

from . import mesh, printer, scene as sc, strong
from .replay import rgb

GAP = 5.0  # mm between copies
_k = np.arange(2000) + 0.5
_z, _a = 1 - _k / 1000, np.pi * (1 + 5 ** 0.5) * _k
BALL = np.stack([np.sqrt(1 - _z * _z) * np.cos(_a), np.sqrt(1 - _z * _z) * np.sin(_a), _z], 1)  # directions spread evenly
TURNS = {"x": [[1, 0, 0], [0, 0, -1], [0, 1, 0]], "y": [[0, 0, 1], [0, 1, 0], [-1, 0, 0]], "z": [[0, -1, 0], [1, 0, 0], [0, 0, 1]]}


def hull(points):
    """The convex outline round points in the plane, counter-clockwise."""
    points = np.unique(np.round(points, 4), axis=0).tolist()

    def half(row):
        out = []
        for p in row:
            while len(out) > 1 and (out[-1][0] - out[-2][0]) * (p[1] - out[-2][1]) <= (out[-1][1] - out[-2][1]) * (p[0] - out[-2][0]):
                out.pop()
            out.append(p)
        return out[:-1]
    return np.array(half(points) + half(points[::-1]))


def _sides(outline):
    """For every side of an outline a point on it and the direction that looks out."""
    way = np.roll(outline, -1, 0) - outline
    return outline, np.stack([way[:, 1], -way[:, 0]], 1) / np.linalg.norm(way, axis=1)[:, None]


def inside(points, outline):
    at, out = _sides(outline)
    return bool((((points[:, None] - at) * out).sum(-1) < 0.01).all())


def crop(outline, low, high):
    """The piece of a convex outline that lies in an upright rectangle."""
    for axis in (0, 1):
        for sign, end in ((1, high[axis]), (-1, low[axis])):
            kept = []
            for p, q in zip(outline, np.roll(outline, -1, 0)):
                a, b = sign * (end - p[axis]), sign * (end - q[axis])
                if a >= 0:
                    kept.append(p)
                if a * b < 0:
                    kept.append(p + (q - p) * a / (a - b))
            outline = np.array(kept)
    return outline


def _prism(outline, low, high):
    n = len(outline)
    a, b = np.c_[outline, np.full(n, low)], np.c_[outline, np.full(n, high)]
    c, d = np.roll(a, -1, 0), np.roll(b, -1, 0)
    fan = lambda p: np.stack([np.tile(p[0], (n - 2, 1)), p[1:-1], p[2:]], 1)
    return sc.solid(np.concatenate([fan(b), fan(a)[:, ::-1], np.stack([a, c, d], 1), np.stack([a, d, b], 1)]))


def _join(shapes):
    ends = np.cumsum([0, *(len(s[0]) for s in shapes)])
    return tuple(np.concatenate([s[k] + (ends[i] if k == 2 else 0) for i, s in enumerate(shapes)]) for k in range(3))


def _spans(outline, axis, spots):
    """Where the lines at `spots` across one axis enter and leave the outline."""
    for spot in spots:
        met = [p[1 - axis] + (q[1 - axis] - p[1 - axis]) * (spot - p[axis]) / (q[axis] - p[axis]) for p, q in zip(outline, np.roll(outline, -1, 0)) if (p[axis] - spot) * (q[axis] - spot) <= 0 and p[axis] != q[axis]]
        if met and max(met) - min(met) > 1:
            yield spot, min(met), max(met)


def bed(machine):
    """(outline of the bed, corner that must stay free or None, height), in the printer's own mm."""
    read = lambda key: np.array([[float(v) for v in p.split("x")] for p in ",".join(printer._names(machine.get(key))).replace(" ", "").split(",") if p])
    kept = read("bed_exclude_area")
    # shortcut: only a single rectangle is drawn, the few printers with several leave them to the engine's own check.
    kept = kept if len(kept) == 4 and np.ptp(kept, axis=0).all() else None
    return hull(read("printable_area")), kept, float(machine.get("printable_height") or 0)


def floor(film, outline, origin, kept=None):
    """The bed with a line every 10 mm and a strong one every 50 mm, counted from the printer's own zero. Its top is at height 0."""
    move = lambda shape: (shape[0] - [*origin, 0], *shape[1:])
    film.part("Build plate", move(_prism(outline, -2.4, -0.4)), film.material(rgb("#23272e"), 0.9))
    low, high = outline.min(0), outline.max(0)
    for name, strong, ink, wide in (("Grid 10 mm", False, "#414955", 0.3), ("Grid 50 mm", True, "#7b8696", 0.5)):
        rows = []
        for axis in (0, 1):
            spots = [v for v in np.arange(math.ceil(low[axis] / 10), math.floor(high[axis] / 10) + 1) * 10.0 if (v % 50 == 0) == strong]
            for spot, a, b in _spans(outline, axis, spots):
                rows.append(sc.slab(*(((spot - wide, a, -1), (spot + wide, b, 0)) if axis == 0 else ((a, spot - wide, -1), (b, spot + wide, 0)))))
        if rows:
            film.part(name, move(_join(rows)), film.material(rgb(ink), 0.9))
    if kept is not None:
        film.part("Kept free by the printer", move(sc.slab((*kept.min(0), -1), (*kept.max(0), 0.05))), film.material(rgb("#7f1d1d"), 0.9))


def _down(normal):
    """The shortest turn that makes a direction look straight down."""
    a, b = normal / np.linalg.norm(normal), np.array([0.0, 0, -1])
    if a @ b < -0.999999:
        return np.array(TURNS["x"]) @ TURNS["x"]
    v = np.cross(a, b)
    k = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])
    return np.eye(3) + k + k @ k / (1 + a @ b)


def hanging(tris, steep):
    """Which triangles hang too flat to be printed without something under them, with the part standing on height 0."""
    return (mesh.normals(tris)[0][:, 2] < -math.cos(math.radians(steep))) & (tris[..., 2].max(1) > 0.3)


def need(tris):
    """How much support a part asks for, as a function of the directions that look up (k, 3): formula 5 of de Castro and Sacht (2026).

    Every face counts with its area, its height over the lowest point and the square of how level it is. The sum over the faces is a
    cubic form of the direction, so the faces are only gone through once.
    """
    n, size = mesh.normals(tris)
    points = np.unique(np.round(tris.reshape(-1, 3), 4), axis=0)
    level = np.einsum("f,fj,fk->jk", size, n, n, optimize=True)
    tall = np.einsum("fi,fj,fk->ijk", tris.mean(1) * size[:, None], n, n, optimize=True)

    def ask(ways):
        low = np.concatenate([(points @ some.T).min(0) for some in np.array_split(ways, max(1, len(points) * len(ways) // 10 ** 7))])
        return np.einsum("ijk,di,dj,dk->d", tall, ways, ways, ways, optimize=True) - low * np.einsum("jk,dj,dk->d", level, ways, ways, optimize=True)
    return ask


def _feet(tris):
    """(directions of the large flat faces, how much stands on the bed with each of them down)."""
    n, size = mesh.normals(tris)
    _, group = np.unique(np.round(n, 2), axis=0, return_inverse=True)
    group = group.ravel()
    order = np.argsort(-np.bincount(group, size), kind="stable")[:80]
    ways = np.stack([np.bincount(group, size * n[:, k]) for k in range(3)], 1)[order]
    ways = np.concatenate([[[0, 0, -1.0]], ways[np.linalg.norm(ways, axis=1) > 1e-9]])
    ways /= np.linalg.norm(ways, axis=1)[:, None]
    return ways, np.array([size[(n @ way > 0.9999) & ((tris @ way).max() - tris.mean(1) @ way < 0.05)].sum() for way in ways])


def strongest(tris, stress, fits=lambda turn: True):
    """The turn in which the part keeps the most of its strength. Of those within a twentieth of that, the one that needs the least support."""
    ways, foot = _feet(tris)
    good = (foot > 1) & (foot >= 0.05 * foot.max())
    ups = -ways[good] if good.any() else BALL[::5]  # a part without a flat face stands on supports, so any way up will do
    left, ask = strong.kept(stress, ups), need(tris)(ups)
    order = np.lexsort((ask, -np.where(left > 0.95 * left.max(), left.max(), left)))
    turns = [_down(-ups[k]) for k in order]
    return next((t for t in turns if fits(t)), turns[0])


def best(tris):
    """The turn that needs the least support: on a flat face when one is within a tenth of the least, the largest of those, and else free."""
    ask = need(tris)
    told = ask(BALL)
    up, least, step = BALL[told.argmin()], told.min(), 0.05
    while step > 0.002:  # and on from the best of them
        side = np.linalg.svd(up[None])[2][1:]
        a = np.arange(8) * np.pi / 4
        near = up + step * (np.cos(a)[:, None] * side[0] + np.sin(a)[:, None] * side[1])
        near /= np.linalg.norm(near, axis=1)[:, None]
        told = ask(near)
        if told.min() < least:
            up, least = near[told.argmin()], told.min()
        else:
            step /= 2
    ways, foot = _feet(tris)
    told = ask(-ways)
    good = np.flatnonzero((told <= 1.1 * min(least, told.min())) & (foot > 1) & (foot >= 0.05 * foot.max()))
    return _down(ways[max(good, key=lambda i: round(foot[i], 1))] if len(good) else -up)


def touched(tris, point):
    """The triangle nearest to a point."""
    a, u, v = tris[:, 0], tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0]
    n, size = mesh.normals(tris)
    p = point - a
    off = np.einsum("ij,ij->i", p, n)
    area = np.maximum(2 * size, 1e-12)
    s, t = np.einsum("ij,ij->i", np.cross(p, v), n) / area, np.einsum("ij,ij->i", np.cross(u, p), n) / area
    beyond = np.maximum(0, np.maximum(np.maximum(-s, -t), s + t - 1)) * np.linalg.norm(np.stack([u, v]), axis=2).max(0)
    return int(np.argmin(np.where(size > 1e-9, abs(off) + beyond, np.inf)))


def lay(tris, copies, outline, kept=None):
    """(where every copy goes, whether all are on the bed). `tris` stands round the middle of its own rectangle."""
    foot, (wide, deep) = hull(tris[..., :2].reshape(-1, 2)), np.ptp(tris[..., :2], axis=(0, 1)) + GAP
    middle, room = (outline.min(0) + outline.max(0)) / 2, np.ptp(outline, axis=0)
    tried = []
    for across in range(1, copies + 1):
        rows = math.ceil(copies / across)
        spots = np.array([[k % across - (across - 1) / 2, (rows - 1) / 2 - k // across] for k in range(copies)]) * (wide, deep) + middle
        all_ = (foot[None] + spots[:, None]).reshape(-1, 2)
        good = inside(all_, outline)
        if good and kept is not None:
            good = not any((foot.min(0) + s < kept.max(0)).all() and (foot.max(0) + s > kept.min(0)).all() for s in spots)
        tried.append((not good, float((np.array([across * wide, rows * deep]) / room).max()), across, spots))
    bad, _, _, spots = min(tried, key=lambda t: t[:3])
    return spots, not bad


def show(tris, presets, copies, turn, then, face, film_path, scale=1.0):
    """Draws the scene and returns (the triangles as they lie on the bed, facts)."""
    machine, process = presets["machine"], presets["process"]
    outline, kept, high = bed(machine)
    steep = float(process.get("support_threshold_angle") or 0) or 45.0
    origin = (outline.min(0) + outline.max(0)) / 2

    def stand(turn):
        out = tris @ turn.T
        low, top = out.min((0, 1)), out.max((0, 1))
        return out - [(low[0] + top[0]) / 2, (low[1] + top[1]) / 2, low[2]]
    stress = strong.remembered(tris)  # the size of a part does not change where it is weak
    tris = tris * scale
    turn = np.array(turn, float).reshape(3, 3)
    if abs(turn @ turn.T - np.eye(3)).max() > 1e-3 or np.linalg.det(turn) < 0:
        raise mesh.Refused("--turn is not a rotation.")
    part = stand(turn)
    if face is not None:
        spots, _ = lay(part, copies, outline, kept)
        whole = np.concatenate([part + [*(s - origin), 0] for s in spots])
        turn = _down(mesh.normals(whole)[0][touched(whole, np.array(face, float))]) @ turn
    elif then == "strong":
        turn = strongest(tris, stress, lambda t: not np.ptp(stand(t)[..., 2]) > high > 0 and lay(stand(t), 1, outline, kept)[1])
    elif then == "best":
        turn = best(tris)
    elif then:
        turn = np.array(TURNS[then]) @ turn
    u, _, v = np.linalg.svd(turn)  # many small turns in a row stay a turn
    turn = u @ v
    part = stand(turn)
    spots, good = lay(part, copies, outline, kept)
    size = np.ptp(part, axis=(0, 1))
    why = None
    if size[2] > high > 0:
        why = f"{size[2]:.0f} mm tall, and the printer reaches {high:.0f} mm."
    elif not good:
        one = copies > 1 and lay(part, 1, outline, kept)[1]
        why = f"{copies} copies do not fit on the plate." if one else f"{size[0]:.0f} x {size[1]:.0f} mm does not fit on the plate."
    whole = np.concatenate([part + [*(s - origin), 0] for s in spots])
    film = sc.Scene()
    floor(film, outline, origin, kept)
    points, normals, _ = sc.solid(whole)
    corners = points.reshape(-1, 3, 3)
    hangs = hanging(corners, steep)
    for name, on, ink in (("Part", ~hangs, "#c9d1db"), ("Overhang", hangs, "#f59e0b")):
        some = np.repeat(on, 3)
        film.part(name, (points[some], normals[some], np.arange(some.sum()).reshape(-1, 3)), film.material(rgb(ink), 0.55))
    film.write(film_path, "Print setup", kind="setup")
    n, area = mesh.normals(part)
    first = lambda key: printer._names(process.get(key) or "0")[0]
    return whole, {
        "printer": machine["name"], "bed_mm": [*(round(float(v), 1) for v in np.ptp(outline, axis=0)), high], "plate": process["curr_bed_type"], "plates": printer.plates(machine, presets["filament"]),
        "process": process["name"], "layer_mm": float(first("layer_height")), "infill_percent": float(first("sparse_infill_density").rstrip("%")), "skin_mm": round(printer.skin(presets), 3), "filament": presets["filament"]["name"], "materials": printer.materials(machine["name"]),
        "part_mm": [round(float(v), 2) for v in size], "scale_percent": round(100 * scale, 2), "strength_percent": round(100 * float(strong.kept(stress, turn[2])[0])), "copies": copies, "turn": [round(float(v), 9) for v in turn.ravel()], "fits": why is None, "why_not": why,
        "overhang_mm2": round(float(area[hanging(part, steep)].sum()), 1), "touches_plate_mm2": round(float(area[(n[:, 2] < -0.9999) & (part[..., 2].max(1) < 0.05)].sum()), 1),
    }
