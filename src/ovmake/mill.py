"""Programs for a 3-axis CNC mill or router.

The part stands in a block of material, z up. It is cut in the order a machinist would: clear the bulk, finish the level
floors and the walls, drill the holes, then the curved faces with a ball. Clearing grows outwards from where the material is
already gone by the same bite each time, so the load on the tool stays even. Program zero is the front left corner of the
block, on its top.
"""
import math
import os

import numpy as np
import opencamlib as ocl
from raygeo.geo.algo.polylabel import find_largest_circle

from . import mesh, shapes as sh
from .mesh import Refused

# Starting values for carbide tools: cutting speed in m/min, feed for each cutting edge as a share of the tool's diameter, and how deep
# a clearing cut goes as a share of the diameter. They are on the careful side; a rigid machine takes more.
MATERIALS = {
    "aluminium": (150, 0.008, 0.35), "brass": (120, 0.008, 0.35), "steel": (70, 0.004, 0.2), "stainless": (45, 0.003, 0.15),
    "plastic": (150, 0.016, 0.7), "wood": (250, 0.02, 0.8), "plywood": (250, 0.018, 0.8), "foam": (300, 0.03, 1.5),
}
SAFE = 5.0  # above the block for every long move, mm
BITE = 0.3  # of the diameter, when clearing


def tool(kind, diameter, material, machine, flutes=2):
    speed, bite, deep = MATERIALS[material]
    rpm = min(machine["rpm"], speed * 1000 / (math.pi * diameter))
    if kind == "drill":
        rpm = min(rpm, speed * 400 / (math.pi * diameter))
    feed = min(machine["feed"], rpm * flutes * bite * diameter)
    name = {"flat": "flat end mill", "ball": "ball end mill", "drill": "drill"}[kind]
    return {"name": f"{diameter:g} mm {name}", "kind": kind, "diameter": diameter, "rpm": round(rpm), "feed": round(feed),
            "plunge": round(feed * (0.5 if kind == "drill" else 0.3)), "down": round(deep * diameter, 2)}


class Block:
    """The part in its block, and what a tool from above has to stay out of at every depth."""

    def __init__(self, tris, side, above, below):
        low, high = tris.min((0, 1)), tris.max((0, 1))
        self.move = np.array([side - low[0], side - low[1], -above - high[2]])
        self.tris = tris + self.move
        self.low, self.high = low + self.move, high + self.move
        self.size = np.array([high[0] - low[0] + 2 * side, high[1] - low[1] + 2 * side, high[2] - low[2] + above + below])
        self.outline = [sh.box((0, 0), self.size)]
        self.normals = mesh.normals(self.tris)[0]
        self.lowest = self.tris[..., 2].min(1)
        self.kept, self.dark = {}, {}
        self.filled = []  # holes left to the drill

    def shadow(self, z):
        """Everything of the part above z, seen from above. A level face at z itself is not in the way of a tool standing on it."""
        z = round(z, 4)
        if z not in self.dark:
            over = (self.normals[:, 2] > 1e-6) & (self.lowest > z + 1e-3)
            higher = min((h for h in self.dark if h > z), default=None)  # what was dark further up is dark here too
            if higher is not None:
                over &= self.lowest <= higher + 1e-3
            self.dark[z] = sh.union([*self.dark.get(higher, []), *mesh.section(self.tris, z + 1e-3), *self.tris[over][..., :2]])
        return sh.union([*self.dark[z], *self.filled]) if self.filled else self.dark[z]

    def room(self, z, radius, leave=0.0):
        """Where the middle of a tool may be at z, as [(outline, holes)]."""
        reach = radius + 2
        return sh.pieces(sh.minus([sh.box((-reach, -reach), self.size[:2] + reach)], sh.grow(self.shadow(z), radius + leave)))


