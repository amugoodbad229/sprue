import hashlib
import io
import json
import math
import zipfile

import numpy as np
import pytest

from sprue import check, cli, feeds, gcode, laser, mesh, mill, printer, scene, setup, shapes, sides, strong, waves
from sprue.stock import Stock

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
    mesh.write(path, tris)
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


def test_the_feed_follows_the_force():
    # The law against six of the forces measured in the paper (table 1): width of cut mm, feed mm/min, newton.
    law = lambda wide, feed: 0.3797 * wide ** feeds.WIDTH * feed ** feeds.FEED
    for wide, feed, force in ((0.2, 100, 1.81), (0.2, 600, 5.10), (0.6, 300, 7.54), (0.8, 500, 14.19), (1.2, 100, 7.14), (1.2, 600, 22.19)):
        assert law(wide, feed) == pytest.approx(force, rel=0.13)
    spec = mill.tool("flat", 6, "aluminium", {"rpm": 12000, "feed": 5000})

    def feed(wide, deep):
        """The feed in the middle of a straight cut along the edge of a block."""
        job = mill.Program("Clear the bulk", spec)
        job.go(-10, wide - 3, 5)
        job.go(-10, wide - 3, -deep, spec["plunge"])
        job.go(70, wide - 3, -deep, spec["feed"])
        feeds.even((60, 40, 10), [job], 5000, mill.BITE)
        return next(row[3] for row in job.rows[2:] if row[0] > 30) / spec["feed"]
    usual, down = mill.BITE * 6, spec["down"]
    assert feed(usual, down) == pytest.approx(1, abs=0.08)
    assert feed(4, down) == pytest.approx((4 / usual) ** (-feeds.WIDTH / feeds.FEED), rel=0.1) and feed(6, 2 * down) == pytest.approx(feeds.SLOWEST, abs=0.01)
    assert feed(usual, 2 * down) == pytest.approx(2 ** (-1 / feeds.FEED), rel=0.1)
    assert feed(0.5, down) == pytest.approx(feeds.FASTEST, abs=0.01)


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


def test_nothing_stands_above_a_hole_that_starts_further_down():
    step = solid((2.5, 8), (2.5, 0), (40, 30, 0), (40, 30, 20), (12, 20), (12, 8), (2.5, 8))
    block, jobs, _ = mill.plan(step)
    _, states, _, _, cell = check.run(block, jobs)
    x, y = block.size[:2] / 2
    assert jobs[0].title == "Clear the bulk" and any(job.title == "Drill 5 mm" for job in jobs)
    assert states[1][int(y / cell), int(x / cell)] < block.high[2] - 11


def test_a_part_is_milled_from_the_sides_it_needs(tmp_path, capsys):
    """A long block with a groove in its top and one in its right side, too long to do either from its ends."""
    x, z = (0, 10, 20, 32, 40), (0, 8, 16, 22, 30)
    faces = np.concatenate([mesh.box((x[i], 0, z[k]), (x[i + 1], 70, z[k + 1])) for i in range(4) for k in range(4) if (i, k) not in ((1, 3), (3, 1))]).reshape(-1, 6, 3)
    _, which, count = np.unique(faces.min(1) + faces.max(1), axis=0, return_inverse=True, return_counts=True)
    tris = faces[count[which.ravel()] == 1].reshape(-1, 3, 3)  # without the walls between two blocks
    assert mesh.open_edges(tris) == 0 and mesh.volume(tris) == pytest.approx((40 * 30 - 80 - 64) * 70)
    turn, names, lost = sides.choose(tris, 6, 4)
    assert names in (["top", "right", "underside"], ["top", "left", "underside"]) and lost == 0
    code, told = answer(capsys, "cnc", stl(tmp_path / "side.stl", tris), "--every-side", "--out", tmp_path / "out")
    assert code == 0 and [side["up"] for side in told["sides"]] == names and told["surface_finished_percent"] > 97
    assert all(side["cut_into_part_mm"] < 0.05 and side["rapid_into_material"] == 0 for side in told["sides"])
    film = (tmp_path / "out" / "cam_underside.glb").read_bytes()
    doc = json.loads(film[20:20 + int.from_bytes(film[12:16], "little")])
    slab = next(node["extras"]["grows"] for node in doc["nodes"] if node["name"] == "Material")
    assert slab["at"][0] == 0 and slab["count"][0] > 0  # the film begins before the cut
    assert all(o["stick_out_mm"] <= mill.REACH * float(o["tool"].split()[0]) + 1 for side in told["sides"] for o in side["operations"] if "mill" in o["tool"])


