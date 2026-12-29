"""sprue: a part in, a checked machine program and its replay out.

Every command prints one JSON object. The exit code is 0 for a finished job, 1 when it was refused with a reason, 2 for wrong words.
"""
import argparse
import hashlib
import io
import json
import sys
import time
import zipfile
from pathlib import Path

import numpy as np

from .mesh import Refused

NEXT = "Show the replay to the person who owns the machine. Nothing is sent to a machine from here: a person starts it, with this very file (sha256 above)."


def _release(folder, name, files, about):
    """Writes the finished program only after every check: what is in the folder may be run."""
    out = []
    for file, text in files.items():
        data = text.encode() if isinstance(text, str) else text
        (folder / file).write_bytes(data)
        out.append({"file": str(folder / file), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
    told = {"ok": True, "job": name, "program": out, **about, "next": NEXT}
    (folder / f"{name}.json").write_text(json.dumps(told, indent=1, ensure_ascii=False), "utf-8")
    return told


def _clear(folder, name):
    """Takes the program and the films of an earlier run away: after a refusal nothing old may look like the answer."""
    told = folder / f"{name}.json"
    if told.is_file():
        old = json.loads(told.read_text("utf-8"))
        for file in [one["file"] for one in old.get("program", [])] + old.get("replay", []):
            (folder / Path(file.replace("\\", "/")).name).unlink(missing_ok=True)
        told.unlink()


def _solid(path):
    from . import mesh
    tris = mesh.read(path)
    if gaps := mesh.open_edges(tris):
        raise Refused(f"{Path(path).name} is not a closed solid: {gaps} open edges. Export it again from the CAD file.")
    if mesh.volume(tris) < 0:
        raise Refused(f"{Path(path).name} is inside out. Export it again from the CAD file.")
    return tris


def cnc(a):
    from . import check, gcode, mesh, mill, replay, sides as ways
    tris = _solid(a.part)
    size = np.ptp(tris, axis=(0, 1))
    room = {"rpm": a.rpm, "feed": a.feed}
    sides = [("cam", tris, dict(below=a.base))]
    if a.both_sides:
        turned = tris * (1, -1, -1)  # turned over about the x axis
        sides.append(("cam_underside", turned, dict(above=a.base, below=0.0, only_top=True)))
    tools = dict(zip(("rough", "finish", "ball"), mill.sizes(tris, a.rough, a.finish, a.ball)))
    if a.every_side:
        turn, names, lost = ways.choose(tris, tools["rough"], tools["finish"])
        if lost and not (a.rough or a.finish):  # larger tools stick out further
            larger = dict(zip(tools, mill.sizes(tris, 6 if tools["rough"] < 6 else 10, None, a.ball)))
            found = ways.choose(tris, larger["rough"], larger["finish"])
            if found[2] < lost:
                tools, (turn, names, lost) = larger, found
        tris = tris @ turn.T
        sides = [("cam" if k == 0 else f"cam_{name}", tris, name) for k, name in enumerate(names)]
        left, slab = ways.stock(tris, tools["rough"] + 2, a.base)
    files, films, done, about = {}, [], [], {"sides": []}
    for name, part, more in sides:
        if a.every_side:
            side, more = more, ways.setup(more, left, slab)
            part = part @ ways.UP[side].T
        block, jobs, notes = mill.plan(part, a.material, room, **tools, scallop=a.scallop, **more)
        if not jobs:  # what is left here is too thin for a tool or out of its reach
            continue
        texts = gcode.mill(jobs, a.controller, name)
        off = gcode.prove(texts, jobs)
        told, states, _, _, cell = check.run(block, jobs)
        if told["cut_into_part_mm"] > a.tolerance:
            raise Refused(f"The tool would cut {told['cut_into_part_mm']} mm into the part. Use a smaller tool, or allow more with --tolerance.")
        if told["rapid_into_material"]:
            raise Refused("A fast move would run into the material.")
        if a.room and (block.size[:2] > np.asarray(a.room[:2]) + 1e-6).any():
            raise Refused(f"The block is {block.size[0]:.0f} x {block.size[1]:.0f} mm and the machine moves {a.room[0]:g} x {a.room[1]:g} mm.")
        film = a.out / f"{name}.glb"
        replay.mill(film, "CNC" if name == "cam" else f"CNC, {name[4:]}", block, jobs, a.material, under=(block.tris, a.base) if name == "cam_underside" else None)
        if a.every_side:
            left.cuts.append((ways.UP[side], block.move, states[-1], cell))
            done.append((ways.UP[side], block.move, jobs))
            for key in ("left_on_part_mm", "left_on_part_share", "left_on_part_mm3"):  # one side alone does not finish the part
                told.pop(key)
        files |= texts
        films.append(str(film))
        about["sides"].append({
            **({"up": side} if a.every_side else {}), "block_mm": [round(float(v), 2) for v in block.size], "zero": "front left corner of the block, on its top", "difference_from_plan_mm": round(off, 4), **told,
            "operations": [{"name": j.title, "tool": j.tool["name"], "rpm": j.tool["rpm"], "feed_mm_min": j.tool["feed"], "minutes": round(s / 60, 1), "stick_out_mm": out} for j, s, out in zip(jobs, told["seconds"], told["stick_out"])], "feed_by_force": notes})
        del about["sides"][-1]["seconds"], about["sides"][-1]["stick_out"]
    if a.every_side:
        about["surface_finished_percent"] = round(100 * ways.finished(tris, done), 1)
    unseen = lost if a.every_side else check.hidden(tris, a.both_sides)
    if unseen > max(1.0, 1e-3 * abs(mesh.volume(tris))):
        about["warnings"] = [f"About {unseen:.0f} mm3 stay filled with material: no straight tool in its holder reaches them from any side." if a.every_side else
                             f"{unseen:.0f} mm3 of recesses lie under the part itself, where a tool from {'either side' if a.both_sides else 'above'} cannot reach. They stay filled with material. --every-side may reach them."]
    about["cannot_reach_mm3"] = round(unseen, 1)
    about |= {"machine": "cnc", "part_mm": [round(float(v), 2) for v in size], "material": a.material, "controller": a.controller, "minutes": round(sum(o["minutes"] for s in about["sides"] for o in s["operations"]), 1), "replay": films}
    if a.every_side:
        about["clamping"] = f"The first side is held by the block. After that the part stands on {a.base:g} mm of material: hold it by that for every side but the last, and by the part itself for the underside. Whether the clamp is strong enough is not checked."
    elif not a.both_sides:
        about["left_to_do"] = f"The part stands on {a.base:g} mm of material that holds it. Saw it off, or run again with --both-sides to mill it away."
    return _release(a.out, "cam", files, about)


def _percent(text):
    try:
        if 0 <= float(text) <= 100:
            return float(text)
    except ValueError:
        pass
    raise Refused(f"{text} is not a density of infill: a number from 0 to 100.")


def print_(a):
    from . import mesh, printer, replay, setup, strong, waves
    parts, turns = [_solid(p) for p in a.part], [np.eye(3)] * len(a.part)
    if a.orient or a.orient_strong:
        turns = [setup.strongest(tris, strong.remembered(tris)) if a.orient_strong else setup.best(tris) for tris in parts]
        parts = [tris @ turn.T for tris, turn in zip(parts, turns)]
    presets = printer.choose(a.printer, a.material, a.quality, a.plate)
    for tris in parts:
        printer.fits(tris, presets["machine"])
    changes = dict(c.split("=", 1) for c in a.set or [])
    if a.supports == "on":
        changes = printer.supports(presets["process"]) | changes
    if a.smooth_top:
        changes = {"zaa_enabled": 1, **changes}
    if a.waves:
        if a.supports == "on":
            raise Refused("--waves prints overhangs without support. Leave --supports out.")
        a.supports, changes = "off", {**changes, **waves.ENGINE}
    about, zones = {}, []
    if len(parts) > 1 and (a.strong or a.zone):
        raise Refused("--strong and --zone are for one part at a time: they name places in that part.")
    for file, percent in a.zone or []:
        zones.append((_solid(Path(file)) @ turns[0].T, _percent(percent)))
        about["zones"] = [z[1] for z in zones]
    if a.strong:
        zone = printer.strong(parts[0], np.array(a.strong).reshape(-1, 2, 3), turns[0], {**presets["process"], **changes})
        zones.append(zone[:2])
        about["strong"] = {"infill_percent": zone[1], "elsewhere_percent": zone[2]}
    draft, files = a.out / "print.gcode.part", a.part
    if a.orient or a.orient_strong:
        files = [a.out / f"print_turned_{k + 1}.stl" for k in range(len(parts))]
        for file, tris in zip(files, parts):
            mesh.write(file, tris)
    try:
        answer, told, moves = printer.slice(files, draft, presets, a.copies, {"auto": None, "on": True, "off": False}[a.supports], changes, zones)
        text = draft.read_bytes()
        if a.waves:
            text, about["waves"], moves = printer.wave(text.decode(), presets, answer, told, moves)
            text = text.encode()
        whole = np.concatenate(parts)
        found = printer.check(parts, a.copies, moves, answer["features"])
        replay.printed(a.out / "print.glb", "3D print", moves, answer["features"], presets["machine"])
    finally:
        for file in (draft, *(files if files is not a.part else ())):
            file.unlink(missing_ok=True)
    about |= {
        "machine": "printer", "engine": answer["engine"], "printer": presets["machine"]["name"], "process": presets["process"]["name"], "filament": presets["filament"]["name"], "plate": presets["process"]["curr_bed_type"],
        "part_mm": [round(float(v), 2) for v in np.ptp(whole, axis=(0, 1))], "copies": a.copies, "supports": a.supports, **found, "warnings": answer["warnings"], "statistics": {"units": told["units"], **told["summary"]}, "before": f"The bed temperature is for a {presets['process']['curr_bed_type']}. If another plate is in the printer, name it with --plate.", "replay": [str(a.out / "print.glb")],
    }
    return _release(a.out, "print", {"print.gcode": text}, about)


def setup_(a):
    """The part as it will stand on the printer. The STL it writes is what `print` takes afterwards, without --orient or --copies."""
    from . import mesh, printer, setup
    tris = _solid(a.part)
    presets = printer.choose(a.printer, a.material, a.quality)
    if a.plate in printer.plates(presets["machine"], presets["filament"]):  # chosen for another material perhaps
        presets["process"]["curr_bed_type"] = a.plate
    if not 1 <= a.scale <= 10000:
        raise Refused("--scale is a percentage between 1 and 10000.")
    whole, facts = setup.show(tris, presets, a.copies, a.turn, a.then, a.face_down, a.out / "print_setup.glb", a.scale / 100)
    mesh.write(a.out / "print_setup.stl", whole)
    return {"ok": True, **facts, "part": str(a.out / "print_setup.stl"), "preview": str(a.out / "print_setup.glb")}


def laser_(a):
    from . import gcode, laser, mesh, replay
    sheets, facts = laser.plan(a.part, a.material, a.thickness, watts=a.watts, sheet=a.sheet, copies=a.copies, kerf=a.kerf, feed=a.feed, power=a.power, passes=a.passes)
    files, films, seen = {}, [], []
    for k, (jobs, design) in enumerate(sheets):
        name = "laser" if k == 0 else f"laser_{k + 1}"
        text = files[f"{name}.nc"] = gcode.laser(jobs, name)
        rows, off = gcode.prove_laser(text, jobs)
        told = laser.check(rows, design, facts)
        if told["outside_sheet"]:
            raise Refused("The laser would leave the sheet.")
        if told["shape_error_mm"] > 0.05:
            raise Refused(f"The cut shape is {told['shape_error_mm']} mm away from the drawing.")
        films.append(str(a.out / f"{name}.glb"))
        replay.laser(films[-1], "Laser cut" if len(sheets) == 1 else f"Laser cut, sheet {k + 1}", jobs, facts)
        minutes = round(told.pop("seconds") / 60, 1)
        seen.append({"difference_from_plan_mm": round(off, 4), **told, "minutes": minutes, "sheet_used_percent": round(100 * sum(map(mesh.area, design)) / (a.sheet[0] * a.sheet[1]), 1)})
    about = {"machine": "laser", **facts, "zero": "front left corner of the sheet", "minutes": round(sum(s["minutes"] for s in seen), 1), "sheets": seen, "replay": films,
             "before": "Speed and power are starting values. Cut a small square first, with the lid closed, the air on and somebody beside the machine."}
    return _release(a.out, "laser", files, about)


def printers(a):
    from . import printer
    names = printer.printers(" ".join(a.words))
    return {"ok": True, "count": len(names), "printers": names if a.all else names[:200]}


def _ask(address):
    import urllib.request
    return urllib.request.urlopen(urllib.request.Request(address, headers={"User-Agent": "sprue"}), timeout=60)


def _fetched(asset):
    with _ask(asset["browser_download_url"]) as got:
        data = got.read()
    if "sha256:" + hashlib.sha256(data).hexdigest() != asset["digest"]:
        raise Refused("The download was damaged on its way. Try again.")
    return data


def update(a):
    """Fetches the printer settings of the newest OrcaSlicer when there are newer ones. Who makes them: docs/UPDATES.md."""
    from . import printer
    before = len(printer.printers())
    with _ask("https://api.github.com/repos/amugoodbad229/sprue/releases/tags/printers") as told:
        pack = next(f for f in json.load(told)["assets"] if f["name"] == "profiles.zip")
    has = printer.FETCHED
    new = not has.is_file() or "sha256:" + hashlib.sha256(has.read_bytes()).hexdigest() != pack["digest"]
    if new:
        draft = has.with_suffix(".part")
        draft.write_bytes(_fetched(pack))
        if not printer.about(draft):
            draft.unlink()
            raise Refused("The new printer settings need a newer sprue.")
        draft.replace(has)  # in one step: a print that is being set up reads the old file or the new one
        printer._newest.cache_clear()
        printer._pack.cache_clear()
    return {"ok": True, "orca": printer.about(printer._newest())["orca"], "new": new, "printers": len(printer.printers()), "before": before}


def engine(a):
    """Fetches ovslice for this system next to the package. OpenVertical does this by itself."""
    import platform
    here = {("win32", "AMD64"): "win32-x64", ("linux", "x86_64"): "linux-x64", ("darwin", "arm64"): "darwin-arm64"}.get((sys.platform, platform.machine()))
    if not here:
        raise Refused("There is no slicing engine for this kind of computer yet. CNC and laser jobs work without it.")
    from . import printer
    with _ask("https://api.github.com/repos/amugoodbad229/sprue/releases/latest") as told:
        pack = max((f for f in json.load(told)["assets"] if f["name"].startswith(f"sprue-{here}")), key=lambda f: f["created_at"])
    data = _fetched(pack)
    root = Path(__file__).parents[2]
    folder = root / "ovslice"
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        z.extractall(root, [n for n in z.namelist() if n.startswith("ovslice/")])
    exe = folder / ("ovslice.exe" if sys.platform == "win32" else "ovslice")
    exe.chmod(0o755)
    return {"ok": True, "engine": str(printer.engine())}


def main(words=None):
    from . import printer
    top = argparse.ArgumentParser(prog="sprue", description="Turns a part into a checked program for a 3D printer, CNC mill or laser cutter, with a replay of the whole job.")
    kinds = top.add_subparsers(dest="kind", required=True)

    p = kinds.add_parser("print", help="STL to G-code for a 3D printer, with OrcaSlicer's engine")
    p.add_argument("part", nargs="+", type=Path)
    p.add_argument("--supports", choices=("auto", "on", "off"), default="auto", help="on: under what hangs too flat, close round it; auto: what the printer's settings say, for most of them none")
    p.add_argument("--waves", action="store_true", help="print level overhangs in the air, line by line, instead of on supports (new method, proven with PLA)")
    p.add_argument("--smooth-top", action="store_true", help="follow gently curved tops with the nozzle instead of leaving steps")
    p.add_argument("--copies", type=int, default=1)
    act = p.add_mutually_exclusive_group()
    act.add_argument("--orient", action="store_true", help="turn the part so that it needs the least support")
    act.add_argument("--orient-strong", action="store_true", help="turn the part so that its layers come apart least easily")
    p.add_argument("--strong", type=float, nargs=6, action="append", metavar=("X", "Y", "Z", "X2", "Y2", "Z2"), help="a box in the part, by two corners in the mm of its file, that gets twice the infill: put it where a stress analysis shows the highest stress")
    p.add_argument("--zone", nargs=2, action="append", metavar=("FILE", "PERCENT"), help="a closed STL in the place of the part in its file, and how dense the infill is inside it. May be given again: where zones overlap, the last one counts")
    p.add_argument("--set", action="append", metavar="KEY=VALUE", help="any OrcaSlicer process setting, such as sparse_infill_density=30%%")
    p.set_defaults(run=print_)

    p = kinds.add_parser("setup", help="shows a part on the bed of a printer before it is sliced, and turns it")
    p.add_argument("part", type=Path)
    p.add_argument("--copies", type=int, default=1)
    p.add_argument("--scale", type=float, default=100, help="size of the print in percent of the part")
    p.add_argument("--turn", type=float, nargs=9, default=(1, 0, 0, 0, 1, 0, 0, 0, 1), metavar="M", help="how the part is turned already: `turn` of the last answer")
    act = p.add_mutually_exclusive_group()
    act.add_argument("--then", choices=("strong", "best", "x", "y", "z"), help="strong: the way up in which the layers come apart least easily; best: the way up that needs the least support; x, y, z: a quarter turn about that axis")
    act.add_argument("--face-down", type=float, nargs=3, metavar=("X", "Y", "Z"), help="put the face at this point of the preview on the bed, mm with z up from the middle of the bed")
    p.set_defaults(run=setup_)
    for name in ("print", "setup"):
        p = kinds.choices[name]
        p.add_argument("--printer", required=True, help='for example "Bambu Lab P1S 0.4 nozzle"; see: sprue printers')
        p.add_argument("--material", default="PLA")
        p.add_argument("--quality", choices=("draft", "normal", "fine"), default="normal")
        p.add_argument("--plate", choices=printer.PLATES[1:], help="the build plate in the printer; the bed temperature depends on it")

    p = kinds.add_parser("cnc", help="STL to G-code for a 3-axis mill or router")
    p.add_argument("part", type=Path)
    p.add_argument("--material", default="aluminium")
    p.add_argument("--controller", choices=("grbl", "iso"), default="grbl", help="grbl: a file for every tool; iso: one file with tool changes (LinuxCNC, Mach, Fanuc and others)")
    p.add_argument("--rpm", type=float, default=12000, help="fastest the spindle turns")
    p.add_argument("--feed", type=float, default=1500, help="fastest the machine cuts, mm/min")
    p.add_argument("--room", type=float, nargs=3, metavar=("X", "Y", "Z"), help="how far the machine moves, mm")
    p.add_argument("--rough", type=float, help="diameter of the clearing tool, mm")
    p.add_argument("--finish", type=float, help="diameter of the finishing tool, mm")
    p.add_argument("--ball", type=float, help="diameter of the ball tool for curved faces, mm")
    p.add_argument("--scallop", type=float, default=0.01, help="height of the ridges left on curved faces, mm")
    p.add_argument("--base", type=float, default=6, help="material under the part that holds it, mm")
    act = p.add_mutually_exclusive_group()
    act.add_argument("--both-sides", action="store_true", help="also mill the underside after turning the block over")
    act.add_argument("--every-side", action="store_true", help="mill from every side the part needs, chosen by what a tool in its holder can reach")
    p.add_argument("--tolerance", type=float, default=0.05, help="how far the tool may cut into the part, mm")
    p.set_defaults(run=cnc)

    p = kinds.add_parser("laser", help="flat STL, SVG or DXF to G-code for a laser cutter")
    p.add_argument("part", nargs="+", type=Path, help="several different parts share the sheets")
    p.add_argument("--material", required=True)
    p.add_argument("--thickness", type=float)
    p.add_argument("--sheet", type=float, nargs=2, default=(300, 200), metavar=("X", "Y"))
    p.add_argument("--copies", type=int, default=1, help="of every part; what does not fit goes on a further sheet")
    p.add_argument("--watts", type=float, default=10, help="light the laser gives, not what it draws")
    p.add_argument("--kerf", type=float, help="width of the cut, mm")
    p.add_argument("--feed", type=float, help="cutting speed, mm/min")
    p.add_argument("--power", type=float, default=100, help="percent")
    p.add_argument("--passes", type=int, default=1)
    p.set_defaults(run=laser_)

    p = kinds.add_parser("printers", help="lists the printers that are known")
    p.add_argument("words", nargs="*")
    p.add_argument("--all", action="store_true", help="all of them, not the first 200")
    p.set_defaults(run=printers)
    kinds.add_parser("update", help="fetches the settings of the newest printers").set_defaults(run=update)
    kinds.add_parser("engine", help="fetches the slicing engine").set_defaults(run=engine)

    for name in ("print", "setup", "cnc", "laser"):
        kinds.choices[name].add_argument("--out", type=Path, default=Path("."), help="folder for the results")
    a = top.parse_args(words)
    begun = time.time()
    try:
        if hasattr(a, "out"):
            a.out.mkdir(parents=True, exist_ok=True)
            _clear(a.out, {"cnc": "cam"}.get(a.kind, a.kind))
        answer = a.run(a)
        answer["took_s"] = round(time.time() - begun, 1)
    except (Refused, OSError) as problem:
        answer = {"ok": False, "why": str(problem)}
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(answer, indent=1, ensure_ascii=False))
    return 0 if answer["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
