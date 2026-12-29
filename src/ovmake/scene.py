"""One GLB of a job on the machine: it plays like a film, and every kind of move is a part of its own.

A node with `extras.grows` = {"at": [seconds], "count": [n]} shows only its first n indices from that moment on. A viewer that
does not know this shows the finished job.
"""
import json
import math
import struct

import numpy as np

KEYS = 6000  # moments at which the head and the paths are placed; in between the head moves straight


class Scene:
    def __init__(self):
        self.body, self.views, self.accessors = bytearray(), [], []
        self.meshes, self.nodes, self.materials, self.roots = [], [], [], []
        self.channels, self.samplers = [], []

    def _add(self, data, kind, target=None):
        self.body.extend(b"\0" * (-len(self.body) % 4))
        self.views.append({"buffer": 0, "byteOffset": len(self.body), "byteLength": data.nbytes, **({"target": target} if target else {})})
        self.accessors.append({"bufferView": len(self.views) - 1, "componentType": 5125 if data.dtype.kind == "u" else 5126, "count": len(data), "type": kind})
        self.body.extend(data.tobytes())
        return len(self.accessors) - 1

    def material(self, color, rough=0.55, metal=0.0):
        self.materials.append({"doubleSided": True, "pbrMetallicRoughness": {"baseColorFactor": [*color, 1.0], "metallicFactor": metal, "roughnessFactor": rough}})
        return len(self.materials) - 1

    def part(self, name, mesh, material, grows=None, parent=None, **facts):
        """A mesh of (points in mm with z up, normals, triangles)."""
        points, normals, faces = mesh
        if not len(faces):
            return None
        up = lambda p: np.stack([p[:, 0], p[:, 2], -p[:, 1]], -1).astype("<f4")
        at = up(points * 0.001)
        spots = self._add(at, "VEC3", 34962)
        self.accessors[spots] |= {"min": at.min(0).tolist(), "max": at.max(0).tolist()}
        attributes = {"POSITION": spots, "NORMAL": self._add(up(normals), "VEC3", 34962)}
        index = self._add(faces.astype("<u4").ravel(), "SCALAR", 34963)
        self.meshes.append({"primitives": [{"attributes": attributes, "indices": index, "material": material}]})
        extras = {**facts, **({"grows": {"at": [round(float(t), 4) for t in grows[0]], "count": [int(c) for c in grows[1]]}} if grows else {})}
        return self.node({"name": name, "mesh": len(self.meshes) - 1, **({"extras": extras} if extras else {})}, parent)

    def node(self, node, parent=None):
        self.nodes.append(node)
        at = len(self.nodes) - 1
        self.roots.append(at) if parent is None else self.nodes[parent].setdefault("children", []).append(at)
        return at

    def move(self, node, times, points):
        p = np.stack([points[:, 0], points[:, 2], -points[:, 1]], -1).astype("<f4") * np.float32(0.001)
        t = np.asarray(times, "<f4")
        inputs = self._add(t, "SCALAR")
        self.accessors[inputs] |= {"min": [float(t[0])], "max": [float(t[-1])]}
        self.samplers.append({"input": inputs, "output": self._add(p, "VEC3"), "interpolation": "LINEAR"})
        self.channels.append({"sampler": len(self.samplers) - 1, "target": {"node": node, "path": "translation"}})

    def write(self, path, title, times=(), signals=(), **facts):
        doc = {
            "asset": {"version": "2.0", "generator": "ovmake", "extras": {"title": title, **facts}}, "scene": 0, "scenes": [{"nodes": self.roots}],
            "nodes": self.nodes, "meshes": self.meshes, "materials": self.materials, "accessors": self.accessors, "bufferViews": self.views,
        }
        if self.channels:
            extras = {"times": [round(float(t), 3) for t in times], "signals": [{"name": n, "values": [None if v is None or not math.isfinite(v) else round(float(v), 3) for v in values]} for n, values in signals]}
            doc["animations"] = [{"name": title, "channels": self.channels, "samplers": self.samplers, "extras": extras}]
        self.body.extend(b"\0" * (-len(self.body) % 4))
        doc["buffers"] = [{"byteLength": len(self.body)}]
        text = json.dumps(doc, separators=(",", ":"), allow_nan=False).encode()
        text += b" " * (-len(text) % 4)
        with open(path, "wb") as out:
            out.write(b"glTF" + struct.pack("<II", 2, 28 + len(text) + len(self.body)) + struct.pack("<I", len(text)) + b"JSON" + text)
            out.write(struct.pack("<I", len(self.body)) + b"BIN\0")
            out.write(self.body)


