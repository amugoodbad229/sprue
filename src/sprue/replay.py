"""The job as a film in a GLB: the 3D print, the block under the mill, the sheet under the laser."""
import math

import numpy as np

from . import mesh, scene as sc
from .check import RAPID
from .stock import Stock

# sRGB, as linear numbers further down.
PATHS = {
    "Clear the bulk": "#f59e0b", "Finish the floors": "#38bdf8", "Finish the walls": "#2dd4bf", "Finish the deep floors": "#0ea5e9", "Finish the deep walls": "#14b8a6", "Finish the curved faces": "#a78bfa", "Drill": "#f472b6",
    "Outer wall": "#f97316", "Inner wall": "#fbbf24", "Overhang wall": "#3b82f6", "Sparse infill": "#ef4444", "Internal solid infill": "#a855f7",
    "Top surface": "#22c55e", "Bottom surface": "#16a34a", "Bridge": "#60a5fa", "Wave overhang": "#22d3ee", "Internal Bridge": "#60a5fa", "Gap infill": "#e5e7eb", "Support": "#4ade80",
    "Support interface": "#15803d", "Support transition": "#15803d", "Skirt": "#94a3b8", "Brim": "#94a3b8", "Ironing": "#fda4af", "Custom": "#64748b",
    "Cut": "#f97316", "Engrave": "#38bdf8", "Rapid": "#94a3b8",
}
STOCK = {"aluminium": ("#c3c8cf", 0.35, 0.2), "brass": ("#d9b44a", 0.35, 0.2), "steel": ("#9aa1a9", 0.35, 0.2), "stainless": ("#b4b9bf", 0.3, 0.2),
         "plastic": ("#e8e6df", 0.6, 0.0), "wood": ("#c79a63", 0.85, 0.0), "plywood": ("#d3ab76", 0.85, 0.0), "foam": ("#9cc3e6", 0.95, 0.0)}


def rgb(code):
    v = np.array([int(code[i:i + 2], 16) for i in (1, 3, 5)]) / 255
    return [round(float(c), 4) for c in np.where(v <= 0.04045, v / 12.92, ((v + 0.055) / 1.055) ** 2.4)]


def color(name):
    return rgb(next((c for k, c in PATHS.items() if name.startswith(k)), "#e2e8f0"))


def _mill_tool(spec, sink=0.0):
    """The tool from its tip up, in its holder."""
    r = spec["diameter"] / 2
    tall = max(25.0, 5 * spec["diameter"], sink + 8)
    if spec["kind"] == "ball":
        a = np.linspace(0, np.pi / 2, 13)
        tip = [(r * math.sin(t), r - r * math.cos(t)) for t in a]
    elif spec["kind"] == "drill":
        tip = [(0, 0), (r, r / math.tan(math.radians(59)))]
    else:
        tip = [(0, 0), (r, 0)]
    grip = max(9.0, 1.6 * r)
    return sc.lathe([*tip, (r, tall)]), sc.lathe([(0, tall), (grip, tall), (grip * 1.25, tall + 6), (grip * 1.25, tall + 22), (0, tall + 22)])