def holes(block, widest):
    """Round holes that go straight down and are open at the top: [x, y, diameter, top, bottom]."""
    levels = sorted({round(float(z), 3) for z in (block.low[2], block.high[2], *(z for z, _ in mesh.flats(block.tris)))})
    found = []
    for low, high in zip(levels, levels[1:]):
        for loop in mesh.section(block.tris, (low + high) / 2 + 1e-4):
            if mesh.area(loop) > 0:
                continue
            x, y = (loop.min(0) + loop.max(0)) / 2
            away = np.hypot(loop[:, 0] - x, loop[:, 1] - y)
            r = away.max()  # the corners of a faceted circle lie on the true one
            if 2 * r > widest or len(loop) < 8 or np.ptp(away) > 0.02 * r + 0.01:
                continue
            same = next((h for h in found if math.hypot(h[0] - x, h[1] - y) < 0.02 and abs(h[2] - 2 * r) < 0.02 and abs(h[3] - low) < 1e-3), None)
            if same:
                same[3] = high
            else:
                found.append([float(x), float(y), round(float(2 * r), 2), high, low])
    # Something over it, or a wider part of the same hole, is found by looking straight down.
    return [h for h in found if not sh.inside(h[:2], block.shadow(h[3] + 1e-3))]


def _front(done, before, room, step):
    """The parts of the edge of `done` that reach into the material, as open paths."""
    inner = sh.grow(room, -0.03)
    out = []
    for loop in done:
        path = sh.spaced(loop, step)
        new = sh.within(path, inner) & ~sh.within(path, before)
        if new.all():
            out.append(path)
            continue
        # Start at a gap, so that no path is broken where the loop happens to begin.
        first = int(np.argmin(new))
        path, new = np.roll(path[:-1], -first, axis=0), np.roll(new[:-1], -first)
        edges = np.flatnonzero(np.diff(np.r_[False, new, False].astype(int)))
        out += [path[a:b] for a, b in zip(edges[::2], edges[1::2]) if b - a > 1]
    return out


def clear(block, z, spec, leave=0.0):
    """Paths that empty every reachable area at z: [(entry, path)], entry None for a start outside the material."""
    r, over = spec["diameter"] / 2, BITE * spec["diameter"]
    rooms = block.room(z, r, leave)
    key = (r, repr([[np.round(loop, 2).tolist() for loop in (outer, *islands)] for outer, islands in rooms]))
    if key not in block.kept:  # straight walls give the same outline at every depth
        block.kept[key] = _clear(block, rooms, r, over)
    return block.kept[key]


def _clear(block, rooms, r, over):
    out = []
    outside = sh.minus([sh.box((-r - 2, -r - 2), block.size[:2] + r + 2)], sh.grow(block.outline, r))
    for outer, islands in rooms:
        room = [outer, *islands]
        done = sh.both(outside, room)
        entry = None
        if not done:
            if mesh.area(outer) < 0.05:
                continue
            (x, y), space = _pole(outer, islands)
            wide = min(0.8 * r, space)
            if wide < 0.15 * r:
                continue  # too tight to go down in a spiral: left for a smaller tool, and the check says so
            entry = (x, y, wide)
            done = sh.grow([_disc(x, y, wide)], 0.01)
        first = len(out)
        for _ in range(4000):
            before, done = done, sh.both(sh.grow(done, over), room)
            paths = _front(done, before, room, 0.4 * r)
            if not paths:
                break
            out += [[None, path] for path in paths]
        for loop in room:  # and once along the walls
            out.append([None, sh.spaced(loop, 5)])
        if entry and len(out) > first:
            out[first][0] = entry
    return out


def _disc(x, y, r, n=32):
    a = np.arange(n) / n * 2 * np.pi
    return np.c_[x + r * np.cos(a), y + r * np.sin(a)]


def _pole(outer, islands):
    """The point of an area farthest from its edges."""
    found = find_largest_circle(outer, islands)
    return (found[0], float(found[1]))


class Program:
    """Moves of one operation: rows of x, y, z, feed. A feed of 0 is a rapid move."""

    def __init__(self, title, spec):
        self.title, self.tool, self.rows = title, spec, []

    def at(self):
        return self.rows[-1] if self.rows else None

    def go(self, x, y, z, feed=0.0):
        self.rows.append((float(x), float(y), float(z), float(feed)))

    def over(self, x, y, z=SAFE):
        """Up, across and down to `z`, which has to be free of material."""
        here = self.at()
        if here is None:
            self.go(x, y, SAFE)
        else:
            if here[2] < SAFE:
                self.go(here[0], here[1], SAFE)
            self.go(x, y, SAFE)
        if z < SAFE:
            self.go(x, y, z)

    def follow(self, path, feed=None):
        for p in path:
            self.go(*p, feed or self.tool["feed"])