def watchable(seconds):
    """How long the film of a job is: a minute of work a second, but between 12 and 60 seconds."""
    return min(60.0, max(12.0, seconds / 60))


def thin(starts, points, sizes, budget):
    """Leaves out points in the middle of straight stretches, and after that of ever less straight ones, down to `budget`.

    starts: True where a new line begins. Returns the numbers of the points that stay.
    """
    keep, slack = np.arange(len(points)), 0.003
    while True:
        p, s, new = points[keep], sizes[keep], starts[keep]
        middle = np.zeros(len(keep), bool)
        if len(keep) > 2:
            a, b, c = p[:-2], p[1:-1], p[2:]
            way = c - a
            t = np.clip(np.einsum("ij,ij->i", b - a, way) / np.maximum(np.einsum("ij,ij->i", way, way), 1e-12), 0, 1)
            off = np.linalg.norm(a + way * t[:, None] - b, axis=1)
            middle[1:-1] = (off < slack) & ~new[1:-1] & ~new[2:] & (np.abs(s[1:-1] - s[2:]).max(1) < 0.02)
        # Never two neighbours in one go.
        middle &= np.arange(len(keep)) % 2 == 1 if (middle & (np.arange(len(keep)) % 2 == 1)).sum() * 2 >= middle.sum() else np.arange(len(keep)) % 2 == 0
        if middle.sum() > 0.02 * len(keep):
            keep = keep[~middle]
        elif len(keep) <= budget or slack > 1:
            return keep
        else:
            slack *= 2


def beads(starts, points, sizes, budget=100_000):
    """Lines of material as (mesh, for every triangle the number of the point it belongs to).

    sizes: width and height of the way to every point. The middle of a line runs through the points.
    """
    keep = thin(starts, points, sizes, budget)
    p, s, new = points[keep], sizes[keep].copy(), starts[keep].copy()
    if len(p) < 2:
        return (np.zeros((0, 3)), np.zeros((0, 3)), np.zeros((0, 3), int)), np.zeros(0, int)
    # A sharp corner starts a new piece, or the inside of the bend would turn over.
    d = np.diff(p, axis=0)
    size = np.linalg.norm(d, axis=1)
    d /= np.maximum(size, 1e-9)[:, None]
    sharp = np.r_[False, (np.einsum("ij,ij->i", d[:-1], d[1:]) < 0.3) & ~new[1:-1] & ~new[2:], False]
    order = np.sort(np.r_[np.arange(len(p)), np.flatnonzero(sharp)])
    again = np.r_[False, order[1:] == order[:-1]]
    p, s, new, keep = p[order], s[order], new[order] | again, keep[order]
    first = np.r_[new[1:], True]  # the last point of a piece
    d = np.zeros_like(p)
    way = np.diff(p, axis=0)
    way /= np.maximum(np.linalg.norm(way, axis=1), 1e-9)[:, None]
    ahead, behind = np.r_[way, [[0, 0, 0]]], np.r_[[[0, 0, 0]], way]
    d = np.where(first[:, None], 0, ahead) + np.where(new[:, None], 0, behind)
    d /= np.maximum(np.linalg.norm(d, axis=1), 1e-9)[:, None]
    s = np.where((new & ~first)[:, None], np.r_[s[1:], s[-1:]], s)  # the first point is as wide as the way that starts there
    side = np.stack([-d[:, 1], d[:, 0], np.zeros(len(d))], 1)
    flat = np.linalg.norm(side, axis=1) < 1e-3
    side[flat] = (1, 0, 0)
    side /= np.linalg.norm(side, axis=1)[:, None]
    up = np.cross(d, side)
    up[flat & (np.linalg.norm(up, axis=1) < 1e-6)] = (0, 1, 0)
    bend = np.where(new | first, 1.0, np.maximum(np.einsum("ij,ij->i", ahead, d), 0.6))
    wide, high = side * (s[:, :1] / 2 / bend[:, None]), up * (s[:, 1:] / 2)
    corners = np.stack([p + wide, p + high, p - wide, p - high], 1).reshape(-1, 3)
    normals = np.stack([side, up, -side, -up], 1).reshape(-1, 3)
    go = np.flatnonzero(~first)
    ring = np.array([[k, (k + 1) % 4, (k + 1) % 4 + 4, k, (k + 1) % 4 + 4, k + 4] for k in range(4)]).reshape(8, 3)[:, ::-1]
    tubes = (go[:, None, None] * 4 + ring)
    caps = np.array([[0, 1, 2], [0, 2, 3]])
    starts_, ends = np.flatnonzero(new & ~first), np.flatnonzero(first & ~new)
    faces = np.concatenate([tubes.reshape(-1, 3), (starts_[:, None, None] * 4 + caps).reshape(-1, 3), (ends[:, None, None] * 4 + caps[:, ::-1]).reshape(-1, 3)])
    owner = np.concatenate([np.repeat(go + 1, 8), np.repeat(starts_ + 1, 2), np.repeat(ends, 2)])
    turn = np.argsort(owner, kind="stable")
    return (corners, normals, faces[turn]), keep[owner[turn]]