def mill(path, title, block, jobs, material, frames=24, under=None):
    """The block while it is cut. Every operation is a path of its own, and the block is drawn `frames` times on the way.

    under: the part itself with the slab on it that held it, as (its triangles in the block, thickness of the slab)."""
    film = sc.Scene()
    rows = [np.asarray(job.rows, float) for job in jobs]
    seconds = []
    for r in rows:
        way = np.linalg.norm(np.diff(r[:, :3], axis=0), axis=1)
        seconds.append(np.r_[0, np.cumsum(way / np.where(r[1:, 3] > 0, r[1:, 3], RAPID) * 60)])
    ends = np.cumsum([s[-1] for s in seconds])
    whole = float(ends[-1])
    length = sc.watchable(whole)
    clocks = [(s + end - s[-1]) * length / whole for s, end in zip(seconds, ends)]

    look, rough, metal = STOCK[material]
    skin = film.material(rgb(look), rough, metal)
    size = np.array([*block.size[:2], under[1]]) if under else block.size
    if under:
        film.part("Part", sc.solid(under[0]), skin)
    stuff = Stock(size, max(0.3, math.sqrt(block.size[0] * block.size[1] / 32_000)))
    if block.view:
        stuff.height[:] = block.view.top(stuff.x[None].clip(0.01, size[0] - 0.01), stuff.y[:, None].clip(0.01, size[1] - 0.01)).reshape(stuff.height.shape)
    shots = [(0.0, stuff.mesh())]
    for r, clock, job in zip(rows, clocks, jobs):
        n = max(1, round(frames * (clock[-1] - clock[0]) / length))
        stops = np.unique(np.searchsorted(clock, np.linspace(clock[0], clock[-1], n + 1)[1:]).clip(1, len(clock) - 1))
        for k in stuff.run(r, job.tool, stops.tolist()):
            shots.append((float(clock[k]), stuff.mesh()))
    for (t, shape), (until, _) in zip(shots, [*shots[1:], (None, None)]):
        count = shape[2].size
        if not count:  # all of it is gone
            continue
        film.part("Material", shape, skin, ([t], [count]) if until is None else ([t, until], [count, 0]))

    grey, steel, dark = film.material(rgb(PATHS["Rapid"]), 0.8), film.material(rgb("#d7dbe0"), 0.25, 0.2), film.material(rgb("#3f4650"), 0.5, 0.2)
    head = film.node({"name": "Tool"})
    line = max(0.12, min(0.3, float(block.size[:2].max()) / 400))
    where, when = [], []
    for k, (job, r, clock) in enumerate(zip(jobs, rows, clocks)):
        end = float(clock[-1])
        pick, t = sc.moments(clock, length)
        where.append(r[pick, :3])
        when.append(t)
        for name, cutting, ink, wide in ((job.title, r[:, 3] > 0, film.material(color(job.title), 0.6), line), ("Rapid moves", r[:, 3] == 0, grey, line * 0.5)):
            # A way starts where the one before it ended: that point belongs to both.
            on = np.flatnonzero(cutting & (np.arange(len(r)) > 0))
            if not len(on):
                continue
            begins = np.r_[True, np.diff(on) > 1]
            spots = np.sort(np.r_[on, on[begins] - 1])
            starts = np.zeros(len(spots), bool)
            starts[np.flatnonzero(begins) + np.arange(begins.sum())] = True
            shape, owner = sc.beads(starts, r[spots, :3], np.full((len(spots), 2), wide), 60_000)
            if len(shape[2]):
                at, count = sc.growth(owner, clock[spots], t)
                last = k == len(jobs) - 1
                film.part(name, shape, ink, (np.r_[at, end + (1e-3 if last else 0)], np.r_[count, 0]))
        begin = float(clock[0]) if k else 0.0
        for part, (shape, ink) in zip((job.tool["name"], "Tool holder"), zip(_mill_tool(job.tool, -float(r[:, 2].min())), (steel, dark))):
            film.part(part, shape, ink, ([begin], [shape[2].size]) if k == len(jobs) - 1 else ([begin, end], [shape[2].size, 0]), head)
    when, where = np.concatenate(when), np.concatenate(where)
    ok = np.r_[True, np.diff(when) > 0]
    film.move(head, when[ok], where[ok])
    clock, r = np.concatenate(clocks), np.concatenate(rows)
    times, told = sc.signals(clock, length, [("Machine time (min)", clock / length * whole / 60), ("Tool tip height (mm)", r[:, 2]), ("Feed (mm/min)", np.where(r[:, 3] > 0, r[:, 3], RAPID))])
    film.write(path, title, times, told, seconds=round(whole))


def printed(path, title, moves, features, machine):
    """The print, bead by bead, on the piece of the printer's bed around it. moves: the rows ovslice wrote."""
    from . import setup
    film = sc.Scene()
    m = np.asarray(moves, float)
    kind = m[:, 7].astype(int)
    made = (kind == 10) & (m[:, 3] > 0) & (m[:, 4] > 0)
    laid = made & (np.array([features[int(f)] != "Custom" for f in m[:, 8]]))
    if not laid.any():
        raise mesh.Refused("The slicer laid down no material.")
    first, last = np.flatnonzero(laid)[[0, -1]]
    m, kind, laid = m[max(0, first - 1):last + 1], kind[max(0, first - 1):last + 1], laid[max(0, first - 1):last + 1]
    spent = np.cumsum(m[:, 6])
    spent -= spent[0]
    whole = float(spent[-1])
    length = sc.watchable(whole)
    clock = spent * length / whole
    low, high = m[laid, :2].min(0), m[laid, :2].max(0)
    origin = np.r_[(low + high) / 2, 0]
    spot = m[:, :3] - origin
    pick, t = sc.moments(clock, length)
    share = 110_000 / laid.sum()
    for f in np.unique(m[laid, 8].astype(int)):
        on = np.flatnonzero(laid & (m[:, 8] == f))
        begins = np.r_[True, np.diff(on) > 1]
        spots = np.sort(np.r_[on, on[begins] - 1])
        starts = np.zeros(len(spots), bool)
        starts[np.flatnonzero(begins) + np.arange(begins.sum())] = True
        middle = spot[spots].copy()
        size = m[spots, 3:5].copy()
        head = np.flatnonzero(starts)
        size[head] = size[head + 1]
        middle[:, 2] = np.where(starts, np.r_[spot[spots[1:], 2], 0], middle[:, 2]) - size[:, 1] / 2  # the nozzle runs along the top of a bead
        shape, owner = sc.beads(starts, middle, size, max(500, int(share * len(spots))))
        if len(shape[2]):
            film.part(features[f], shape, film.material(color(features[f]), 0.6), sc.growth(owner, clock[spots], t))
    outline = setup.bed(machine)[0]
    near = setup.crop(outline, low - 20, high + 20)
    setup.floor(film, near if len(near) > 2 else outline, origin[:2])
    head = film.node({"name": "Print head"})
    film.part("Nozzle", sc.lathe([(0, 0), (0.45, 0), (3.2, 3.6), (3.2, 5), (0, 5)]), film.material(rgb("#d6a24a"), 0.3, 0.2), parent=head)
    film.part("Heater block", sc.slab((-4, -3, 5), (4, 3, 10)), film.material(rgb("#aab2bd"), 0.4, 0.2), parent=head)
    film.move(head, t, spot[pick])
    times, told = sc.signals(clock, length, [("Machine time (min)", spent / 60), ("Layer", m[:, 9]), ("Speed (mm/s)", m[:, 5])])
    film.write(path, title, times, told, seconds=round(whole))


