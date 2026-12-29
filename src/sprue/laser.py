"""Laser cutting: outlines from a flat part or a drawing, placed on a sheet, cut from the inside out."""
import math
import re
from pathlib import Path

import numpy as np
from raygeo.formats.dxf import reader
from raygeo.formats.svg import svg_string_to_geometries_by_color
from raygeo.formats.svg.color import ColorAttr
from raygeo.geo.algo.nest2d.placement import place_parts

from . import mesh, shapes as sh
from .mesh import Refused

# Starting values: speed in mm/min for each watt of light and mm of thickness, and the width of the cut in mm.
# Every laser and every sheet differs: a small test cut comes first.
MATERIALS = {"plywood": (90, 0.15), "wood": (90, 0.15), "mdf": (60, 0.18), "acrylic": (50, 0.12), "cardboard": (250, 0.2), "paper": (250, 0.1), "leather": (45, 0.15), "felt": (120, 0.2), "foam": (200, 0.2)}
NEVER = {"pvc": "it gives off chlorine, which harms you and the machine", "vinyl": "it is mostly PVC and gives off chlorine", "polycarbonate": "it burns and does not cut", "abs": "it melts and gives off cyanide",
         "aluminium": "a hobby laser does not cut metal", "steel": "a hobby laser does not cut metal"}
RAPID = 6000.0


def _svg(text):
    root = re.search(r"<svg\b[^>]*>", text)
    if not root:
        raise Refused("This is not an SVG drawing.")
    told = dict(re.findall(r'([\w:]+)\s*=\s*"([^"]*)"', root.group()))

    def length(name):
        found = re.fullmatch(r"\s*([\d.]+)\s*(mm|cm|in|pt|pc|px)?\s*", told.get(name, ""))
        return float(found[1]) * {"mm": 1, "cm": 10, "in": 25.4, "pt": 25.4 / 72, "pc": 25.4 / 6}.get(found[2], 25.4 / 96) if found else None
    box = [float(v) for v in re.split(r"[\s,]+", told.get("viewBox", "").strip()) if v]
    wide = length("width")
    k = wide / box[2] if wide and len(box) == 4 and box[2] else 25.4 / 96
    for name, shapes in svg_string_to_geometries_by_color(text, 1, 1, ColorAttr.STROKE):
        for shape in shapes:
            yield ("engrave" if name == "#0000ff" else "cut"), shape, k, -k


def _dxf(text):
    told = reader.read(text)
    if told.issues:
        raise Refused(f"This drawing has things in it that cannot be cut: {'; '.join(str(i) for i in told.issues[:3])}")
    k = told.units_to_mm or 1.0
    for name, shape in told.layers:
        yield ("engrave" if re.search("engrav|etch|mark|score|text", name, re.I) else "cut"), shape, k, k


