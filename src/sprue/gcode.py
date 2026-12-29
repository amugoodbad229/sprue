"""Writes G-code for mills and lasers, and reads it back."""
import math
import re

import numpy as np

from .mesh import Refused

FLAVOURS = ("grbl", "iso")  # iso: LinuxCNC, Mach3/4, Fanuc and most others with a tool table


def _n(v):
    text = f"{v:.3f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def _plain(text):
    """Text that is safe inside a comment on every controller."""
    return re.sub(r"[^A-Za-z0-9 .,+/-]", "", text)[:60]


def _moves(rows):
    """Lines for rows of x, y, z, feed and maybe power, saying only what changes."""
    out, now = [], [None] * 6
    for row in rows:
        feed = row[3]
        words = [w for w, k in (("G0" if feed == 0 else "G1", 0),) if now[0] != w]
        here = [_n(v) for v in row[:3]]
        moved = [f"{axis}{v}" for axis, v, was in zip("XYZ", here, now[1:4]) if v != was]
        if len(row) > 4:  # a laser has no height, and its light is off on the way
            moved = [m for m in moved if m[0] != "Z"]
        if len(row) > 4 and (moved or not out) and now[5] != (power := _n(row[4] if feed else 0)):
            moved.append(f"S{power}")
            now[5] = power
        if not moved:
            continue
        if feed and now[4] != (f := _n(feed)):
            moved.append(f"F{f}")
            now[4] = f
        now[0], now[1:4] = "G0" if feed == 0 else "G1", here
        out.append(" ".join(words + moved))
    return out


def mill(jobs, flavour, name):
    """Files for the operations: {file name: text}. GRBL knows no tool change, so there every tool gets a file of its own."""
    if flavour not in FLAVOURS:
        raise Refused(f"Unknown kind of controller: {flavour}. Known: {', '.join(FLAVOURS)}.")
    tools = []  # [(tool, [job])] in order; a tool that comes back later is changed again
    for job in jobs:
        if tools and tools[-1][0]["name"] == job.tool["name"]:
            tools[-1][1].append(job)
        else:
            tools.append((job.tool, [job]))
    head = ["G21 G90 G17", "G94"]
    files, whole = {}, [f"({_plain(name)})", *head, "G54", "G40 G49 G80"]
    for i, (tool, own) in enumerate(tools, 1):
        body = [f"({tool['name']}, {tool['rpm']} rpm)"]
        if flavour == "iso":
            body += ["M5", f"T{i} M6", f"G43 H{i}", f"S{tool['rpm']} M3", "G4 P3"]
        else:
            body = [f"({_plain(name)})", *head, *body, f"S{tool['rpm']} M3", "G4 P3"]
        for k, job in enumerate(own):
            rows = job.rows
            # Straight up first, wherever the machine stands.
            body += [f"({_plain(job.title)})", *([f"G0 Z{_n(rows[0][2])}"] if k == 0 else []), *_moves(rows)]
        if flavour == "iso":
            whole += body
        else:
            files[f"{name}_{i}_{re.sub('[^a-z0-9.]+', '_', tool['name'].lower())}.nc"] = "\n".join([*body, "M5", "M30", ""])
    return files or {f"{name}.nc": "\n".join([*whole, "M5", "G49", "M30", ""])}


def laser(jobs, name):
    """One file for a GRBL laser. M4 follows the speed with the light and goes dark when the head stands still."""
    body = [f"({_plain(name)})", "G21 G90 G17", "G94", "G54", "M4 S0"]
    for title, rows in jobs:
        body += [f"({_plain(title)})", *_moves(rows)]
    return "\n".join([*body, "M5 S0", "G0 X0 Y0", "M30", ""])


def read(text, step=0.02):
    """[(tool number, [rows of x, y, z, feed, power])] of a G-code file; a feed of 0 is a rapid move.

    Arcs become straight pieces no more than `step` away from the true curve. Raises Refused for what it does not know,
    because a move it skipped would be missing from every check.
    """
    out, rows, tool = [], [], 0
    at, feed, power, on, mode, unit, absolute, centre_absolute, plane = [0.0, 0.0, 0.0], 0.0, 0.0, False, 0, 1.0, True, False, 17
    cycle = {}
    ignored = {4, 17, 40, 43, 49, 53, 54, 55, 56, 57, 58, 59, 61, 64, 80, 94, 98, 99}
    for number, line in enumerate(text.splitlines(), 1):
        line = re.sub(r"\([^)]*\)|;.*|%", "", line).upper().replace(" ", "")
        if not line or line[0] in "$O":
            continue
        words = [(w, float(v)) for w, v in re.findall(r"([A-Z])([-+]?\d*\.?\d+)", line)]
        if "".join(re.findall(r"[A-Z][-+]?(?:\d+\.?\d*|\.\d+)", line)) != line:
            raise Refused(f"Line {number} is not plain G-code: {line[:40]}")
        words = [(w, float(v)) for w, v in re.findall(r"([A-Z])([-+]?(?:\d+\.?\d*|\.\d+))", line)]
        value = {w: v for w, v in words if w not in "GM"}
        still = False
        for w, v in words:
            if w == "M":
                if v in (3, 4):
                    on = True
                elif v in (5, 2, 30):
                    on = False
                elif v == 6 and rows:
                    out.append((tool, rows))
                    rows = []
                elif v not in (0, 1, 6, 7, 8, 9, 48, 49):
                    raise Refused(f"Line {number}: M{v:g} is not known here.")
            elif w == "G":
                if v in (0, 1, 2, 3, 81, 83):
                    mode, cycle = int(v), {} if v < 80 else cycle
                elif v in (20, 21):
                    unit = 25.4 if v == 20 else 1.0
                elif v in (90, 91):
                    absolute = v == 90
                elif v in (90.1, 91.1):
                    centre_absolute = v == 90.1
                elif v in (28, 30, 92) or v in (18, 19):
                    raise Refused(f"Line {number}: G{v:g} is not known here.")
                elif v not in ignored:
                    raise Refused(f"Line {number}: G{v:g} is not known here.")
                if v == 4:
                    still = True
                if v == 80:
                    mode, cycle = 0, {}
        if "F" in value:
            feed = value["F"] * unit
        if "S" in value:
            power = value["S"]
        if "T" in value:
            tool = int(value["T"])
        if still or not any(a in value for a in "XYZ") and not (mode in (2, 3) and ("I" in value or "J" in value)):
            continue
        goal = [(value[a] * unit + (0 if absolute else here)) if a in value else here for a, here in zip("XYZ", at)]
        speed = 0.0 if mode == 0 else feed
        if mode and not feed:
            raise Refused(f"Line {number}: a cutting move without a feed.")
        load = power if on else 0.0
        if not rows:
            rows.append((*at, 0.0, 0.0))
        if mode in (0, 1):
            rows.append((*goal, speed, load))
        elif mode in (2, 3):
            for p in _arc(at, goal, value, unit, mode == 2, centre_absolute, step, number):
                rows.append((*p, speed, load))
        else:  # a drilling cycle
            cycle |= {k: value[k] * unit for k in "ZRQ" if k in value}
            back, end, bite = cycle.get("R", at[2]), cycle.get("Z", at[2]), cycle.get("Q", 0)
            x, y = goal[:2]
            rows += [(x, y, max(at[2], back), 0.0, load), (x, y, back, 0.0, load)]
            here = back
            while here > end + 1e-9:
                here = max(end, here - bite) if mode == 83 and bite > 0 else end
                rows += [(x, y, here, feed, load), (x, y, back, 0.0, load)]
            goal = [x, y, back]
        at = goal
    if rows:
        out.append((tool, rows))
    return out


