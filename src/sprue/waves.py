"""Prints level overhangs in the air: every line hangs on the side of the line before it, like a wave that leaves the shore.

Method: J. C. Andersons, I. Sanchez and T. Vaneker, "Wave-inspired path-planning strategy for support-free horizontal overhangs in
FDM", Additive Manufacturing Letters 18 (2026) 100392, doi 10.1016/j.addlet.2026.100392. The settings below are theirs.

The engine slices the part as usual. Here its lines over open air are cut out of the finished G-code and the waves take their place.
"""
import math
import re

import numpy as np

from . import shapes as sh
from .mesh import Refused, area

STEP = 0.875  # from line to line, as a share of the nozzle: 0.35 mm with 0.4 mm
BEAD = 0.35 * 0.4 * 1.05 / 0.4 ** 2  # cross-section, as a share of the nozzle squared
SPEED, TRAVEL, PULL = 2.0, 40.0, 25.0  # mm/s: laying, moving, pulling the filament back
ENGINE = {"enable_arc_fitting": 0, "detect_overhang_wall": 0, "use_relative_e_distances": 1}  # what the engine has to do for this
HOT = {"PLA": 200}  # nozzle temperature
NAME = "Wave overhang"
WIDE = 1.2  # an overhang narrower than this hangs on the walls: the engine's own slow lines do it, mm

_WORD = re.compile(r"([XYZEF])(-?\d*\.?\d+)")
_NOTE = re.compile(r"; ?(CHANGE_LAYER|LAYER_CHANGE|FEATURE|TYPE|LINE_WIDTH|WIDTH|Z_HEIGHT|Z)(?:: ?(.*))?$")
_END = re.compile(r"; ?(filament end gcode|EXECUTABLE_BLOCK_END)")


class Layer:
    def __init__(self, at):
        self.at, self.z, self.tracks = at, 0.0, []  # tracks: [(feature, width, [points])]


def _read(lines):
    """The layers of a G-code file, with every line that is laid in them."""
    layers, name, width, x, y, last = [], "", 0.4, 0.0, 0.0, len(lines)
    for i, line in enumerate(lines):
        if line[:1] == ";":
            if _END.match(line) and layers:
                last = i
                break
            note = _NOTE.match(line)
            if not note:
                continue
            key, value = note.groups()
            if key in ("CHANGE_LAYER", "LAYER_CHANGE"):
                layers.append(Layer(i))
            elif key in ("FEATURE", "TYPE"):
                name = value
            elif key in ("LINE_WIDTH", "WIDTH"):
                width = float(value)
            elif layers:
                layers[-1].z = float(value)
        elif line[:3] in ("G1 ", "G0 "):
            word = dict(_WORD.findall(line.split(";")[0]))
            a = (x, y)
            x, y = float(word.get("X", x)), float(word.get("Y", y))
            if layers and (x, y) != a and float(word.get("E", 0)) > 0:
                tracks = layers[-1].tracks
                if tracks and tracks[-1][0] == name and tracks[-1][2][-1] == a:
                    tracks[-1][2].append((x, y))
                else:
                    tracks.append((name, width, [a, (x, y)]))
    return layers, last


def footprint(layer):
    """What a layer covers, inside its outer walls."""
    out, thin = [], []
    loops = []
    for name, width, path in layer.tracks:
        if name != "Outer wall":
            continue
        if len(path) > 3 and math.dist(path[0], path[-1]) < 1.5 * width:  # closed, but for the seam
            loops.append((path, width))
        else:
            thin += sh.track(path, width)
    for path, width in sorted(loops, key=lambda one: -abs(area(np.asarray(one[0])))):
        path = path if area(np.asarray(path)) > 0 else path[::-1]
        hole = bool(out) and sh.inside(path[0], out)
        # The wall itself is material on both sides of its middle line.
        out = sh.minus(out, sh.grow([path], -width / 2)) if hole else sh.union([*out, *sh.grow([path], width / 2)])
    return sh.union([*out, *thin]) if thin else out