def _join(program, paths, z, top, r, room):
    """Runs flat paths at z. It stays down between two of them when the way is already clear and inside `room`, where the tool may be."""
    done, room = [], sh.grow(room, 0.02) if len(paths) else []
    for entry, path in paths:
        x, y = path[0]
        here = program.at()
        if entry:
            ex, ey, wide = entry
            program.over(ex + wide, ey, min(top + 0.5, SAFE))
            drop = 2 * math.pi * wide * math.tan(math.radians(3))
            turns = max(1, math.ceil((min(top + 0.5, SAFE) - z) / drop))
            a = np.linspace(0, 2 * np.pi * turns, 24 * turns + 1)
            start = min(top + 0.5, SAFE)
            program.follow(np.c_[ex + wide * np.cos(a), ey + wide * np.sin(a), start + (z - start) * a / a[-1]], program.tool["feed"] * 0.5)
            program.follow(np.c_[ex + wide * np.cos(a[:25]), ey + wide * np.sin(a[:25]), np.full(25, z)])
            program.go(x, y, z, program.tool["feed"])
            done.append(_disc(ex, ey, wide))
        elif here is not None and abs(here[2] - z) < 1e-6 and _open(here, (x, y), done, r, room):
            program.go(x, y, z, program.tool["feed"])
        else:
            program.over(x, y, min(top + 0.5, SAFE))
            program.go(x, y, z, program.tool["plunge"])
        lean = sh.thin(path, 0.003)
        program.follow(np.c_[lean, np.full(len(lean), z)])
        done.append(path)


def _open(a, b, done, r, room):
    """Whether the straight way from a to b was cut before: every point of it is close to a path already run."""
    a, b = np.array(a[:2]), np.array(b)
    size = np.linalg.norm(b - a)
    if size < 1e-6:
        return True
    if size > 12 * r or not done:
        return False
    spots = a + (b - a) * np.linspace(0, 1, max(3, int(size / (0.3 * r))))[:, None]
    near = np.concatenate(done[-60:])
    return bool(sh.within(spots, room).all()) and bool((np.hypot(*(spots[:, None] - near[None]).transpose(2, 0, 1)).min(1) < 0.55 * r).all())


def _levels(top, floors, bottom, step):
    """Depths from top to bottom: on every floor, and no more than `step` apart."""
    stops = sorted({round(z, 4) for z in floors if bottom < z < top} | {round(bottom, 4)}, reverse=True)
    out, here = [], top
    for stop in stops:
        n = math.ceil((here - stop) / step - 1e-6)
        out += [here + (stop - here) * i / n for i in range(1, n + 1)]
        here = stop
    return out


def surface(tris):
    """The part for `drop`: a tool from above only ever touches what faces up."""
    s = ocl.STLSurf()
    for t in tris[mesh.normals(tris)[0][:, 2] > 1e-6]:
        s.addTriangle(ocl.Triangle(*[ocl.Point(*map(float, p)) for p in t]))
    return s


def cutter(spec, extra=0.0):
    make = ocl.BallCutter if spec["kind"] == "ball" else ocl.CylCutter
    return make(spec["diameter"] + 2 * extra, 500.0)


def drop(surf, cut, xy, floor=-1e4):
    """How low the tip of a tool can go at every point (n, 2), and where it then touches the part."""
    job = ocl.BatchDropCutter()
    job.setSTL(surf)
    job.setCutter(cut)
    job.setThreads(os.cpu_count() or 1)
    for x, y in np.asarray(xy, float).tolist():
        job.appendPoint(ocl.CLPoint(x, y, floor))
    job.run()
    points = job.getCLPoints()
    touch = [p.getCC() for p in points]
    return np.array([p.z for p in points]), np.array([(c.x, c.y, c.z) for c in touch])


