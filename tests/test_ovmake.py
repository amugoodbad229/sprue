import json
import math
import struct

import numpy as np
import pytest

from ovmake import check, cli, gcode, laser, mesh, mill, printer, scene
from ovmake.stock import Stock

N = 96


def solid(*rings):
    """A closed part from rings on top of each other: (width, depth, z) for a box, (radius, z) for a circle, (z,) for a point."""
    a = np.arange(N) * 2 * np.pi / N
    c, s = np.cos(a), np.sin(a)
    loops = []
    for ring in rings:
        if len(ring) == 3:
            w, d, z = ring
            k = 1 / np.maximum(abs(c), abs(s))
            loops.append(np.c_[c * k * w / 2, s * k * d / 2, np.full(N, z)])
        else:
            loops.append(np.c_[c * ring[0], s * ring[0], np.full(N, ring[1])] if len(ring) == 2 else np.tile([0, 0, ring[0]], (N, 1)))
    out = []
    for p, q in zip(loops, loops[1:]):
        out += [np.stack([p, np.roll(p, -1, 0), np.roll(q, -1, 0)], 1), np.stack([p, np.roll(q, -1, 0), q], 1)]
    tris = np.concatenate(out).astype(float)
    return tris[mesh.normals(tris)[1] > 1e-9]


def stl(path, tris):
    rows = np.zeros(len(tris), np.dtype([("n", "<3f4"), ("p", "<f4", (3, 3)), ("a", "<u2")]))
    rows["p"] = tris
    path.write_bytes(b"\0" * 80 + struct.pack("<I", len(tris)) + rows.tobytes())
    return path


POCKET = solid((0,), (40, 30, 0), (40, 30, 12), (9, 12), (9, 5), (5,))
BOWL = solid((0,), (40, 30, 0), (40, 30, 12), *[(12 * math.cos(t), 12 - 8 * math.sin(t)) for t in np.linspace(0, math.pi / 2, 24)[:-1]], (4,))
ISLAND = solid((0,), (60, 50, 0), (60, 50, 14), (20, 14), (20, 5), (5, 5), (5, 11), (11,))
PLATE = solid((5, 3), (5, 0), (40, 30, 0), (40, 30, 3), (5, 3))


def test_a_part_is_measured_and_a_broken_one_is_seen():
    assert mesh.open_edges(POCKET) == 0 and mesh.open_edges(POCKET[1:]) == 3
    assert mesh.volume(POCKET) == pytest.approx(40 * 30 * 12 - math.pi * 81 * 7, rel=1e-3)
    _, normals, _ = scene.solid(POCKET)
    assert np.isclose(abs(normals[:, 2]), 1).any() and np.allclose(np.linalg.norm(normals, axis=1), 1)


@pytest.mark.parametrize("part", [POCKET, BOWL, ISLAND], ids=["pocket", "bowl", "island"])
def test_the_mill_leaves_the_part_and_nothing_else(part):
    block, jobs, _ = mill.plan(part)
    told, *_ = check.run(block, jobs)
    assert told["cut_into_part_mm"] < 0.05 and told["rapid_into_material"] == 0 and told["left_on_part_mm"] < 0.1
    stock = Stock(block.size, 0.3)
    for job in jobs:
        for _ in stock.run(job.rows, job.tool):
            pass
    points, _, faces = stock.mesh()
    wide, deep = block.size[:2]
    assert mesh.volume(points[faces]) == pytest.approx(mesh.volume(part) + wide * deep * 6, rel=0.01)