def laser(path, title, jobs, facts):
    """The sheet under the laser: the light runs along every line and leaves its cut."""
    film = sc.Scene()
    wide, deep = facts["sheet_mm"]
    thick = facts["thickness_mm"]
    rows = [np.asarray(r, float) for _, r in jobs]
    rows = [np.r_[[[0, 0, 0, 0, 0]] if k == 0 else rows[k - 1][-1:], r] for k, r in enumerate(rows)]
    spent = []
    for r in rows:
        way = np.linalg.norm(np.diff(r[:, :2], axis=0), axis=1)
        spent.append(np.r_[0, np.cumsum(way / np.where(r[1:, 3] > 0, r[1:, 3], 6000.0) * 60)])
    ends = np.cumsum([s[-1] for s in spent])
    whole = max(float(ends[-1]), 1e-3)
    length = sc.watchable(whole)
    clocks = [(s + end - s[-1]) * length / whole for s, end in zip(spent, ends)]
    sheet = {"plywood": "plywood", "wood": "wood", "mdf": "wood", "cardboard": "wood", "leather": "wood"}.get(facts["material"], "plastic")
    film.part("Sheet", sc.slab((0, 0, -thick), (wide, deep, 0)), film.material(rgb(STOCK[sheet][0]), 0.8))
    where, when = [], []
    for (name, _), r, clock in zip(jobs, rows, clocks):
        pick, t = sc.moments(clock, length)
        where.append(np.c_[r[pick, :2], np.zeros(len(pick))])
        when.append(t)
        on = np.flatnonzero((r[:, 3] > 0) & (np.arange(len(r)) > 0))  # the first row is where the head already was
        begins = np.r_[True, np.diff(on) > 1]
        spots = np.sort(np.r_[on, on[begins] - 1])
        starts = np.zeros(len(spots), bool)
        starts[np.flatnonzero(begins) + np.arange(begins.sum())] = True
        size = np.full((len(spots), 2), (max(facts["kerf_mm"], max(wide, deep) / 400), 0.12))
        shape, owner = sc.beads(starts, np.c_[r[spots, :2], np.full(len(spots), 0.03)], size, 80_000)
        film.part(name, shape, film.material(rgb("#2a1a10") if name == "Cut" else rgb("#7a4a22"), 0.9), sc.growth(owner, clock[spots], t))
    head = film.node({"name": "Laser head"})
    film.part("Light", sc.lathe([(0, -thick), (0.25, -thick), (0.6, 8)], 16), film.material(rgb("#ef4444"), 0.4), parent=head)
    film.part("Laser", sc.lathe([(0, 8), (3, 8), (7, 18), (7, 40), (0, 40)]), film.material(rgb("#3f4650"), 0.5, 0.2), parent=head)
    when, where = np.concatenate(when), np.concatenate(where)
    ok = np.r_[True, np.diff(when) > 0]
    film.move(head, when[ok], where[ok])
    clock, r = np.concatenate(clocks), np.concatenate(rows)
    times, told = sc.signals(clock, length, [("Machine time (min)", clock / length * whole / 60), ("Speed (mm/min)", np.where(r[:, 3] > 0, r[:, 3], 6000.0)), ("Light", r[:, 4])])
    film.write(path, title, times, told, seconds=round(whole))