def curved(block, spec, floor, height, pitch=0.1):
    """Back and forth over everything that is neither level nor upright, as runs of points (n, 3)."""
    n = block.normals[:, 2]
    slope = (n > 0.02) & (n < 0.9995) & (block.lowest >= floor - 1e-6)
    if not slope.any():
        return []
    r = spec["diameter"] / 2
    over = 2 * math.sqrt(2 * r * height - height ** 2)
    area = sh.union(block.tris[slope][..., :2])
    area = sh.grow([p for p in area if abs(mesh.area(p)) > 0.05], 0.3 * r)
    if not area:
        return []
    edge = np.concatenate([np.asarray(loop) for loop in area])
    low, high = edge.min(0), edge.max(0)
    runs = []
    for i, y in enumerate(np.arange(low[1], high[1] + over, over)):
        x = np.arange(low[0], high[0] + pitch, pitch)
        line = np.c_[x, np.full(len(x), y)][:: 1 if i % 2 == 0 else -1]
        edges = np.flatnonzero(np.diff(np.r_[False, sh.within(line, area), False].astype(int)))
        runs += [line[a:b] for a, b in zip(edges[::2], edges[1::2]) if b - a > 1]
    if not runs:
        return []
    surf, cut = surface(block.tris), cutter(spec)
    parts, own, link = [runs[0]], [0], [False]  # link: the way over to the next run, when that is near
    for run in runs[1:]:
        gap = np.linalg.norm(run[0] - parts[-1][-1])
        if gap < spec["diameter"]:
            n = max(2, math.ceil(gap / pitch))
            parts.append(parts[-1][-1] + (run[0] - parts[-1][-1]) * np.arange(1, n)[:, None] / n)
            own, link = [*own, own[-1]], [*link, True]
        parts.append(run)
        own, link = [*own, own[-1] + (gap >= spec["diameter"])], [*link, False]
    sizes = list(map(len, parts))
    xy, own, link = np.concatenate(parts), np.repeat(own, sizes), np.repeat(link, sizes)
    path = np.c_[xy, drop(surf, cut, xy, floor)[0]]
    ends = np.where(link, np.nan, path[:, 2])  # beside the part a link does not go down further than its two ends
    before, after = np.arange(len(ends)), np.arange(len(ends))
    before[link], after[link] = 0, len(ends)
    before, after = np.maximum.accumulate(before), np.minimum.accumulate(after[::-1])[::-1]
    least = np.where(link, np.minimum(ends[before], ends[after]), floor)
    path[:, 2] = np.maximum(path[:, 2], least)
    unsure = np.r_[own[1:] == own[:-1], False]  # the way from this point to the next
    for _ in range(5):  # halve every step that is not straight on the part
        at = np.flatnonzero(unsure)
        if not len(at):
            break
        middle = (path[at] + path[at + 1]) / 2
        lower = np.minimum(least[at], least[at + 1])
        z = np.maximum(drop(surf, cut, middle[:, :2], floor)[0], lower)
        bent = abs(z - middle[:, 2]) > 0.005
        at, middle = at[bent], np.c_[middle[bent, :2], z[bent]]
        least = np.insert(least, at + 1, lower[bent])
        path, own = np.insert(path, at + 1, middle, axis=0), np.insert(own, at + 1, own[at])
        unsure = np.zeros(len(path), bool)
        fresh = at + 1 + np.arange(len(at))
        unsure[fresh] = unsure[fresh - 1] = True
    return np.split(path, np.flatnonzero(np.diff(own)) + 1)