def test_the_laser_cuts_the_drawing_with_its_own_width_taken_off(tmp_path):
    corners = [(0, 0), (60, 0), (60, 40), (0, 40)]
    sides = [("CUT", a, b) for a, b in zip(corners, corners[1:] + corners[:1])]
    sides[1] = ("CUT", sides[1][2], sides[1][1])  # drawn the other way round
    drawing = dxf(tmp_path / "a.dxf", *sides, ("ENGRAVE", (5, 5), (55, 5)))
    stencil = stl(tmp_path / "a.stl", PLATE)
    svg = tmp_path / "a.svg"
    svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="50mm" height="50mm" viewBox="0 0 50 50"><rect x="5" y="5" width="40" height="40" stroke="#ff0000" fill="none"/><circle cx="25" cy="25" r="8" stroke="#ff0000" fill="none"/></svg>')
    for file, loops, length in ((drawing, 1, 200 + 50 + 0.3 * math.pi / 2), (stencil, 2, 140 + 10 * math.pi), (svg, 2, 160 + 16 * math.pi)):
        [(jobs, design)], facts = laser.plan(file, "plywood", 3)
        rows, off = gcode.prove_laser(gcode.laser(jobs, "a"), jobs)
        told = laser.check(rows, design, facts)
        assert off < 0.002 and told["outside_sheet"] == 0 and told["shape_error_mm"] < 0.01 and told["loops"] == loops
        assert told["cut_length_mm"] == pytest.approx(length, abs=0.8)


def test_parts_share_the_sheets(tmp_path):
    ring = [np.c_[r * np.cos(a), r * np.sin(a)] for r in (48, 40) for a in [np.arange(N) * 2 * np.pi / N]]
    svg = lambda name, *loops: (tmp_path / name).write_text('<svg xmlns="http://www.w3.org/2000/svg" width="200mm" height="200mm" viewBox="-100 -100 200 200">' + "".join(
        f'<polygon points="{" ".join(f"{x:.4f},{y:.4f}" for x, y in loop)}" stroke="#ff0000" fill="none"/>' for loop in loops) + "</svg>") and tmp_path / name
    bracket = svg("bracket.svg", [(0, 0), (60, 0), (60, 15), (15, 15), (15, 60), (0, 60)])
    sheets, facts = laser.plan(bracket, "plywood", 3, copies=30)
    held = [len(design) for _, design in sheets]
    assert held[0] >= 24 and sum(held) == 30  # 15 on a sheet without turning them
    for jobs, design in sheets:
        told = laser.check(gcode.prove_laser(gcode.laser(jobs, "a"), jobs)[0], design, facts)
        assert told["outside_sheet"] == 0 and told["shape_error_mm"] < 0.01 and sum(map(mesh.area, design)) == pytest.approx(len(design) * 1575, rel=1e-3)
    # Three different parts on a sheet that only holds the ring: the others go in its hole, and are cut before it.
    small, bar = svg("small.svg", [(0, 0), (30, 0), (0, 30)]), svg("bar.svg", [(0, 0), (40, 0), (40, 10), (0, 10)])
    [(jobs, design)], facts = laser.plan([svg("ring.svg", *ring), small, bar], "plywood", 3, sheet=(104, 104))
    assert len(design) == 4 and laser.check(gcode.prove_laser(gcode.laser(jobs, "a"), jobs)[0], design, facts)["shape_error_mm"] < 0.01
    cuts = np.split(np.array(jobs[-1][1]), np.flatnonzero(np.array(jobs[-1][1])[:, 3] == 0)[1:])
    assert [np.ptp(c[:, 0]) > 70 for c in cuts] == [False, False, True, True] and np.ptp(cuts[2][:, 0]) < np.ptp(cuts[3][:, 0])
    with pytest.raises(mesh.Refused, match="room"):
        laser.plan(bracket, "plywood", 3, sheet=(50, 50))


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