def _held(piece, layer):
    """The share of the engine's bridge over a piece that rests at both ends."""
    good = whole = 0.0
    for name, _, path in layer.tracks:
        if name != "Bridge":
            continue
        for a, b in zip(path, path[1:]):
            for s, t, over in split(a, b, piece):
                if over:
                    size = (t - s) * math.dist(a, b)
                    whole += size
                    good += size * (s > 1e-6 and t < 1 - 1e-6)
    return good / whole if whole else 0.0


def split(a, b, loops):
    """The line from a to b in parts: [(from, to, inside the loops or not)], from 0 to 1."""
    a, d = np.asarray(a, float), np.asarray(b, float) - a
    cuts = [0.0, 1.0]
    for loop in loops:
        p = np.asarray(loop, float)
        q = np.roll(p, -1, axis=0) - p
        cross = d[0] * q[:, 1] - d[1] * q[:, 0]
        with np.errstate(divide="ignore", invalid="ignore"):
            t = ((p[:, 0] - a[0]) * q[:, 1] - (p[:, 1] - a[1]) * q[:, 0]) / cross
            u = ((p[:, 0] - a[0]) * d[1] - (p[:, 1] - a[1]) * d[0]) / cross
        cuts += t[(abs(cross) > 1e-12) & (t > 0) & (t < 1) & (u >= 0) & (u <= 1)].tolist()
    cuts = np.unique(np.round(cuts, 9))
    over = sh.within(a + d * ((cuts[1:] + cuts[:-1]) / 2)[:, None], loops)
    out = []
    for s, t, o in zip(cuts, cuts[1:], over):
        if out and out[-1][2] == o:
            out[-1] = (out[-1][0], t, o)
        else:
            out.append((float(s), float(t), bool(o)))
    return out


