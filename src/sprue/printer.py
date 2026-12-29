"""3D printing: finds the settings of a printer and lets OrcaSlicer's engine (ovslice) make the G-code."""
import functools
import json
import os
import re
import subprocess
import sys
import tempfile
import zipfile
from importlib import resources
from pathlib import Path

import numpy as np

from . import mesh, waves
from .mesh import Refused

LIBRARY = "OrcaFilamentLibrary"  # filaments every maker builds on
PLATES = ["", "Cool Plate", "Engineering Plate", "High Temp Plate", "Textured PEI Plate", "Textured Cool Plate", "Supertack Plate"]  # numbered like this in some presets
HEAT = {"High Temp Plate": "hot", "Textured PEI Plate": "textured", "Engineering Plate": "eng", "Cool Plate": "cool", "Textured Cool Plate": "textured_cool", "Supertack Plate": "supertack"}  # what its temperature is called
QUALITY = {"draft": 0.28, "normal": 0.20, "fine": 0.12}  # layer height for a 0.4 mm nozzle


FETCHED = Path(__file__).parents[2] / "profiles.zip"  # newer presets than the ones in the package, from `sprue update`


def about(path):
    """What a pack of presets says about itself, or nothing when it cannot be read or is of a later kind."""
    try:
        with zipfile.ZipFile(path) as pack:
            told = json.loads(pack.read("about.json"))
            return told if told["format"] == 1 and json.loads(pack.read("index.json")) else None
    except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile):
        return None


@functools.cache
def _newest():
    """The fetched presets, unless the package came with newer ones."""
    own = resources.files(__package__).joinpath("data/profiles.zip")
    age = lambda path: [int(n) for n in re.findall(r"\d+", (about(path) or {}).get("orca", ""))]
    return FETCHED if age(FETCHED) > age(own) else own


@functools.cache
def _pack(name):
    with zipfile.ZipFile(_newest()) as pack:
        return json.loads(pack.read(f"{name}.json"))


def printers(words=""):
    """Names of printers that carry all the words."""
    words = words.lower().split()
    return [name for name, _ in _pack("index") if all(w in name.lower() for w in words)]


def _flat(maker, kind, name):
    """A preset with everything it inherits, as OrcaSlicer reads it."""
    chain, seen = [], set()
    while name:
        preset = _pack(maker)[kind].get(name) or _pack(LIBRARY)[kind].get(name)
        if preset is None or name in seen:
            raise Refused(f"The settings {name!r} are missing from the printer list.")
        seen.add(name)
        chain.append(preset)
        # Parts that were moved to a file of their own: over the parent, under the preset itself.
        chain += [_pack(maker)[kind][extra] for extra in reversed(preset.get("include", []))]
        name = preset.get("inherits")
    out = {}
    for preset in reversed(chain):
        out |= preset
    return {k: v for k, v in out.items() if k not in ("inherits", "include")}


def _names(value):
    return value if isinstance(value, list) else [v.strip() for v in str(value or "").split(";") if v.strip()]


def _meets(rule, machine):
    """Whether a printer meets a rule such as `printer_notes=~/.*MK4S.*/ and nozzle_diameter[0]==0.4`, the only kind the presets use."""
    for term in rule.split(" and "):
        found = re.fullmatch(r"\s*(\w+)(?:\[0\])?\s*(?:(=~|!~|==)\s*(.+?))?\s*", term)
        if not found:
            return False
        key, sign, want = found.groups()
        has = str((_names(machine.get(key)) or [""])[0]).split(",")[0] if sign == "==" else str(machine.get(key, ""))
        if sign is None:
            good = has == "1"
        elif sign == "==":
            good = float(has or 0) == float(want)
        else:
            good = bool(re.search(want.strip("/"), has, re.S)) == (sign == "=~")
        if not good:
            return False
    return True


def _fitting(maker, kind, machine, told):
    """Presets that may be used with a printer, flat."""
    out = {}
    for source in dict.fromkeys((maker, LIBRARY) if kind == "filament" else (maker,)):
        for name, preset in _pack(source)[kind].items():
            if preset.get("instantiation") == "true" and name not in out:
                flat = _flat(source, kind, name)
                fits, rule = _names(flat.get("compatible_printers")), "".join(_names(flat.get("compatible_printers_condition")))
                if machine in fits or (not fits and (_meets(rule, told) if rule else source == LIBRARY)):
                    out[name] = flat
    return out


