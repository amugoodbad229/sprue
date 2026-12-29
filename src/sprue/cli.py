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
    """Takes the program of an earlier run away: after a refusal nothing old may look like the answer."""
    told = folder / f"{name}.json"
    if told.is_file():
        for one in json.loads(told.read_text("utf-8")).get("program", []):
            (folder / Path(one["file"].replace("\\", "/")).name).unlink(missing_ok=True)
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
    from . import check, gcode, mesh, mill, replay
    tris = _solid(a.part)
    size = np.ptp(tris, axis=(0, 1))
    room = {"rpm": a.rpm, "feed": a.feed}
    sides = [("cam", tris, dict(below=a.base))]
    if a.both_sides:
        turned = tris * (1, -1, -1)  # turned over about the x axis
        sides.append(("cam_back", turned, dict(above=a.base, below=0.0, only_top=True)))
    files, films, about = {}, [], {"sides": []}
    for name, part, more in sides:
        block, jobs, notes = mill.plan(part, a.material, room, rough=a.rough, finish=a.finish, ball=a.ball, scallop=a.scallop, **more)
        texts = gcode.mill(jobs, a.controller, name)
        off = gcode.prove(texts, jobs)
        told, *_ = check.run(block, jobs)
        if told["cut_into_part_mm"] > a.tolerance:
            raise Refused(f"The tool would cut {told['cut_into_part_mm']} mm into the part. Use a smaller tool, or allow more with --tolerance.")
        if told["rapid_into_material"]:
            raise Refused("A fast move would run into the material.")
        if a.room and (block.size[:2] > np.asarray(a.room[:2]) + 1e-6).any():
            raise Refused(f"The block is {block.size[0]:.0f} x {block.size[1]:.0f} mm and the machine moves {a.room[0]:g} x {a.room[1]:g} mm.")
        film = a.out / f"{name}.glb"
        replay.mill(film, "CNC" if name == "cam" else "CNC, other side", block, jobs, a.material, under=None if name == "cam" else (block.tris, a.base))
        files |= texts
        films.append(str(film))
        about["sides"].append({
            "block_mm": [round(float(v), 2) for v in block.size], "zero": "front left corner of the block, on its top", "difference_from_plan_mm": round(off, 4), **told,
            "operations": [{"name": j.title, "tool": j.tool["name"], "rpm": j.tool["rpm"], "feed_mm_min": j.tool["feed"], "minutes": round(s / 60, 1)} for j, s in zip(jobs, told["seconds"])], "feed_by_force": notes})
        about["sides"][-1].pop("seconds")
    unseen = check.hidden(tris, a.both_sides)
    if unseen > max(1.0, 1e-3 * abs(mesh.volume(tris))):
        about["warnings"] = [f"{unseen:.0f} mm3 of recesses lie under the part itself, where a tool from {'either side' if a.both_sides else 'above'} cannot reach. They stay filled with material."
                             + ("" if a.both_sides else " --both-sides may reach them.")]
    about["cannot_reach_mm3"] = round(unseen, 1)
    about |= {"machine": "cnc", "part_mm": [round(float(v), 2) for v in size], "material": a.material, "controller": a.controller, "minutes": round(sum(o["minutes"] for s in about["sides"] for o in s["operations"]), 1), "replay": films}
    if not a.both_sides:
        about["left_to_do"] = f"The part stands on {a.base:g} mm of material that holds it. Saw it off, or run again with --both-sides to mill it away."
    return _release(a.out, "cam", files, about)


def print_(a):
    from . import printer, replay, waves
    parts = [_solid(p) for p in a.part]
    presets = printer.choose(a.printer, a.material, a.quality, a.plate)
    for tris in parts:
        if not a.orient:
            printer.fits(tris, presets["machine"])
    changes = dict(c.split("=", 1) for c in a.set or [])
    if a.smooth_top:
        changes = {"zaa_enabled": 1, **changes}
    if a.waves:
        if a.supports == "on":
            raise Refused("--waves prints overhangs without support. Leave --supports out.")
        a.supports, changes = "off", {**changes, **waves.ENGINE}
    about = {}
    draft = a.out / "print.gcode.part"
    try:
        answer, told, moves = printer.slice(a.part, draft, presets, a.copies, a.orient, {"auto": None, "on": True, "off": False}[a.supports], changes)
        text = draft.read_bytes()
        if a.waves:
            text, about["waves"], moves = printer.wave(text.decode(), presets, answer, told, moves)
            text = text.encode()
        whole = np.concatenate(parts)
        found = printer.check(parts, a.copies, moves, answer["features"], oriented=a.orient)
        replay.printed(a.out / "print.glb", "3D print", moves, answer["features"], presets["machine"])
    finally:
        draft.unlink(missing_ok=True)
    about |= {
        "machine": "printer", "engine": answer["engine"], "printer": presets["machine"]["name"], "process": presets["process"]["name"], "filament": presets["filament"]["name"], "plate": presets["process"]["curr_bed_type"],
        "part_mm": [round(float(v), 2) for v in np.ptp(whole, axis=(0, 1))], "copies": a.copies, "supports": a.supports, **found, "warnings": answer["warnings"], "statistics": {"units": told["units"], **told["summary"]}, "before": f"The bed temperature is for a {presets['process']['curr_bed_type']}. If another plate is in the printer, name it with --plate.", "replay": [str(a.out / "print.glb")],
    }
    return _release(a.out, "print", {"print.gcode": text}, about)