def plan(tris, material="aluminium", machine=None, *, side=None, above=1.0, below=6.0, rough=None, finish=None, ball=None, leave=0.3, scallop=0.01, only_top=False):
    """Everything one clamping needs: (block, [Program], [notes])."""
    machine = {"rpm": 12000, "feed": 1500, "size": None, **(machine or {})}
    if material not in MATERIALS:
        raise Refused(f"No cutting values for {material}. Known: {', '.join(MATERIALS)}.")
    size = np.ptp(tris, axis=(0, 1))
    narrow = min(size[:2])
    rough = rough or (3 if narrow < 25 else 6 if narrow < 150 else 10)
    finish = finish or max(1.0, round(rough * 2 / 3))
    ball = ball or finish
    side = rough + 2 if side is None else side
    block = Block(tris, side, above, below)
    big, small, dome = tool("flat", rough, material, machine), tool("flat", finish, material, machine), tool("ball", ball, material, machine)
    notes, out = [], []
    floors = [z for z, _ in mesh.flats(block.tris)]
    bottom = block.low[2]
    if only_top:  # the second side: no deeper than its lowest floor, because the walls are done and the vice holds them
        faces = (block.normals[:, 2] > 0.02) & (block.lowest > bottom + 1e-3)
        bottom = float(block.lowest[faces].min())
    drilled = [h for h in holes(block, max(10.0, 1.6 * finish)) if h[2] < 1.6 * finish + 0.01] if not only_top else []
    block.filled = [_disc(h[0], h[1], h[2] / 2 - 0.1).tolist() for h in drilled]  # thinner than the drill, which then takes it all

    # 1. the bulk
    job, top = Program("Clear the bulk", big), 0.0
    for z in _levels(0.0, [f + leave for f in floors], bottom, big["down"]):
        _join(job, clear(block, z, big, leave), z, top, rough / 2, [loop for outer, islands in block.room(z, rough / 2, leave) for loop in (outer, *islands)])
        top = z
    out.append(job)
    # 2. level floors, exactly
    job = Program("Finish the floors", small)
    for z, _ in mesh.flats(block.tris):
        if z < bottom - 1e-6:
            continue
        n = block.normals[:, 2] > 0.99999
        flat = sh.union(block.tris[n & (abs(block.tris[:, 0, 2] - z) < 2e-3)][..., :2])
        flat = sh.minus(flat, block.shadow(z + 0.01)) if flat else []
        if not flat:
            continue
        near = sh.grow(flat, finish / 2 + 0.3)
        for outer, islands in block.room(z, finish / 2):
            room = sh.both([outer, *islands], near)
            while room:
                for loop in room:
                    _join(job, [(None, sh.spaced(loop, 5))], z, z + leave + 0.2, finish / 2, [outer, *islands])
                room = sh.grow(room, -0.45 * finish)
    out.append(job)
    # 3. upright walls, exactly
    job = Program("Finish the walls", small)
    steep = (abs(block.normals[:, 2]) < 0.02) & (np.ptp(block.tris[..., 2], axis=1) > 0.05)
    if steep.any():
        walls = block.tris[steep][..., 2]
        for z in _levels(float(min(walls.max(), 0)), floors, bottom, max(small["down"], 0.5 * finish)):
            touched = (walls.min(1) < z + small["down"]) & (walls.max(1) > z + 1e-3)
            if not touched.any():
                continue
            for outer, islands in block.room(z, finish / 2):
                for loop in (outer, *islands):
                    if _edge(loop, block, finish / 2):
                        continue
                    _join(job, [(None, sh.spaced(loop, 5))], z, z + small["down"], finish / 2, [outer, *islands])
    out.append(job)
    # 4. holes, before the ball could fall into them
    for wide in sorted({h[2] for h in drilled}):
        spec = tool("drill", wide, material, machine)
        job = Program(f"Drill {wide:g} mm", spec)
        for x, y, _, high, low in [h for h in drilled if h[2] == wide]:
            through = low - block.low[2] < 1e-3
            end = low - (min(0.3 * wide + 0.3, max(below - 0.5, 0)) if through else 0)
            job.over(x, y, min(high + 1, SAFE))
            here = high
            while here > end + 1e-6:
                here = max(end, here - wide)
                job.go(x, y, here, spec["plunge"])
                job.go(x, y, min(high + 1, SAFE))
                if here > end + 1e-6:
                    job.go(x, y, here + 0.3)
        out.append(job)
    # 5. curved and sloping faces
    job = Program("Finish the curved faces", dome)
    for run in curved(block, dome, bottom, scallop):
        job.over(run[0, 0], run[0, 1], min(run[0, 2] + 1.5, SAFE))
        for row in np.split(run, np.flatnonzero(np.diff(run[:, 1])) + 1):
            xz = sh.thin(row[:, [0, 2]], 0.002) if len(row) > 2 else row[:, [0, 2]]
            job.follow(np.c_[xz[:, 0], np.full(len(xz), row[0, 1]), xz[:, 1]])
    out.append(job)
    for job in out:
        if job.rows:
            x, y, *_ = job.at()
            job.go(x, y, SAFE)
    out = [job for job in out if job.rows]
    _soften(out)
    return block, out, notes


def _soften(jobs):
    """Slows the rapid moves down that would meet material: they stop above it and plunge at a cutting feed."""
    from .check import crashes
    for job, hits in zip(jobs, crashes(jobs)):
        for k, deep in reversed(hits):
            x, y, z, _ = job.rows[k]
            job.rows[k:k + 1] = [(x, y, min(z + deep + 0.5, SAFE), 0.0), (x, y, z, float(job.tool["plunge"]))]


def _edge(loop, block, r):
    """Whether a loop is only the outer limit of the working area."""
    p = np.asarray(loop)
    return bool(((p < -r - 1.9) | (p > block.size[:2] + r + 1.9)).any(1).all())