def _plate(machine):
    """The build plate OrcaSlicer takes when nobody chose one. The temperature of the bed depends on it."""
    own = str(machine.get("default_bed_type") or "")
    if own.isdigit() and 0 < int(own) < len(PLATES):
        return PLATES[int(own)]
    if own in PLATES[1:]:
        return own
    return "Cool Plate" if not own and machine.get("printer_model") in ("Bambu Lab X1", "Bambu Lab X1 Carbon", "Bambu Lab X1E") else "High Temp Plate"


def plates(machine, filament):
    """The plates this printer can have and this filament sticks to, the usual one first. As in OrcaSlicer: most printers have one plate, and a bed temperature of 0 marks a plate that does not suit."""
    usual = _plate(machine)
    if not str(machine.get("printer_model")).startswith("Bambu Lab") and machine.get("support_multi_bed_types") != "1":
        return [usual]
    suits = [plate for plate, key in HEAT.items() if float((_names(filament.get(f"{key}_plate_temp")) or ["0"])[0]) > 0]
    return sorted(suits, key=lambda plate: plate != usual) or [usual]


def choose(printer, material="PLA", quality="normal", plate=None):
    """(machine, process, filament) presets for a printer by name, each complete."""
    found = next(((n, m) for n, m in _pack("index") if n.lower() == printer.lower()), None)
    if not found:
        near = printers(printer)
        found = next(((n, m) for n, m in _pack("index") if n in near and re.search(r"\b0\.4\b", n)), None) if near else None
        if not found or len({re.sub(r"\s*\(?\d\.\d+.*", "", n) for n in near}) > 1:
            raise Refused(f"No printer is called {printer!r}." + (f" Did you mean one of: {', '.join(near[:12])}?" if near else " Ask for the list with: sprue printers <words>"))
    name, maker = found
    machine = _flat(maker, "machine", name)
    nozzle = float(_names(machine.get("nozzle_diameter") or "0.4")[0].split(",")[0])
    processes = _fitting(maker, "process", name, machine)
    own = machine.get("default_print_profile")
    if own in processes and quality == "normal":
        process = own
    elif processes:
        goal = QUALITY[quality] * nozzle / 0.4
        process = min(processes, key=lambda n: (abs(float(processes[n].get("layer_height", 0.2)) - goal), n != own, len(n)))
    else:
        raise Refused(f"OrcaSlicer has no print settings for {name}.")
    filaments = _fitting(maker, "filament", name, machine)
    kind = material.upper()
    same = [n for n, f in filaments.items() if _names(f.get("filament_type"))[:1] == [kind]]
    if not same:
        kinds = sorted({t for f in filaments.values() for t in _names(f.get("filament_type"))[:1]})
        raise Refused(f"{name} has no settings for {material}. It has: {', '.join(kinds)}.")
    usual = _names(machine.get("default_filament_profile"))
    filament = next((n for n in usual if n in same), None) or min(same, key=lambda n: (n not in _pack(maker)["filament"], "generic" not in n.lower(), len(n), n))
    suits = plates(machine, filaments[filament])
    if plate and plate not in suits:
        raise Refused(f"The {plate} is not for {material} on the {name}. Take: {', '.join(suits)}.")
    return {k: {**v, "name": n} for k, n, v in (("machine", name, machine), ("process", process, {**processes[process], "curr_bed_type": plate or suits[0]}), ("filament", filament, filaments[filament]))}


def materials(name):
    """The kinds of plastic a printer has settings for."""
    maker = dict(_pack("index"))[name]
    found = _fitting(maker, "filament", name, _flat(maker, "machine", name))
    return sorted({t for f in found.values() for t in _names(f.get("filament_type"))[:1]})


def engine():
    """Where ovslice is: OVSLICE names it, or it lies in the engine folder next to this package or on the path."""
    from shutil import which
    exe = "ovslice.exe" if sys.platform == "win32" else "ovslice"
    places = [os.environ.get("OVSLICE"), Path(__file__).parents[2] / "ovslice" / exe, which("ovslice")]
    found = next((Path(p) for p in places if p and Path(p).is_file()), None)
    if not found:
        raise Refused("The slicing engine is not here yet. Fetch it with: sprue engine")
    return found


def bed(machine):
    """(width, depth, height) that can be printed on."""
    corners = np.array([list(map(float, p.split("x"))) for p in ",".join(_names(machine.get("printable_area"))).split(",")])
    return (*np.ptp(corners, axis=0).tolist(), float(machine.get("printable_height", 0) or 0))


