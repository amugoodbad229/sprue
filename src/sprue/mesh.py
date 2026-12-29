"""Triangles of a part, in mm with z up."""
import struct
from pathlib import Path

import numpy as np


class Refused(ValueError):
    """Why nothing was made, in words for the person who asked."""


def read(path):
    """The triangles of an STL file, (n, 3, 3)."""
    data = Path(path).read_bytes()
    count = struct.unpack_from("<I", data, 80)[0] if len(data) >= 84 else -1
    if len(data) == 84 + 50 * count:
        rows = np.frombuffer(data, np.dtype([("n", "<3f4"), ("p", "<f4", (3, 3)), ("a", "<u2")]), count, 84)
        out = rows["p"].astype(float)
    elif data.lstrip()[:5] == b"solid":
        out = np.array([line.split()[1:4] for line in data.splitlines() if line.split()[:1] == [b"vertex"]], float).reshape(-1, 3, 3)
    else:
        raise Refused(f"{Path(path).name} is not an STL file. Export the part as STL, in mm.")
    if not len(out) or not np.isfinite(out).all():
        raise Refused(f"{Path(path).name} has no usable surface in it.")
    return out


def write(path, tris):
    rows = np.zeros(len(tris), np.dtype([("n", "<3f4"), ("p", "<f4", (3, 3)), ("a", "<u2")]))
    rows["p"] = tris
    Path(path).write_bytes(b"\0" * 80 + struct.pack("<I", len(tris)) + rows.tobytes())


def normals(tris):
    n = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    size = np.linalg.norm(n, axis=1)
    return n / np.maximum(size, 1e-30)[:, None], size / 2


def volume(tris):
    return float(np.einsum("ij,ij->i", tris[:, 0], np.cross(tris[:, 1], tris[:, 2])).sum() / 6)


def weld(tris):
    points, index = np.unique(np.round(tris.reshape(-1, 3), 4), axis=0, return_inverse=True)
    return points, index.reshape(-1, 3)


def open_edges(tris):
    """How many edges do not have exactly one neighbour on the other side: 0 for a closed solid."""
    faces = weld(tris)[1]
    faces = faces[(faces[:, 0] != faces[:, 1]) & (faces[:, 1] != faces[:, 2]) & (faces[:, 2] != faces[:, 0])]
    edges = np.sort(faces[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2), axis=1)
    return int((np.unique(edges, axis=0, return_counts=True)[1] % 2).sum())


def section(tris, z):
    """The outlines at height `z`: closed loops (n, 2), counter-clockwise round material and clockwise round holes."""
    high = tris[..., 2] > z
    cut = tris[high.any(1) & ~high.all(1)]
    if not len(cut):
        return []
    points, faces = weld(cut)
    high = points[:, 2] > z
    after, spot = {}, {}
    for face in faces:
        ends = {}
        for a, b in ((face[0], face[1]), (face[1], face[2]), (face[2], face[0])):
            if high[a] != high[b]:
                key = (min(a, b), max(a, b))
                k = (z - points[a, 2]) / (points[b, 2] - points[a, 2])
                spot[key] = points[a, :2] + (points[b, :2] - points[a, :2]) * k
                ends[bool(high[a])] = key
        if len(ends) == 2:
            after.setdefault(ends[False], []).append(ends[True])
    loops = []
    while after:
        first = here = next(iter(after))
        loop = []
        while here in after:
            loop.append(spot[here])
            ways = after[here]
            step = ways.pop()
            if not ways:
                del after[here]
            here = step
            if here == first:
                break
        if here == first and len(loop) > 2:
            loops.append(np.array(loop[::-1]))
    return loops


def area(loop):
    x, y = np.asarray(loop).T
    return float((x * np.roll(y, -1) - np.roll(x, -1) * y).sum() / 2)


def flats(tris):
    """Heights of the level faces that look up, with their size in mm2, highest first."""
    n, size = normals(tris)
    up = n[:, 2] > 0.99999
    levels, index = np.unique(np.round(tris[up, 0, 2], 3), return_inverse=True)
    total = np.bincount(index, size[up]) if len(levels) else []
    return sorted(((float(z), float(a)) for z, a in zip(levels, total) if a > 0.5), reverse=True)


def box(low, high):
    """The triangles of a box."""
    corners = np.array(np.meshgrid(*zip(low, high), indexing="ij"), float).reshape(3, -1).T
    return corners[[[0, 1, 3], [0, 3, 2], [4, 6, 7], [4, 7, 5], [0, 4, 5], [0, 5, 1], [2, 3, 7], [2, 7, 6], [0, 2, 6], [0, 6, 4], [1, 5, 7], [1, 7, 3]]]