def _join(lines, near=0.02):
    """Pieces that meet end to end as one line: many drawings hold every edge of an outline by itself."""
    if not lines:
        return []
    ends = np.array([p for line in lines for p in (line[0], line[-1])])
    if len(ends) > 8000:
        raise Refused(f"This drawing has {len(lines)} loose lines. Join them into outlines first.")
    spot = (np.linalg.norm(ends[:, None] - ends[None], axis=2) < near).argmax(1)  # the first end at the same place
    at = {}
    for k, s in enumerate(spot):
        at.setdefault(int(s), []).append(k)
    left, out = set(range(len(lines))), []

    def walk(end):  # from this end of its line as far as exactly two lines meet
        way = []
        while end is not None and end // 2 in left:
            left.remove(end // 2)
            line = lines[end // 2]
            way.append(line if end % 2 == 0 else line[::-1])
            here = at[int(spot[end ^ 1])]
            end = next((k for k in here if k != end ^ 1), None) if len(here) == 2 else None
        out.append(np.concatenate([way[0], *(w[1:] for w in way[1:])]))
    for loose in (True, False):
        for k in range(len(ends)):
            if k // 2 in left and (not loose or len(at[int(spot[k])]) != 2):
                walk(k)
    return out


def outlines(path):
    """(closed loops to cut, open lines to cut, lines to engrave) in mm, and the thickness when the file knows it."""
    path = Path(path)
    kind = path.suffix.lower()
    if kind == ".stl":
        tris = mesh.read(path)
        low, high = tris[..., 2].min(), tris[..., 2].max()
        cuts = [mesh.section(tris, low + (high - low) * k + 1e-5) for k in (0.02, 0.35, 0.65, 0.98)]
        areas = [sum(map(mesh.area, loops)) for loops in cuts]
        if min(areas) <= 0 or max(areas) - min(areas) > 0.005 * max(areas):
            raise Refused("This part is not the same all the way through, and a laser cuts straight through a flat sheet. Lay the part flat, or mill or print it.")
        return [np.asarray(loop) for loop in cuts[1]], [], [], float(high - low)
    if kind not in (".svg", ".dxf"):
        raise Refused(f"A laser job starts from an STL, SVG or DXF file, not {path.name}.")
    text = path.read_text("utf-8", errors="replace")
    closed, lines, marks = [], [], []
    for use, shape, kx, ky in _svg(text) if kind == ".svg" else _dxf(text):
        for one in shape.split_into_contours():
            pieces = one.linearize(0.01).segments()
            if not pieces or len(pieces[0]) < 2:
                continue
            p = np.array([q[:2] for q in pieces[0]], float) * (kx, ky)
            round_ = np.hypot(*(p[0] - p[-1])) < 0.01 or one.is_closed()
            if round_ and np.hypot(*(p[0] - p[-1])) >= 1e-9:
                p = np.r_[p, p[:1]]
            if use == "engrave":
                marks.append(p)
            elif round_ and len(p) > 3:
                closed.append(p[:-1])
            else:
                lines.append(p)
    joined, lines = _join(lines), []
    for p in joined:
        if len(p) > 3 and np.hypot(*(p[0] - p[-1])) < 0.02:
            closed.append(p[:-1])
        else:
            lines.append(p)
    if not closed and not lines and not marks:
        raise Refused(f"There are no lines to cut in {path.name}.")
    # Which loop is a hole follows from what it lies in, not from the way it was drawn.
    out = []
    for i, loop in enumerate(closed):
        depth = sum(sh.inside(loop[0], [other]) for j, other in enumerate(closed) if j != i)
        out.append(loop if (mesh.area(loop) > 0) == (depth % 2 == 0) else loop[::-1])
    return out, lines, marks, None


def _nest(loops, extra, copies, sheet, gap, edge):
    """Where every copy goes: [offset]."""
    low, high = np.concatenate(loops + extra).min(0), np.concatenate(loops + extra).max(0)
    room = np.asarray(sheet, float) - 2 * edge
    if (high - low > room + 1e-6).any():
        raise Refused(f"The part is {high[0] - low[0]:.0f} x {high[1] - low[1]:.0f} mm and the sheet has room for {room[0]:.0f} x {room[1]:.0f} mm.")
    if copies == 1:
        return [edge - low]
    outer = [loop for loop in loops if mesh.area(loop) > 0] or [np.array(sh.box(low, high))]
    around = [[tuple(p) for p in np.asarray(loop) - low + gap / 2] for loop in sh.grow(sh.union(outer), gap / 2) if mesh.area(loop) > 0]
    field = [(0, 0), (room[0] + gap, 0), tuple(room + gap), (0, room[1] + gap)]
    told = place_parts([around] * copies, [[]] * copies, [field], [(0, 0)], [0] * copies, [False] * copies, [False] * copies)[0]
    if len(told["placements"]) < copies:
        raise Refused(f"Only {len(told['placements'])} of {copies} fit on this sheet.")
    spots = [np.array(p["position"], float) for p in told["placements"]]
    placed = [[np.asarray(loop) + s for loop in around] for s in spots]
    for i, a in enumerate(placed):
        if any(sum(map(mesh.area, sh.both(a, b))) > 0.5 for b in placed[:i]):
            raise Refused("The parts could not be placed without touching. Cut fewer at once.")
    return [s + edge - low for s in spots]


def plan(path, material, thickness=None, *, watts=10.0, sheet=(300, 200), copies=1, kerf=None, feed=None, power=100.0, passes=1, engrave_feed=3000.0, engrave_power=25.0, gap=2.0, edge=3.0, scale=1000):
    """The job as (rows by operation, design, facts). A row is x, y, 0, feed, power; feed 0 moves with the light off."""
    material = material.lower()
    if material in NEVER:
        raise Refused(f"Do not cut {material} with a laser: {NEVER[material]}.")
    if material not in MATERIALS:
        raise Refused(f"No cutting values for {material}. Known: {', '.join(MATERIALS)}.")
    loops, lines, marks, thick = outlines(path)
    thickness = thickness or thick
    if not thickness:
        raise Refused("How thick is the sheet? Give it in mm.")
    speed, wide = MATERIALS[material]
    kerf = wide if kerf is None else kerf
    feed = feed or round(min(RAPID, speed * watts / thickness))
    spots = _nest(loops, lines + marks, copies, sheet, gap + kerf, edge)
    design = [np.asarray(loop) + s for s in spots for loop in loops]
    cut = [np.asarray(loop) for s in spots for loop in sh.grow([np.asarray(loop) + s for loop in loops], kerf / 2)]
    if len(cut) < len(design):
        raise Refused(f"A hole is smaller than the laser's cut of {kerf} mm.")
    jobs = []
    if marks:
        jobs.append(("Engrave", _rows(_near([p + s for s in spots for p in marks]), engrave_feed, engrave_power / 100 * scale, 1)))
    if cut or lines:
        # What lies inside goes first: once the outside is cut, the part can move.
        inner = [np.r_[c, c[:1]] for c in cut if mesh.area(c) < 0] + [p + s for s in spots for p in lines]
        outer = [np.r_[c, c[:1]] for c in cut if mesh.area(c) > 0]
        jobs.append(("Cut", _rows(_near(inner) + _near(outer), feed, power / 100 * scale, passes)))
    return jobs, design, {"material": material, "thickness_mm": round(thickness, 2), "kerf_mm": kerf, "feed_mm_min": feed, "power_percent": power, "passes": passes, "watts": watts, "copies": copies, "sheet_mm": list(sheet)}


def _near(paths):
    """The paths in an order with short ways between them."""
    left, at, out = list(paths), np.zeros(2), []
    while left:
        k = min(range(len(left)), key=lambda i: min(math.dist(at, left[i][0]), math.dist(at, left[i][-1])))
        path = left.pop(k)
        if math.dist(at, path[-1]) < math.dist(at, path[0]):
            path = path[::-1]
        out.append(path)
        at = path[-1]
    return out


def _rows(paths, feed, power, passes):
    rows = []
    for path in paths:
        closed = np.hypot(*(path[0] - path[-1])) < 1e-6
        path = sh.thin(path, 0.004) if len(path) > 3 else path
        for k in range(passes):
            way = path if closed or k % 2 == 0 else path[::-1]
            if k == 0 or closed:
                rows.append((*way[0], 0.0, 0.0, 0.0))
            rows += [(*p, 0.0, feed, power) for p in way[1:]]
    return rows


def check(rows, design, facts):
    """Follows the finished file and compares what falls out of the sheet with the design."""
    rows = np.asarray(rows, float)
    lit = (rows[:, 3] > 0) & (rows[:, 4] > 0)
    way = np.linalg.norm(np.diff(rows[:, :2], axis=0, prepend=rows[:1, :2]), axis=1)
    outside = (rows[lit, :2] < -1e-3) | (rows[lit, :2] > np.asarray(facts["sheet_mm"]) + 1e-3)
    begins = np.flatnonzero(lit & ~np.r_[False, lit[:-1]])
    loops, seen = [], set()
    for b in begins:
        end = b + int(np.argmin(np.r_[lit[b:], False]))
        path = rows[b - 1:end, :2]
        if len(path) > 3 and np.hypot(*(path[0] - path[-1])) < 2e-3:
            key = tuple(np.round(path[:2].ravel(), 3))
            if key not in seen:
                seen.add(key)
                loops.append(path[:-1])
    part = sh.grow(loops, -facts["kerf_mm"] / 2) if loops and design else []
    off = sum(map(mesh.area, sh.minus(part, design))) + sum(map(mesh.area, sh.minus(design, part))) if part else 0.0
    around = sum(float(np.hypot(*(np.asarray(p) - np.roll(p, 1, 0)).T).sum()) for p in design) or 1.0
    return {"outside_sheet": int(outside.any(1).sum()), "shape_error_mm": round(off / around, 4), "cut_length_mm": round(float(way[lit].sum()), 1),
            "seconds": round(float((way / np.where(lit, np.maximum(rows[:, 3], 1), RAPID)).sum() * 60)), "loops": len(loops)}