@pytest.mark.parametrize("flavour", gcode.FLAVOURS)
def test_a_changed_number_in_the_file_is_found(flavour):
    _, jobs, _ = mill.plan(POCKET)
    files = gcode.mill(jobs, flavour, "part")
    assert gcode.prove(files, jobs) < 0.002
    name = next(iter(files))
    lines = files[name].splitlines()
    k = next(i for i, line in enumerate(lines) if i > len(lines) // 2 and line.startswith("X"))
    lines[k] = "X1.234"
    with pytest.raises(mesh.Refused):
        gcode.prove({**files, name: "\n".join(lines)}, jobs)


def test_what_no_tool_reaches_is_told():
    groove = solid((0,), (18, -6), (18, -1), (16, -1), (16, 1), (18, 1), (18, 6), (6,))
    assert check.hidden(groove, both_sides=True) == pytest.approx(math.pi * (18 ** 2 - 16 ** 2) * 2, rel=0.05)
    assert check.hidden(POCKET) < 1 and check.hidden(POCKET * (1, -1, -1)) == pytest.approx(math.pi * 81 * 7, rel=0.02)


def dxf(path, *lines):
    text = "0\nSECTION\n2\nENTITIES\n"
    for layer, a, b in lines:
        text += f"0\nLINE\n8\n{layer}\n10\n{a[0]}\n20\n{a[1]}\n11\n{b[0]}\n21\n{b[1]}\n"
    path.write_text(text + "0\nENDSEC\n0\nEOF\n")
    return path


def test_the_laser_cuts_the_drawing_with_its_own_width_taken_off(tmp_path):
    corners = [(0, 0), (60, 0), (60, 40), (0, 40)]
    sides = [("CUT", a, b) for a, b in zip(corners, corners[1:] + corners[:1])]
    sides[1] = ("CUT", sides[1][2], sides[1][1])  # drawn the other way round
    drawing = dxf(tmp_path / "a.dxf", *sides, ("ENGRAVE", (5, 5), (55, 5)))
    stencil = stl(tmp_path / "a.stl", PLATE)
    svg = tmp_path / "a.svg"
    svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="50mm" height="50mm" viewBox="0 0 50 50"><rect x="5" y="5" width="40" height="40" stroke="#ff0000" fill="none"/><circle cx="25" cy="25" r="8" stroke="#ff0000" fill="none"/></svg>')
    for file, loops, length in ((drawing, 1, 200 + 50 + 0.3 * math.pi / 2), (stencil, 2, 140 + 10 * math.pi), (svg, 2, 160 + 16 * math.pi)):
        jobs, design, facts = laser.plan(file, "plywood", 3)
        rows, off = gcode.prove_laser(gcode.laser(jobs, "a"), jobs)
        told = laser.check(rows, design, facts)
        assert off < 0.002 and told["outside_sheet"] == 0 and told["shape_error_mm"] < 0.01 and told["loops"] == loops
        assert told["cut_length_mm"] == pytest.approx(length, abs=0.8)


def test_the_laser_refuses_what_harms_or_cannot_work(tmp_path):
    with pytest.raises(mesh.Refused, match="chlorine"):
        laser.plan(stl(tmp_path / "a.stl", PLATE), "PVC", 3)
    with pytest.raises(mesh.Refused, match="flat"):
        laser.plan(stl(tmp_path / "b.stl", POCKET), "plywood", 3)


def test_printers_come_with_complete_settings():
    told = printer.choose("Bambu Lab P1S 0.4 nozzle", "PLA")
    assert printer.bed(told["machine"]) == (256, 256, 250) and told["process"]["layer_height"] == "0.2"
    assert printer._plate({"default_bed_type": "4"}) == "Textured PEI Plate" and told["process"]["curr_bed_type"] == "High Temp Plate" and printer.choose("Bambu Lab X1 Carbon 0.4 nozzle")["process"]["curr_bed_type"] == "Cool Plate"
    assert len(printer.printers()) > 1200 and "Prusa MK4S 0.4 nozzle" in printer.printers("mk4s")
    with pytest.raises(mesh.Refused, match="No printer"):
        printer.choose("a toaster")


def answer(capsys, *words):
    code = cli.main([str(w) for w in words])
    return code, json.loads(capsys.readouterr().out)


def test_the_command_line_answers_in_json_and_leaves_no_old_program(tmp_path, capsys):
    part, out = stl(tmp_path / "part.stl", PLATE), tmp_path / "out"
    code, told = answer(capsys, "laser", part, "--material", "plywood", "--out", out)
    assert code == 0 and told["thickness_mm"] == 3 and len(told["program"][0]["sha256"]) == 64 and (out / "laser.glb").read_bytes()[:4] == b"glTF"
    code, told = answer(capsys, "laser", part, "--material", "pvc", "--out", out)
    assert code == 1 and "chlorine" in told["why"] and not list(out.glob("*.nc"))
    code, told = answer(capsys, "cnc", stl(tmp_path / "pocket.stl", POCKET), "--both-sides", "--controller", "iso", "--out", out)
    assert code == 0 and len(told["sides"]) == 2 and {p.name for p in out.glob("*.nc")} == {"cam.nc", "cam_back.nc"} and len(told["replay"]) == 2


def test_a_print_is_as_large_as_the_part(tmp_path, capsys, monkeypatch):
    try:
        printer.engine()
    except mesh.Refused:
        pytest.skip("the slicing engine is not here")
    monkeypatch.chdir(tmp_path)  # and without --out: the program lands in the current folder
    code, told = answer(capsys, "print", stl(tmp_path / "part.stl", POCKET), "--printer", "Prusa MK4S 0.4 nozzle")
    assert code == 0, told
    assert told["footprint_error_mm"] < 0.3 and told["printed_height_mm"] == pytest.approx(12, abs=0.21) and (tmp_path / "print.glb").is_file()
    text = (tmp_path / "print.gcode").read_text("utf-8")
    assert told["statistics"]["time"] > 0 and len(json.dumps(told)) < 6000  # an agent reads all of it
    assert told["plate"] == "High Temp Plate" and "\nM140 S60" in text and "\nM104 " in text