def growth(owner, clock, moments):
    """When how many of the triangles are there: `clock` is the time at every point, `moments` when to look."""
    count = np.searchsorted(clock[owner], moments, side="right") * 3
    news = np.r_[True, np.diff(count) > 0]
    return moments[news], count[news]


def lathe(profile, n=48):
    """A round body from (radius, z) going up, as a mesh with crisp edges."""
    a = np.arange(n) / n * 2 * np.pi
    ring = np.c_[np.cos(a), np.sin(a)]
    points, normals, faces = [], [], []
    for k, ((r0, z0), (r1, z1)) in enumerate(zip(profile, profile[1:])):
        out = np.array([z1 - z0, r0 - r1], float)
        out /= max(np.hypot(*out), 1e-12)
        for r, z in ((r0, z0), (r1, z1)):
            points.append(np.c_[ring * r, np.full(n, z)])
            normals.append(np.c_[ring * out[0], np.full(n, out[1])])
        i, j = np.arange(n), (np.arange(n) + 1) % n
        faces.append(np.concatenate([np.c_[i, j, j + n], np.c_[i, j + n, i + n]]) + 2 * n * k)
    return np.concatenate(points), np.concatenate(normals), np.concatenate(faces)


def solid(tris, crease=30.0):
    """A part from its triangles: round faces smooth, edges sharper than `crease` degrees sharp."""
    corners = np.asarray(tris, float).reshape(-1, 3)
    face = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    size = np.linalg.norm(face, axis=1)
    keep = size > 1e-9
    corners, face = corners.reshape(-1, 3, 3)[keep].reshape(-1, 3), np.repeat(face[keep], 3, 0)
    unit = face / np.linalg.norm(face, axis=1)[:, None]
    _, spot, times = np.unique(np.round(corners * 1e4).astype(np.int64), axis=0, return_inverse=True, return_counts=True)
    order = np.argsort(spot, kind="stable")
    begin = np.cumsum(times) - times
    # Every corner with every corner at the same place.
    many = times[spot]
    a = np.repeat(np.arange(len(corners)), many)
    b = order[np.repeat(begin[spot], many) + np.arange(len(a)) - np.repeat(np.cumsum(many) - many, many)]
    near = (unit[a] * unit[b]).sum(1) > math.cos(math.radians(crease))
    soft = np.stack([np.bincount(a[near], face[b[near], k], len(corners)) for k in range(3)], 1)
    soft /= np.linalg.norm(soft, axis=1)[:, None]
    return corners, soft, np.arange(len(corners)).reshape(-1, 3)


def slab(low, high):
    """An upright box as a mesh."""
    low, high = np.asarray(low, float), np.asarray(high, float)
    points, normals, faces = [], [], []
    for axis in range(3):
        for end in (0, 1):
            u, v = (axis + 1) % 3, (axis + 2) % 3
            quad = np.tile(low, (4, 1))
            quad[:, axis] = (low, high)[end][axis]
            quad[[1, 2], u] = high[u]
            quad[[2, 3], v] = high[v]
            n = np.zeros(3)
            n[axis] = 2 * end - 1
            order = [[0, 1, 2], [0, 2, 3]] if end else [[0, 2, 1], [0, 3, 2]]
            faces.append(np.array(order) + 4 * len(points))
            points.append(quad)
            normals.append(np.tile(n, (4, 1)))
    return np.concatenate(points), np.concatenate(normals), np.concatenate(faces)


def moments(clock, length):
    """Up to KEYS different times out of `clock`, always with the first and the last."""
    pick = np.unique(np.r_[0, np.linspace(0, len(clock) - 1, min(KEYS, len(clock))).astype(int), len(clock) - 1])
    t = clock[pick]
    ok = np.r_[True, np.diff(t) > 1e-5]
    return pick[ok], t[ok]


def signals(clock, length, values):
    """The curves under the player, at 240 evenly spaced times."""
    times = np.linspace(0, length, 240)
    at = np.minimum(np.searchsorted(clock, times), len(clock) - 1)
    return times, [(name, np.asarray(v, float)[at]) for name, v in values]
