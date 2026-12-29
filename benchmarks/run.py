"""Repeats the measurements in METHOD.md: uv run --with matplotlib python benchmarks/run.py [folder with the wave G-code]

The G-code of the wave paper is open data (CC BY 4.0): https://doi.org/10.17632/xhw8xkjyc2 - the files "wave easy", "wave medium" and
"wave hard" from its folder G-code. Without it that part is left out; without the slicing engine the dome is.
"""
import re
import struct
import sys
import tempfile
from pathlib import Path

import numpy as np

from sprue import feeds, mesh, printer, shapes as sh, waves

FEED = np.array([100, 200, 300, 400, 500, 600.0])  # mm/min
WIDTH = np.array([0.2, 0.4, 0.6, 0.8, 1.0, 1.2])  # mm
FORCE = np.array([[1.81, 2.89, 3.42, 3.90, 4.45, 5.10], [3.17, 4.69, 5.44, 6.46, 7.90, 8.56], [4.33, 6.08, 7.54, 8.53, 11.00, 12.60],
                  [5.23, 7.48, 9.29, 12.02, 14.19, 16.18], [6.17, 8.74, 11.11, 14.50, 16.71, 18.90], [7.14, 9.48, 12.19, 16.39, 19.40, 22.19]])  # N, table 1


def force():
    wide, feed = np.meshgrid(WIDTH, FEED, indexing="ij")
    x, y = np.c_[np.ones(36), np.log(wide.ravel()), np.log(feed.ravel())], np.log(FORCE.ravel())
    fit = np.linalg.lstsq(x, y, rcond=None)[0]
    off = []
    for i in range(36):  # every point against a fit that did not see it
        rest = np.arange(36) != i
        off.append(abs(np.exp(x[i] @ np.linalg.lstsq(x[rest], y[rest], rcond=None)[0] - y[i]) - 1))
    print(f"force law: width ** {fit[1]:.3f} (used: {feeds.WIDTH}), feed ** {fit[2]:.3f} (used: {feeds.FEED}); points left out of the fit: {100 * np.mean(off):.1f} % mean, {100 * max(off):.1f} % largest error")


def _away(p, line):
    a, d = line[:-1], np.diff(line, axis=0)
    t = np.clip(((p[:, None] - a) * d).sum(2) / np.maximum((d * d).sum(1), 1e-12), 0, 1)
    return np.sqrt(((p[:, None] - a - t[..., None] * d) ** 2).sum(2)).min(1)


def authors(folder):
    for name in ("easy", "medium", "hard"):
        file = next((f for f in Path(folder).rglob("*.gcode") if f.stem.replace("_", " ").endswith(f"wave {name}")), None)
        if not file:
            raise SystemExit(f"There is no G-code called 'wave {name}' in {folder}.")
        x = y = z = 0.0
        lines, new = [], True
        for text in file.read_text("utf-8", "ignore").splitlines():
            if text[:3] not in ("G1 ", "G0 "):
                continue
            word = {k: float(v) for k, v in re.findall(r"([XYZEF])(-?\d*\.?\d+)", text.split(";")[0])}
            was, x, y, z = (x, y), word.get("X", x), word.get("Y", y), word.get("Z", z)
            if word.get("F") == 120 and word.get("E", 0) > 0 and z >= 19.9 and (x, y) != was:  # 2 mm/s on top of the pillar
                if new:
                    lines.append([was])
                lines[-1].append((x, y))
                new = False
            else:
                new = True
        lines = [np.array(one) for one in lines]
        rim = lines[-1][:-1] if mesh.area(lines[-1][:-1]) > 0 else lines[-1][-2::-1]  # their last line runs round the shape
        corner = sh._lean(rim, 0.03)
        after = np.roll(corner, -1, axis=0)
        shore = next(i for i in np.flatnonzero(np.linalg.norm(after - corner, axis=1) > 2) if _away((corner[i] + after[i])[None] / 2, lines[0])[0] < 0.4)
        a, b = corner[shore], after[shore]
        out = np.array([(b - a)[1], -(b - a)[0]]) / np.linalg.norm(b - a) * 2
        whole = sh.grow([rim], 0.2)
        solid = sh.minus([np.array([a + out, b + out, b, a])], [rim])
        mine, share = waves.fronts(sh.minus(whole, solid), solid, sh.union([*whole, *solid]), 0.35, 0.2, first=1)
        points = np.concatenate(lines[:-1])[::5]
        off = np.min([_away(points, path) for path, _ in mine], 0)
        print(f"waves, {name} shape: {sum(flow == 1 for _, flow in mine)} lines, theirs {len(lines)}; their lines are {np.median(off):.3f} mm (median) and {np.percentile(off, 95):.3f} mm (95 %) from ours; {100 * share:.1f} % covered")