def test_only_plates_that_suit_the_filament_are_offered():
    def of(name, material):
        told = printer.choose(name, material)
        return printer.plates(told["machine"], told["filament"]), told["process"]["curr_bed_type"]
    assert of("Creality Ender-3 V3 0.4 nozzle", "PETG") == (["High Temp Plate", "Textured PEI Plate", "Cool Plate"], "High Temp Plate")
    assert of("Bambu Lab X1 Carbon 0.4 nozzle", "ABS")[1] == "High Temp Plate" and of("Bambu Lab X1 Carbon 0.4 nozzle", "PLA")[1] == "Cool Plate"
    assert len(of("Anycubic Predator 0.4 nozzle", "PLA")[0]) == 1
    with pytest.raises(printer.Refused, match="not for PETG"):
        printer.choose("Creality Ender-3 V3 0.4 nozzle", "PETG", plate="Engineering Plate")


def test_the_command_line_answers_in_json_and_leaves_no_old_program(tmp_path, capsys):
    part, out = stl(tmp_path / "part.stl", PLATE), tmp_path / "out"
    code, told = answer(capsys, "laser", part, "--material", "plywood", "--out", out)
    assert code == 0 and told["thickness_mm"] == 3 and len(told["program"][0]["sha256"]) == 64 and (out / "laser.glb").read_bytes()[:4] == b"glTF"
    code, told = answer(capsys, "laser", part, "--material", "pvc", "--out", out)
    assert code == 1 and "chlorine" in told["why"] and not list(out.glob("laser*"))
    code, told = answer(capsys, "cnc", stl(tmp_path / "pocket.stl", POCKET), "--both-sides", "--controller", "iso", "--out", out)
    assert code == 0 and len(told["sides"]) == 2 and {p.name for p in out.glob("*.nc")} == {"cam.nc", "cam_underside.nc"} and len(told["replay"]) == 2


def test_newer_printers_are_fetched_and_older_ones_are_not_used(tmp_path, capsys, monkeypatch):
    def pack(orca, form=1):
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as z:
            z.writestr("about.json", json.dumps({"orca": orca, "format": form}))
            z.writestr("index.json", json.dumps([["Printer of tomorrow", "Maker"]]))
        return out.getvalue()
    there, clear = {}, lambda: (printer._newest.cache_clear(), printer._pack.cache_clear())
    monkeypatch.setattr(printer, "FETCHED", tmp_path / "profiles.zip")
    monkeypatch.setattr(cli, "_ask", lambda address: io.BytesIO(json.dumps({"assets": [{"name": "profiles.zip", "browser_download_url": "x", "digest": there["digest"]}]}).encode() if "api." in address else there["data"]))

    def offer(data, digest=None):
        there.update(data=data, digest="sha256:" + (digest or hashlib.sha256(data).hexdigest()))
        clear()
        return answer(capsys, "update")[1]
    try:
        told = offer(pack("v99.0.1"))
        assert told["new"] and told["orca"] == "v99.0.1" and told["before"] > 1200 and printer.printers() == ["Printer of tomorrow"]
        assert not answer(capsys, "update")[1]["new"]
        assert "damaged" in offer(pack("v99.0.2"), "0" * 64)["why"] and "newer sprue" in offer(pack("v99.1.0", 2))["why"] and printer.printers() == ["Printer of tomorrow"]
        assert offer(pack("v1.9.0"))["orca"] != "v1.9.0" and len(printer.printers()) > 1200  # the package came with newer ones
    finally:
        monkeypatch.undo()
        clear()


def test_waves_fill_an_overhang_from_its_shore():
    here, solid = [shapes.box((0, 0), (30, 20))], [shapes.box((0, 0), (10, 20))]
    lines, share = waves.fronts(shapes.minus(here, solid), solid, here, 0.35, 0.2)
    # Straight shore, straight waves: one every 0.35 mm, each beside the one before.
    middle = sorted(float(np.interp(10, *path[np.argsort(path[:, 1])][:, ::-1].T)) for path, flow in lines[:-1] if flow == 1)
    assert middle[0] == pytest.approx(10.175, abs=0.01) and np.diff(middle) == pytest.approx(0.35, abs=0.005)
    assert share > 0.98 and lines[-1][0][:, 0].max() == pytest.approx(29.8, abs=0.01)
    assert waves.fronts(shapes.minus(here, solid), [], here, 0.35, 0.2) == ([], 0.0)  # nothing to hold on to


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