def fronts(piece, solid, whole, step, edge, first=0.5):
    """The waves that fill a piece from the solid beside it: ([(path, flow)] in order, the share of the piece they cover).

    The first line lies `first` steps from the solid, so that it touches it like every later line touches the one before.
    The last one runs along the free edge."""
    room = sh.grow(whole, -2.2 * edge)
    done = sh.both(sh.grow(piece, 3 * step), solid)
    out = []
    for k in range(4000):
        before, done = done, sh.both(sh.grow(done, step * (1 if k else first)), room)
        new = [p for p in sh.front(done, before, room, step / 4) if _long(p) > step and sh.within(p[len(p) // 2][None], piece)[0]]
        if not new:
            break
        out += new
    if not out:
        return [], 0.0
    rim = sh.front(sh.grow(whole, -edge), solid, whole, step / 4)
    # Where the waves run along the edge the last of them may lie too far from it: a thin line goes between.
    near = sh.union([p for path in out for p in sh.track(path, 3.5 * edge)] + sh.grow(solid, edge))
    alone = [p for path in rim for p in _runs(path, ~sh.within(path, near)) if _long(p) > 3 * step]
    thin = []
    if alone:
        spot = sh.union([p for path in alone for p in sh.track(path, 3 * edge)])
        thin = [p for path in sh.front(sh.grow(whole, -2.25 * edge), solid, whole, step / 4) for p in _runs(path, sh.within(path, spot)) if _long(p) > step]
    out = [(sh.thin(p, 0.005), flow) for paths, flow in ((out, 1.0), (thin, 0.5), (rim, 1.0)) for p in paths]
    laid = sh.union([p for path, _ in out for p in sh.track(path, 2 * edge)])
    return out, 1 - sum(map(area, sh.minus(piece, laid))) / sum(map(area, piece))


def _runs(path, mask):
    """The stretches of an open path where the mask is true."""
    ends = np.flatnonzero(np.diff(np.r_[False, mask, False].astype(int)))
    return [path[a:b] for a, b in zip(ends[::2], ends[1::2]) if b - a > 1]


def _long(path):
    return float(np.linalg.norm(np.diff(path, axis=0), axis=1).sum())


def plan(text, nozzle):
    """[(layer, piece, waves, share covered)] for every overhang that nothing else holds, and what was left to the engine."""
    lines = text.splitlines()
    layers, last = _read(lines)
    jobs, left, below, height = [], [], None, None
    for k, layer in enumerate(layers):
        here = footprint(layer)
        if below is not None and layer.z > height:
            air = sh.minus(here, below)
            # Without its narrow parts, but right into its corners: what is left of them would look like something to hold on to.
            air = sh.both(sh.grow(sh.grow(air, -WIDE / 2), 0.75 * WIDE), air) if air else []
            for outer, holes in sh.pieces(air):
                piece = [outer, *holes]
                if sum(map(area, piece)) < WIDE ** 2 or _held(piece, layer) > 0.8:
                    continue
                waves, share = fronts(piece, sh.minus(here, piece), here, STEP * nozzle, nozzle / 2)
                if share < 0.9:
                    left.append((layer.z, sum(map(area, piece))))
                else:
                    jobs.append((k, piece, waves, share))
        below, height = here, layer.z
    return lines, layers, last, jobs, left


def _n(v):
    return f"{v:.5f}".rstrip("0").rstrip(".") or "0"


class _Head:
    """Where the head is and what was last said to the printer."""

    def __init__(self):
        self.x = self.y = self.z = 0.0
        self.feed, self.pulled, self.fan, self.heat, self.marks = 0.0, 0.0, "M106 S0", None, {}

    def follow(self, line):
        if line[:3] in ("G1 ", "G0 ", "G2 ", "G3 "):
            word = {k: float(v) for k, v in _WORD.findall(line.split(";")[0])}
            self.x, self.y, self.z, self.feed = (word.get(k, v) for k, v in zip("XYZF", (self.x, self.y, self.z, self.feed)))
            if "E" in word:
                self.pulled = 0.0 if word["E"] > 0 and ("X" in word or "Y" in word) else min(0.0, self.pulled + word["E"])
        elif re.match(r"M106 S|M107", line):
            self.fan = line
        elif found := re.match(r"M10[49] S(\d+)", line):
            self.heat = int(found[1])
        elif line[:1] == ";" and (note := _NOTE.match(line)):
            self.marks[note[1]] = line


def write(text, nozzle, filament, machine, material):
    """The G-code with waves: (text, facts, [(height, area) of what they cannot hold], [numbers of the layers that changed]).

    filament: mm3 of plastic for 1 mm of filament; machine: how far the printer pulls it back, mm."""
    lines, layers, last, jobs, left = plan(text, nozzle)
    facts = {"overhangs": len(jobs), "area_mm2": 0.0, "length_mm": 0.0, "plastic_mm3": 0.0, "covered": 1.0, "minutes": 0.0}
    if not jobs:
        return text, facts, left, []
    if not any(line[:3] == "M83" for line in lines[:layers[0].at]):
        raise Refused("This printer counts its filament from the start of the job. Wave overhangs need a printer that counts every line on its own (M83).")
    thread = filament
    pull = max(1.0, machine)
    work = {}
    for k, piece, waves, share in jobs:
        work.setdefault(k, []).append((piece, waves))
        facts["area_mm2"] += sum(map(area, piece))
        facts["length_mm"] += sum(_long(w) for w, _ in waves)
        facts["plastic_mm3"] += sum(_long(w) * flow for w, flow in waves) * BEAD * nozzle ** 2
        facts["covered"] = min(facts["covered"], share)
    head, out = _Head(), []
    ends = [layer.at for layer in layers[1:]] + [last]
    for line in lines[:layers[0].at]:
        head.follow(line)
    out += lines[:layers[0].at]
    for k, (layer, end) in enumerate(zip(layers, ends)):
        body = lines[layer.at:end]
        if k not in work:
            for line in body:
                head.follow(line)
            out += body
            continue
        out += _open(body, head, [loop for piece, _ in work[k] for loop in piece], pull)
        out += _lay([w for _, waves in work[k] for w in waves], layer.z, head, nozzle, thread, pull, HOT.get(material.upper()))
    facts["minutes"] = facts["length_mm"] / SPEED / 60
    return "\n".join([*out, *lines[last:], ""]), {k: round(v, 3) for k, v in facts.items()}, left, sorted(work)


def _open(body, head, holes, pull):
    """A layer without its lines over the holes."""
    out, away = [], False  # away: the head is not where the next line of the engine expects it
    edge = np.concatenate([np.asarray(h) for h in holes])
    low, high = edge.min(0), edge.max(0)

    def go(p):
        far = math.dist((head.x, head.y), p) > 2
        out.extend([f"G1 E-{_n(pull)} F{PULL * 60:g}"] * far + [f"G1 X{p[0]:.3f} Y{p[1]:.3f} F{4 * TRAVEL * 60:g}"] + [f"G1 E{_n(pull)} F{PULL * 60:g}"] * far + [f"G1 F{_n(head.feed)}"])
        head.x, head.y = p

    for line in body:
        word = {k: float(v) for k, v in _WORD.findall(line.split(";")[0])} if line[:3] in ("G1 ", "G0 ") else {}
        if not ("X" in word or "Y" in word):
            out.append(line)
            head.follow(line)
            continue
        if word.get("E", 0) <= 0:  # a way without a line: it ends where it says
            out.append(line)
            head.follow(line)
            start, away = (head.x, head.y), False
            continue
        if not away:
            start = (head.x, head.y)
        a, b = start, (word.get("X", start[0]), word.get("Y", start[1]))
        head.feed = word.get("F", head.feed)
        near = max(a[0], b[0]) > low[0] and max(a[1], b[1]) > low[1] and min(a[0], b[0]) < high[0] and min(a[1], b[1]) < high[1]
        parts = split(a, b, holes) if near else [(0.0, 1.0, False)]
        for s, t, over in parts:
            if over:
                away = True
                continue
            p, q = (tuple(np.round(np.add(a, np.multiply(np.subtract(b, a), u)), 3).tolist()) for u in (s, t))
            if (t - s) * math.dist(a, b) < 0.05 and len(parts) > 1:
                away = True
                continue
            if away:
                go(p)
            if len(parts) == 1:
                out.append(line)
            else:
                out.append(f"G1 X{q[0]:.3f} Y{q[1]:.3f} E{_n(word['E'] * (t - s))} F{_n(head.feed)}")
            head.x, head.y, head.pulled, away = *q, 0.0, False
        start = b
    return out


def _lay(waves, z, head, nozzle, thread, pull, heat):
    """The waves at the end of a layer; the head is then where and how it was before."""
    back, marks = (head.x, head.y, head.z), head.marks
    sign = "; " if "CHANGE_LAYER" in marks else ";"
    kind, wide = ("FEATURE", "LINE_WIDTH") if sign == "; " else ("TYPE", "WIDTH")
    feed = lambda v: f"F{v * 60:g}"
    here = (head.x, head.y)
    out = [f"{sign}{kind}:{sign[1:]}{NAME}", f"{sign}{wide}:{sign[1:]}{STEP * nozzle:g}", "M106 S255"]
    cooler = heat and head.heat and head.heat > heat
    if cooler:
        out.append(f"M104 S{heat}")
    up = head.pulled < 0
    if not up:
        out.append(f"G1 E-{_n(pull)} {feed(PULL)}")
    out.append(f"G1 Z{_n(max(z, head.z) + 0.4)} {feed(TRAVEL / 4)}")
    high = True
    for wave, flow in waves:
        if math.dist(here, wave[-1]) < math.dist(here, wave[0]):  # there and back again
            wave = wave[::-1]
        if high or math.dist(here, wave[0]) > 2 * STEP * nozzle:
            if not high:
                out += [f"G1 E-{_n(pull)} {feed(PULL)}", f"G1 Z{_n(z + 0.4)} {feed(TRAVEL / 4)}"]
            out += [f"G1 X{wave[0][0]:.3f} Y{wave[0][1]:.3f} {feed(TRAVEL)}", f"G1 Z{_n(z)} {feed(TRAVEL / 4)}", f"G1 E{_n(pull if not up else -head.pulled)} {feed(PULL)}"]
            up, high = False, False
        else:
            out.append(f"G1 X{wave[0][0]:.3f} Y{wave[0][1]:.3f} {feed(TRAVEL)}")
        out.append(f"G1 {feed(SPEED)}")
        for a, b in zip(wave, wave[1:]):
            out.append(f"G1 X{b[0]:.3f} Y{b[1]:.3f} E{_n(math.dist(a, b) * flow * BEAD * nozzle ** 2 / thread)}")
        here = tuple(wave[-1])
    # Straight up: a wipe would pull the soft line down.
    out += [f"G1 E-{_n(pull)} {feed(PULL)}", f"G1 Z{_n(max(z, back[2]) + 0.4)} {feed(TRAVEL / 4)}", f"G1 X{back[0]:.3f} Y{back[1]:.3f} {feed(TRAVEL)}"]
    if cooler:
        out.append(f"M109 S{head.heat}")
    out += [f"G1 Z{_n(back[2])} {feed(TRAVEL / 4)}", f"G1 E{_n(pull + head.pulled)} {feed(PULL)}" if pull + head.pulled else "", head.fan, f"G1 F{_n(head.feed)}"]
    out += [marks[k] for k in (kind, wide) if k in marks]
    return [line for line in out if line]


def moves(text, rows, features, changed, thread):
    """The engine's list of moves (see `printer.slice`) after the layers `changed` were written anew, and the names of the features."""
    lines, features = text.splitlines(), [*features, NAME]
    layers, last = _read(lines)
    ends = [layer.at for layer in layers[1:]] + [last]
    head, new, at = _Head(), {}, 0
    for k in changed:
        for line in lines[at:layers[k].at]:
            head.follow(line)
        at, own = layers[k].at, []
        # Some printers carry the nozzle off centre: the engine's list says where the plastic lands, the file where the head is.
        aside = np.round(rows[np.searchsorted(rows[:, 9], k) - 1, :2] - (head.x, head.y), 2)
        name, wide = _said(head.marks, "FEATURE", "TYPE"), _said(head.marks, "LINE_WIDTH", "WIDTH")
        tall = layers[k].z - layers[k - 1].z
        for line in lines[at:ends[k]]:
            was = (head.x, head.y, head.z)
            head.follow(line)
            name, wide = _said(head.marks, "FEATURE", "TYPE") or name, _said(head.marks, "LINE_WIDTH", "WIDTH") or wide
            word = dict(_WORD.findall(line.split(";")[0])) if line[:3] in ("G1 ", "G0 ") else {}
            far, pushed = math.dist(was, (head.x, head.y, head.z)), float(word.get("E", 0))
            if far or pushed:
                made = pushed > 0 and far > 0
                high = pushed * thread / far / float(wide) if made and name == NAME else tall
                own.append((head.x + aside[0], head.y + aside[1], head.z, float(wide) if made else 0.05, high if made else 0.05, head.feed / 60, (far or abs(pushed)) / (head.feed / 60),
                            10 if made else 9 if far and pushed else 8 if far else 1 if pushed < 0 else 2, features.index(name) if name in features else 0, k))
        new[k], at = np.array(own, rows.dtype), ends[k]
    parts, at = [], 0
    for k in changed:
        a, b = np.searchsorted(rows[:, 9], (k, k + 1))
        parts += [rows[at:a], new[k]]
        at = b
    return np.concatenate([*parts, rows[at:]]), features


def _said(marks, *names):
    return next((_NOTE.match(marks[n])[2] for n in names if n in marks), None)


def prove(text, nozzle):
    """Reads the finished file again: how much of the waves touches what was printed before it. Raises Refused when a line would hang free."""
    layers, _ = _read(text.splitlines())
    good = whole = 0
    for below, layer in zip(layers, layers[1:]):
        waves = [path for name, _, path in layer.tracks if name == NAME]
        if not waves:
            continue
        near = sh.grow(footprint(below), nozzle / 2)  # a line whose middle is in here touches something
        for path in waves:
            points = np.concatenate([np.linspace(a, b, max(2, int(math.dist(a, b) / 0.2)))[1:] for a, b in zip(path, path[1:])])
            good += int(sh.within(points, near).sum())
            whole += len(points)
            near = sh.union([*near, *sh.track(path, 2 * nozzle)])
    share = good / whole if whole else 1.0
    if share < 0.98:
        raise Refused(f"{100 - 100 * share:.0f} % of the wave lines would touch nothing. Use --supports on.")
    return round(share, 4)