def _arc(a, b, value, unit, clockwise, centre_absolute, step, number):
    if "R" in value:
        r = value["R"] * unit
        dx, dy = b[0] - a[0], b[1] - a[1]
        d = math.hypot(dx, dy)
        if d < 1e-9 or abs(r) < d / 2 - 1e-3:
            raise Refused(f"Line {number}: this arc cannot be drawn.")
        h = math.sqrt(max(r * r - d * d / 4, 0)) * (-1 if clockwise == (r > 0) else 1)
        cx, cy = (a[0] + b[0]) / 2 - h * dy / d, (a[1] + b[1]) / 2 + h * dx / d
    else:
        i, j = value.get("I", 0) * unit, value.get("J", 0) * unit
        cx, cy = (i, j) if centre_absolute else (a[0] + i, a[1] + j)
    r0, r1 = math.hypot(a[0] - cx, a[1] - cy), math.hypot(b[0] - cx, b[1] - cy)
    if r0 < 1e-9 or abs(r0 - r1) > max(0.05, 0.005 * r0):
        raise Refused(f"Line {number}: this arc does not end on its circle.")
    start, end = math.atan2(a[1] - cy, a[0] - cx), math.atan2(b[1] - cy, b[0] - cx)
    turn = (start - end if clockwise else end - start) % (2 * math.pi)
    turn = 2 * math.pi if turn < 1e-9 else turn
    n = max(2, math.ceil(turn / (2 * math.acos(max(0.0, 1 - min(step / r0, 1))))))
    for k in range(1, n):
        t, q = k / n, start + (-turn if clockwise else turn) * k / n
        r = r0 + (r1 - r0) * t
        yield (cx + r * math.cos(q), cy + r * math.sin(q), a[2] + (b[2] - a[2]) * t)
    yield tuple(b)


def lean(rows):
    """Rows without moves that go nowhere at 0.001 mm, the way a file stores them."""
    rows = np.round(np.asarray(rows, float), 3)
    keep = np.r_[True, (np.diff(rows[:, :3], axis=0) != 0).any(1)]
    return rows[keep]


def _same(got, want):
    off = float(np.abs(got - want).max()) if len(want) else 0.0
    if off > 0.005:
        raise Refused(f"The finished file is {off:.3f} mm away from the plan. Nothing was released.")
    return off


def prove_laser(text, jobs):
    """Reads a laser file again: (its rows, largest difference from the plan in mm)."""
    want = np.round(np.concatenate([np.asarray(rows, float) for _, rows in jobs]), 3)
    got = np.asarray(read(text)[0][1], float)[1:-1]  # without where the head stood and its way home
    keep = np.r_[True, (np.diff(want[:, :2], axis=0) != 0).any(1)]
    want = want[keep]
    if len(got) != len(want) or (np.abs(got[:, 3:] - want[:, 3:]) > 1e-3).any():
        raise Refused("The finished file does not match the plan. Nothing was released.")
    return got, _same(got[:, :2], want[:, :2])


def prove(files, jobs):
    """Reads the finished files again and compares every move with the plan; returns the largest difference in mm."""
    want = lean(np.concatenate([np.asarray(job.rows, float)[:, :4] for job in jobs]))
    parts = []
    for text in files.values():
        for _, rows in read(text):
            rows = np.asarray(rows, float)[2:]  # where the machine happened to stand, and straight up from there
            parts.append(rows[:, :4])
    got = lean(np.concatenate(parts)) if parts else np.zeros((0, 4))
    if len(got) != len(want):
        raise Refused(f"The finished file has {len(got)} moves and the plan {len(want)}. Nothing was released.")
    if (np.sign(got[:, 3]) != np.sign(want[:, 3])).any():
        raise Refused("A cutting move and a rapid move were mixed up in the finished file. Nothing was released.")
    return _same(got[:, :3], want[:, :3])