def test_a_box_gets_twice_the_infill_and_the_rest_keeps_its_own(tmp_path, capsys, monkeypatch):
    try:
        printer.engine()
    except mesh.Refused:
        pytest.skip("the slicing engine is not here")
    kept = []
    monkeypatch.setattr(printer, "check", lambda parts, copies, moves, features, real=printer.check: kept.append((moves, features)) or real(parts, copies, moves, features))
    part = stl(tmp_path / "block.stl", mesh.box((0, 0, 0), (60, 30, 20)))
    words = ["print", part, "--printer", "Prusa MK4S 0.4 nozzle", "--out", tmp_path / "out"]
    assert answer(capsys, *words)[0] == 0
    code, told = answer(capsys, *words, "--strong", 40, -1, -1, 61, 31, 21)
    if "too old" in told.get("why", ""):
        pytest.skip(told["why"])
    assert code == 0 and told["strong"] == {"infill_percent": 30, "elsewhere_percent": 15}
    long = []
    for moves, features in kept:
        way = np.linalg.norm(np.diff(moves[:, :3], axis=0, prepend=moves[:1, :3]), axis=1)
        fill = (moves[:, 7] == 10) & (moves[:, 8] == features.index("Sparse infill"))
        wall = moves[(moves[:, 7] == 10) & (moves[:, 8] == features.index("Outer wall")), 0]
        long.append(np.histogram(moves[fill, 0], np.linspace(wall.min(), wall.max(), 4), weights=way[fill])[0])
    assert long[1][0] == pytest.approx(long[0][0], rel=0.1) and long[1][2] == pytest.approx(2 * long[0][2], rel=0.15)
    assert answer(capsys, *words, "--strong", 100, 0, 0, 110, 10, 10)[0] == 1
    # Zones from files, one inside the other: 15, 30 and 60 %. The outer one reaches out of the part, as it may.
    wide, small = stl(tmp_path / "wide.stl", mesh.box((20, -1, -1), (61, 31, 21))), stl(tmp_path / "small.stl", mesh.box((40, -1, -1), (61, 31, 21)))
    kept.clear()
    code, told = answer(capsys, *words, "--zone", wide, 30, "--zone", small, 60)
    if "too old" in told.get("why", ""):
        pytest.skip(told["why"])
    assert code == 0 and told["zones"] == [30, 60]
    moves, features = kept[0]
    way = np.linalg.norm(np.diff(moves[:, :3], axis=0, prepend=moves[:1, :3]), axis=1)
    fill, wall = ((moves[:, 7] == 10) & (moves[:, 8] == features.index(f)) for f in ("Sparse infill", "Outer wall"))
    thirds = np.histogram(moves[fill, 0], np.linspace(moves[wall, 0].min(), moves[wall, 0].max(), 4), weights=way[fill])[0]
    assert thirds[1] == pytest.approx(2 * long[0][1], rel=0.2) and thirds[2] == pytest.approx(4 * long[0][2], rel=0.2)
    assert answer(capsys, *words, "--zone", small, 160)[0] == 1