def dome(name="Bambu Lab A1 mini 0.4 nozzle", ball=100.0, wide=25.0, foot=5.0, n=192):
    """The steps on a shallow dome, without and with smooth tops."""
    turn = np.arange(n) * 2 * np.pi / n
    base = np.sqrt(ball ** 2 - wide ** 2)
    top = lambda r: foot + np.sqrt(ball ** 2 - r ** 2) - base
    rings = [(0, 0), (wide, 0), *((r, top(r)) for r in wide * np.cos(np.linspace(0, np.pi / 2, 60))[:-1]), (0, top(0))]
    loops = [np.c_[r * np.cos(turn), r * np.sin(turn), np.full(n, z)] for r, z in rings]
    tris = np.concatenate([t for p, q in zip(loops, loops[1:]) for t in (np.stack([p, np.roll(p, -1, 0), np.roll(q, -1, 0)], 1), np.stack([p, np.roll(q, -1, 0), q], 1))])
    tris = tris[mesh.normals(tris)[1] > 1e-9]
    rows = np.zeros(len(tris), np.dtype([("n", "<3f4"), ("p", "<f4", (3, 3)), ("a", "<u2")]))
    rows["p"] = tris
    with tempfile.TemporaryDirectory() as folder:
        part = Path(folder) / "dome.stl"
        part.write_bytes(b"\0" * 80 + struct.pack("<I", len(rows)) + rows.tobytes())
        for label, changes in (("steps", {}), ("smooth top", {"zaa_enabled": 1})):
            answer, told, moves = printer.slice([part], Path(folder) / "dome.gcode", printer.choose(name), supports=False, changes=changes)
            wall = moves[(moves[:, 7] == 10) & (moves[:, 8] == answer["features"].index("Outer wall")), :2]
            on = np.flatnonzero((moves[1:, 7] == 10) & (moves[:-1, 7] == 10)) + 1
            p = np.concatenate([moves[on - 1, :3] + (moves[on, :3] - moves[on - 1, :3]) * u for u in np.linspace(0, 1, 60)])
            p[:, :2] -= (wall.min(0) + wall.max(0)) / 2
            grid = np.full((500, 500), -1.0)  # the highest line over every 0.1 mm
            at = np.floor((p[:, :2] + 25) / 0.1).astype(int)
            at, p = at[(abs(p[:, :2]) < 24.8).all(1)], p[(abs(p[:, :2]) < 24.8).all(1)]
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    np.maximum.at(grid, (at[:, 1] + dy, at[:, 0] + dx), p[:, 2])
            middle = (np.arange(500) + 0.5) * 0.1 - 25
            r = np.hypot(*np.meshgrid(middle, middle))
            off = (grid - top(np.minimum(r, wide)))[(r < 22) & (grid > foot - 1)]
            print(f"dome, {label}: {1000 * abs(off - off.mean()).mean():.0f} um mean error of the surface, {told['summary']['time'] / 60:.1f} min")


if __name__ == "__main__":
    force()
    if len(sys.argv) > 1:
        authors(sys.argv[1])
    try:
        dome()
    except mesh.Refused as why:
        print(f"dome: {why}")