def setup_(a):
    """The part as it will stand on the printer. The STL it writes is what `print` takes afterwards, without --orient or --copies."""
    from . import mesh, printer, setup
    tris = _solid(a.part)
    presets = printer.choose(a.printer, a.material, a.quality, a.plate)
    whole, facts = setup.show(tris, presets, a.copies, a.turn, a.then, a.face_down, a.out / "print_setup.glb")
    mesh.write(a.out / "print_setup.stl", whole)
    return {"ok": True, **facts, "part": str(a.out / "print_setup.stl"), "preview": str(a.out / "print_setup.glb")}


def laser_(a):
    from . import gcode, laser, replay
    jobs, design, facts = laser.plan(a.part, a.material, a.thickness, watts=a.watts, sheet=a.sheet, copies=a.copies, kerf=a.kerf, feed=a.feed, power=a.power, passes=a.passes)
    text = gcode.laser(jobs, "laser")
    rows, off = gcode.prove_laser(text, jobs)
    told = laser.check(rows, design, facts)
    if told["outside_sheet"]:
        raise Refused("The laser would leave the sheet.")
    if told["shape_error_mm"] > 0.05:
        raise Refused(f"The cut shape is {told['shape_error_mm']} mm away from the drawing.")
    replay.laser(a.out / "laser.glb", "Laser cut", jobs, facts)
    minutes = round(told.pop("seconds") / 60, 1)
    about = {"machine": "laser", **facts, "zero": "front left corner of the sheet", "difference_from_plan_mm": round(off, 4), **told, "minutes": minutes, "replay": [str(a.out / "laser.glb")],
             "before": "Speed and power are starting values. Cut a small square first, with the lid closed, the air on and somebody beside the machine."}
    return _release(a.out, "laser", {"laser.nc": text}, about)


def printers(a):
    from . import printer
    names = printer.printers(" ".join(a.words))
    return {"ok": True, "count": len(names), "printers": names if a.all else names[:200]}


def engine(a):
    """Fetches ovslice for this system next to the package. OpenVertical does this by itself."""
    import platform
    import urllib.request
    here = {("win32", "AMD64"): "win32-x64", ("linux", "x86_64"): "linux-x64", ("darwin", "arm64"): "darwin-arm64"}.get((sys.platform, platform.machine()))
    if not here:
        raise Refused("There is no slicing engine for this kind of computer yet. CNC and laser jobs work without it.")
    from . import printer
    ask = lambda address: urllib.request.urlopen(urllib.request.Request(address, headers={"User-Agent": "sprue"}), timeout=60)
    with ask("https://api.github.com/repos/amugoodbad229/sprue/releases/latest") as told:
        pack = next(f for f in json.load(told)["assets"] if f["name"] == f"sprue-{here}.zip")
    with ask(pack["browser_download_url"]) as got:
        data = got.read()
    if "sha256:" + hashlib.sha256(data).hexdigest() != pack["digest"]:
        raise Refused("The download was damaged on its way. Try again.")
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
    p.add_argument("--supports", choices=("auto", "on", "off"), default="auto", help="auto keeps what the printer's settings say")
    p.add_argument("--waves", action="store_true", help="print level overhangs in the air, line by line, instead of on supports (new method, proven with PLA)")
    p.add_argument("--smooth-top", action="store_true", help="follow gently curved tops with the nozzle instead of leaving steps")
    p.add_argument("--copies", type=int, default=1)
    p.add_argument("--orient", action="store_true", help="turn the part so that it needs the least support")
    p.add_argument("--set", action="append", metavar="KEY=VALUE", help="any OrcaSlicer process setting, such as sparse_infill_density=30%%")
    p.set_defaults(run=print_)

    p = kinds.add_parser("setup", help="shows a part on the bed of a printer before it is sliced, and turns it")
    p.add_argument("part", type=Path)
    p.add_argument("--copies", type=int, default=1)
    p.add_argument("--turn", type=float, nargs=9, default=(1, 0, 0, 0, 1, 0, 0, 0, 1), metavar="M", help="how the part is turned already: `turn` of the last answer")
    act = p.add_mutually_exclusive_group()
    act.add_argument("--then", choices=("best", "x", "y", "z"), help="best: the way up that needs the least support; x, y, z: a quarter turn about that axis")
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
    p.add_argument("--both-sides", action="store_true", help="also mill the underside after turning the block over")
    p.add_argument("--tolerance", type=float, default=0.05, help="how far the tool may cut into the part, mm")
    p.set_defaults(run=cnc)

    p = kinds.add_parser("laser", help="flat STL, SVG or DXF to G-code for a laser cutter")
    p.add_argument("part", type=Path)
    p.add_argument("--material", required=True)
    p.add_argument("--thickness", type=float)
    p.add_argument("--sheet", type=float, nargs=2, default=(300, 200), metavar=("X", "Y"))
    p.add_argument("--copies", type=int, default=1)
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