def test_a_part_is_set_up_the_way_it_will_be_printed(tmp_path, capsys):
    turned = stl(tmp_path / "part.stl", ISLAND[:, ::-1] * (1, 1, -1))  # upside down: its floor hangs over the rim
    words = ("setup", turned, "--printer", "Bambu Lab P1S 0.4 nozzle", "--out", tmp_path)
    code, told = answer(capsys, *words)
    assert code == 0 and told["fits"] and told["overhang_mm2"] > 1000 and "PETG" in told["materials"] and told["skin_mm"] == 0.87, told  # two walls of 0.42 and 0.45 mm
    code, best = answer(capsys, *words, "--then", "best", "--copies", 3)
    whole = mesh.read(best["part"])
    assert best["overhang_mm2"] == 0 and best["touches_plate_mm2"] == pytest.approx(3000) and best["part_mm"] == [60, 50, 14]
    assert mesh.open_edges(whole) == 0 and mesh.volume(whole) == pytest.approx(3 * mesh.volume(ISLAND), rel=1e-4) and whole[..., 2].min() == pytest.approx(0, abs=1e-4)
    # Two quarter turns are a half turn, and the face that is touched goes down.
    first = answer(capsys, *words, "--then", "x")[1]
    assert answer(capsys, *words, "--turn", *first["turn"], "--then", "x")[1]["overhang_mm2"] == 0
    side = answer(capsys, *words, "--face-down", 30, 0, 7)[1]
    assert side["part_mm"] == [14, 50, 60] and side["touches_plate_mm2"] == pytest.approx(50 * 14)
    crowd = answer(capsys, *words, "--copies", 99)[1]
    assert not crowd["fits"] and "99 copies" in crowd["why_not"]


def test_a_lever_is_printed_lying_down(tmp_path, capsys):
    # A beam held at one end: the stress in its middle section is that of the textbook, 6 F L / (b h²).
    lever = mesh.box((0, 0, 0), (100, 10, 10))

    def case(p):
        end = p[:, 0] > 99.9
        return np.outer(end / end.sum(), [0, 0, 1.0]), p[:, 0] < 0.1
    assert np.percentile(abs(strong.stresses(lever, 4000, case)[:, 0]), 100) == pytest.approx(6 * 100 / 10**3, rel=0.2)
    ups = np.array([[1.0, 0, 0], [0, 1, 0], [0, 0, 1]])
    left = strong.kept(strong.stresses(lever), ups)
    assert left[0] == pytest.approx(strong.BOND, abs=0.02) and (left[1:] > 0.95).all()
    # It comes standing on its end, is laid down, and is half as long.
    words = ("setup", stl(tmp_path / "part.stl", lever[..., [1, 2, 0]]), "--printer", "Bambu Lab P1S 0.4 nozzle", "--out", tmp_path, "--scale", 50)
    assert answer(capsys, *words)[1]["strength_percent"] == 50
    told = answer(capsys, *words, "--then", "strong")[1]
    assert told["strength_percent"] > 95 and told["part_mm"][2] == 5 and max(told["part_mm"]) == 50 and mesh.volume(mesh.read(told["part"])) == pytest.approx(1250, rel=1e-4)
    # As long as this it only fits standing, and then it stands.
    tall = answer(capsys, *words[:-1], 248, "--then", "strong")[1]
    assert tall["fits"] and not answer(capsys, *words, "--scale", 400, "--then", "strong")[1]["fits"]


def test_the_need_for_support_is_the_formula():
    # A block needs its own volume whichever side it stands on: only its top is level and off the bed.
    block = solid((0,), (40, 30, 0), (40, 30, 12), (12,))
    assert setup.need(block)(np.array([[0, 0, 1.0], [1, 0, 0], [0, -1, 0]])) == pytest.approx(40 * 30 * 12, rel=1e-6)
    ways = np.random.default_rng(1).normal(size=(50, 3))
    ways /= np.linalg.norm(ways, axis=1)[:, None]
    n, size = mesh.normals(BOWL)
    plain = [(size * (BOWL.mean(1) @ up - (BOWL @ up).min()) * (n @ up) ** 2).sum() for up in ways]
    assert setup.need(BOWL)(ways) == pytest.approx(plain, rel=1e-5)
    # An egg has no face to stand on: the way up is free, and better than any other that is tried.
    egg = solid((-10,), *[(10 * math.cos(t), 10 * math.sin(t) * 3) for t in np.linspace(-math.pi / 2, math.pi / 2, 24)[1:-1]], (30,))
    assert setup.need(egg)(setup.best(egg)[2:]) <= setup.need(egg)(ways).min()