def fits(tris, machine):
    size, room = np.ptp(tris, axis=(0, 1)), bed(machine)
    if size[2] > room[2] > 0 or min(size[:2]) > min(room[:2]) or max(size[:2]) > max(room[:2]):
        raise Refused(f"The part is {size[0]:.0f} x {size[1]:.0f} x {size[2]:.0f} mm and the printer has room for {room[0]:.0f} x {room[1]:.0f} x {room[2]:.0f} mm.")


def slice(parts, out, presets, copies=1, supports=None, changes=None, zones=()):
    """Runs the engine: (its answer, statistics, moves, names of the features). zones: (closed bodies as triangles, percent of infill inside them); where they overlap, the last one counts."""
    tool = engine()
    presets = {k: dict(v) for k, v in presets.items()}
    if supports is not None:
        presets["process"]["enable_support"] = "1" if supports else "0"
    machine = presets["machine"]
    for key, value in (changes or {}).items():
        presets["process"][key] = str(value)
        if key in machine:
            machine[key] = str(value)
    # The engine refuses Marlin printers that count every line on its own and never start again from zero; some of its own presets are like that.
    own = ["\n".join(v) if isinstance(v, list) else str(v or "") for v in map(machine.get, ("before_layer_change_gcode", "layer_change_gcode"))]
    if str(machine.get("gcode_flavor")).startswith("marlin") and str(machine.get("use_relative_e_distances", "1")) != "0" and not re.search(r"(?m)^\s*G92\s+E0", "\n".join(own)):
        machine["layer_change_gcode"] = f"{own[1]}\nG92 E0"
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        words = [str(tool)]
        for kind, preset in presets.items():
            file = folder / f"{kind}.json"
            # A complete preset: nothing left to look up.
            file.write_text(json.dumps({**preset, "type": kind, "from": "User", "inherits": ""}), "utf-8")
            words += [f"--{kind}", str(file)]
        # The engine cannot write to a name without a folder.
        words += ["--out", str(Path(out).resolve()), "--statistics", str(folder / "s.json"), "--moves", str(folder / "m.bin"), "--copies", str(copies)]
        for k, (tris, percent) in enumerate(zones):
            mesh.write(folder / f"zone_{k}.stl", tris)
            words += ["--zone", str(folder / f"zone_{k}.stl"), "--zone-infill", str(percent)]
        ran = subprocess.run([*words, *map(str, parts)], capture_output=True, text=True, encoding="utf-8", errors="replace")
        try:
            answer = json.loads(ran.stdout.strip().splitlines()[-1])
        except (IndexError, ValueError):
            raise Refused(f"The slicing engine stopped (code {ran.returncode}). {ran.stderr.strip()[-300:]}") from None
        if not answer.get("ok"):
            raise Refused(answer.get("error", "The slicing engine refused this part."))
        if zones and int(answer.get("zones", 0)) != len(zones):
            raise Refused("This slicing engine is too old for --strong and --zone. Fetch the new one with: sprue engine")
        moves = np.fromfile(folder / "m.bin", "<f4").reshape(-1, 10)
        return answer, json.loads((folder / "s.json").read_text("utf-8")), moves


def supports(process):
    """Settings for supports that cost little and come off well. Measurements and paper: METHOD.md 2.4."""
    gap = float(process.get("support_top_z_distance") or 0)
    # Without a gap the support melts into the part (Boaventura 2025); a few makers ship that for a second plastic that dissolves.
    return {"support_type": "normal(auto)", "support_style": "snug"} | ({} if gap >= 0.1 else {"support_top_z_distance": 0.2})


def strong(tris, boxes, turn, process):
    """Boxes of the part that get more infill: (their triangles, percent inside, percent elsewhere).

    Twice the infill and never more than half full: in the 80 brackets broken by Noor, "Stress-Guided Localized Infill Variation for Improving
    the Mechanical Efficiency of FDM-Printed L-Bracket Structures" (Polymers 2026, doi 10.3390/polym18192321), 30 % where the stress is high in a bracket of 15 % carried 53 % more, and 70 % did worse."""
    usual = float(str(process.get("sparse_infill_density", "15%")).rstrip("%"))
    if usual >= 50:
        raise Refused(f"The part is {usual:g} % full already. --strong doubles the infill up to 50 %.")
    zone = np.concatenate([mesh.box(np.minimum(*ends), np.maximum(*ends)) for ends in boxes]) @ turn.T
    if (zone.min((0, 1)) > tris.max((0, 1))).any() or (zone.max((0, 1)) < tris.min((0, 1))).any():
        raise Refused("The box for --strong lies outside the part.")
    return zone, min(2 * usual, 50.0), usual


def skin(presets):
    """How thick the walls round the infill are, in mm."""
    first = lambda kind, key: str(_names(presets[kind].get(key) or "0")[0]).split(",")[0]
    nozzle = float(first("machine", "nozzle_diameter")) or 0.4
    wide = lambda key: float(first("process", key).rstrip("%")) * (nozzle / 100 if first("process", key).endswith("%") else 1)
    usual = wide("line_width") or 1.125 * nozzle
    return (wide("outer_wall_line_width") or usual) + max(0, int(first("process", "wall_loops")) - 1) * (wide("inner_wall_line_width") or usual)


def wave(text, presets, answer, told, moves):
    """Prints the level overhangs in the air: (text, facts, moves), with the answer and the statistics of the engine brought up to date."""
    first = lambda kind, key, usual: float(_names(presets[kind].get(key) or usual)[0].split(",")[0])
    nozzle, thread = first("machine", "nozzle_diameter", "0.4"), np.pi / 4 * first("filament", "filament_diameter", "1.75") ** 2 / first("filament", "filament_flow_ratio", "1")
    kind = _names(presets["filament"].get("filament_type"))[0]
    new, facts, left, changed = waves.write(text, nozzle, thread, first("machine", "retraction_length", "0.8"), kind)
    if changed and not left:  # the engine did not know that the waves hold these
        answer["warnings"] = [w for w in answer["warnings"] if "floating" not in w]
    if left:
        answer["warnings"].append(f"{len(left)} overhangs hang on nothing beside them, the first at {left[0][0]:g} mm and {max(a for _, a in left):.0f} mm2 the largest. They need supports.")
    if not changed:
        return text, facts, moves
    if kind not in waves.HOT:
        answer["warnings"].append(f"Wave overhangs were only proven with PLA, not with {kind}. Print a small test first.")
    facts["touching"] = waves.prove(new, nozzle)
    rows, answer["features"] = waves.moves(new, moves, answer["features"], changed, thread)
    whole = told["summary"]
    whole["time"] = round(whole["time"] + float(rows[:, 6].sum() - moves[:, 6].sum()), 1)
    whole["features"] |= {waves.NAME: {"time": round(facts["length_mm"] / waves.SPEED, 1), "volume": facts["plastic_mm3"]}}
    return new, facts, rows


def check(parts, copies, moves, features):
    """What the finished toolpath weighs up to, beside the part itself."""
    laid = (moves[:, 7] == 10) & (moves[:, 3] > 0)
    names = np.array([features[int(f)] for f in moves[:, 8]])
    laid &= names != "Custom"
    way = np.linalg.norm(np.diff(moves[:, :3], axis=0, prepend=moves[:1, :3]), axis=1)
    w, h = moves[:, 3], moves[:, 4]
    beads = way * np.where(w > h, h * (w - h) + np.pi / 4 * h * h, w * h)
    told = {"part_mm3": round(sum(abs(mesh.volume(t)) for t in parts) * copies, 1), "laid_mm3": round(float(beads[laid].sum()), 1), "printed_height_mm": round(float(moves[laid, 2].max()), 3)}
    tall = max(float(np.ptp(t[..., 2])) for t in parts)
    step = float(np.percentile(h[laid], 99))
    if abs(told["printed_height_mm"] - tall) > step + 0.05:
        raise Refused(f"The print would be {told['printed_height_mm']} mm tall and the part is {tall:.2f} mm. Nothing was released.")
    walls = laid & np.isin(names, ("Outer wall", waves.NAME))
    if len(parts) == copies == 1 and walls.any():
        edge = np.ptp(moves[walls, :2], axis=0) + float(np.median(w[walls]))
        size = np.ptp(parts[0], axis=(0, 1))[:2]
        told["footprint_error_mm"] = round(float(np.abs(edge - size).max()), 3)
        if told["footprint_error_mm"] > 0.6:
            raise Refused(f"The print would be {edge[0]:.2f} x {edge[1]:.2f} mm and the part is {size[0]:.2f} x {size[1]:.2f} mm. Nothing was released.")
    return told