def test_the_floor_is_the_bed_of_the_printer(tmp_path):
    square, kept, high = setup.bed(printer.choose("Bambu Lab P1S 0.4 nozzle")["machine"])
    assert np.ptp(square, axis=0).tolist() == [256, 256] and kept.max(0).tolist() == [18, 28] and high == 250
    round_ = setup.bed(printer.choose("Anycubic Predator 0.4 nozzle")["machine"])[0]
    assert len(round_) == 72 and setup.inside(np.array([[184.0, 0]]), round_) and not setup.inside(np.array([[150.0, 150]]), round_)
    piece = setup.crop(square, np.array([-20, 100]), np.array([40, 140]))
    assert piece.min(0).tolist() == [0, 100] and piece.max(0).tolist() == [40, 140]
    film = scene.Scene()
    setup.floor(film, round_, (0, 0))
    ends = {n["name"]: film.accessors[film.meshes[n["mesh"]]["primitives"][0]["attributes"]["POSITION"]]["max"] for n in film.nodes}
    assert set(ends) == {"Build plate", "Grid 10 mm", "Grid 50 mm"} and ends["Grid 50 mm"][1] == 0 and ends["Build plate"][0] == pytest.approx(0.185, abs=1e-3)


def test_an_arm_is_printed_in_the_air_and_a_bridge_is_left_alone(tmp_path, capsys):
    try:
        printer.engine()
    except mesh.Refused:
        pytest.skip("the slicing engine is not here")

    def prism(outline):  # the outline (x, z) of a part that is 20 mm deep, and its triangles
        points, tris = outline
        flat = [[(points[i][0], y, points[i][1]) for i in (t if y else t[::-1])] for y in (0, 20) for t in tris]
        ring = list(zip(points, points[1:] + points[:1]))
        side = [q for (a, b), (c, d) in ring for q in ([(a, 0, b), (c, 0, d), (c, 20, d)], [(a, 0, b), (c, 20, d), (a, 20, b)])]
        out = np.array(flat + side, float)
        return out if mesh.volume(out) > 0 else out[:, ::-1]
    arm = prism(([(0, 0), (12, 0), (12, 10), (36, 10), (36, 13), (12, 13), (0, 13)], [(0, 1, 2), (0, 2, 6), (2, 5, 6), (2, 3, 4), (2, 4, 5)]))
    gate = prism(([(0, 0), (8, 0), (8, 10), (28, 10), (28, 0), (36, 0), (36, 13), (28, 13), (8, 13), (0, 13)],
                  [(0, 1, 2), (0, 2, 9), (2, 8, 9), (2, 3, 7), (2, 7, 8), (3, 4, 5), (3, 5, 6), (3, 6, 7)]))
    assert mesh.open_edges(arm) == mesh.open_edges(gate) == 0
    code, told = answer(capsys, "print", stl(tmp_path / "arm.stl", arm), "--printer", "Bambu Lab A1 mini 0.4 nozzle", "--waves", "--out", tmp_path)
    assert code == 0, told
    assert told["waves"]["overhangs"] == 1 and told["waves"]["touching"] > 0.99 and told["waves"]["area_mm2"] == pytest.approx(480, abs=2) and not told["warnings"]
    text = (tmp_path / "print.gcode").read_text("utf-8")
    layer = text.split("; Z_HEIGHT: 10.2\n")[1].split("; CHANGE_LAYER")[0]
    x, laid = 0.0, 0.0
    for line in layer.split("; FEATURE: Wave overhang")[0].splitlines():  # the engine's own lines end where the post ends
        word = dict(waves._WORD.findall(line)) if line.startswith("G1 ") else {}
        x = float(word.get("X", x))
        if "X" in word and float(word.get("E", 0)) > 0:
            laid = max(laid, x)
    assert laid <= 90 - 18 + 12 + 0.01 and "M104 S200" in layer and "M109 S220" in layer
    # A nozzle beside the middle of the head, and a printer that counts its filament from the start of the job.
    for name in ("Bambu Lab P1S 0.4 nozzle", "Anycubic Kobra Plus 0.4 nozzle"):
        code, told = answer(capsys, "print", tmp_path / "arm.stl", "--printer", name, "--waves", "--out", tmp_path)
        assert code == 0 and told["footprint_error_mm"] < 0.1 and told["waves"]["touching"] > 0.99, told
    code, told = answer(capsys, "print", stl(tmp_path / "gate.stl", gate), "--printer", "Bambu Lab A1 mini 0.4 nozzle", "--waves", "--smooth-top", "--out", tmp_path)
    assert code == 0 and told["waves"]["overhangs"] == 0, told
