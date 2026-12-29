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

from . import mesh
from .mesh import Refused

LIBRARY = "OrcaFilamentLibrary"  # filaments every maker builds on
PLATES = ["", "Cool Plate", "Engineering Plate", "High Temp Plate", "Textured PEI Plate", "Textured Cool Plate", "Supertack Plate"]  # numbered like this in some presets
QUALITY = {"draft": 0.28, "normal": 0.20, "fine": 0.12}  # layer height for a 0.4 mm nozzle


@functools.cache
def _pack(name):
    with resources.files(__package__).joinpath("data/profiles.zip").open("rb") as file, zipfile.ZipFile(file) as pack:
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


def choose(printer, material="PLA", quality="normal", plate=None):
    """(machine, process, filament) presets for a printer by name, each complete."""
    found = next(((n, m) for n, m in _pack("index") if n.lower() == printer.lower()), None)
    if not found:
        near = printers(printer)
        found = next(((n, m) for n, m in _pack("index") if n in near and re.search(r"\b0\.4\b", n)), None) if near else None
        if not found or len({re.sub(r"\s*\(?\d\.\d+.*", "", n) for n in near}) > 1:
            raise Refused(f"No printer is called {printer!r}." + (f" Did you mean one of: {', '.join(near[:12])}?" if near else " Ask for the list with: ovmake printers <words>"))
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
    return {k: {**v, "name": n} for k, n, v in (("machine", name, machine), ("process", process, {**processes[process], "curr_bed_type": plate or _plate(machine)}), ("filament", filament, filaments[filament]))}


def engine():
    """Where ovslice is: OVSLICE names it, or it lies in the engine folder next to this package or on the path."""
    from shutil import which
    exe = "ovslice.exe" if sys.platform == "win32" else "ovslice"
    places = [os.environ.get("OVSLICE"), Path(__file__).parents[2] / "ovslice" / exe, which("ovslice")]
    found = next((Path(p) for p in places if p and Path(p).is_file()), None)
    if not found:
        raise Refused("The slicing engine is not here yet. Fetch it with: ovmake engine")
    return found


def bed(machine):
    """(width, depth, height) that can be printed on."""
    corners = np.array([list(map(float, p.split("x"))) for p in ",".join(_names(machine.get("printable_area"))).split(",")])
    return (*np.ptp(corners, axis=0).tolist(), float(machine.get("printable_height", 0) or 0))


def fits(tris, machine):
    size, room = np.ptp(tris, axis=(0, 1)), bed(machine)
    if size[2] > room[2] > 0 or min(size[:2]) > min(room[:2]) or max(size[:2]) > max(room[:2]):
        raise Refused(f"The part is {size[0]:.0f} x {size[1]:.0f} x {size[2]:.0f} mm and the printer has room for {room[0]:.0f} x {room[1]:.0f} x {room[2]:.0f} mm.")


def slice(parts, out, presets, copies=1, orient=False, supports=None, changes=None):
    """Runs the engine: (its answer, statistics, moves, names of the features)."""
    tool = engine()
    presets = {k: dict(v) for k, v in presets.items()}
    if supports is not None:
        presets["process"]["enable_support"] = "1" if supports else "0"
    for key, value in (changes or {}).items():
        presets["process"][key] = str(value)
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
        ran = subprocess.run([*words, *(["--orient"] if orient else []), *map(str, parts)], capture_output=True, text=True, encoding="utf-8", errors="replace")
        try:
            answer = json.loads(ran.stdout.strip().splitlines()[-1])
        except (IndexError, ValueError):
            raise Refused(f"The slicing engine stopped (code {ran.returncode}). {ran.stderr.strip()[-300:]}") from None
        if not answer.get("ok"):
            raise Refused(answer.get("error", "The slicing engine refused this part."))
        moves = np.fromfile(folder / "m.bin", "<f4").reshape(-1, 10)
        return answer, json.loads((folder / "s.json").read_text("utf-8")), moves


def check(parts, copies, moves, features, oriented=False):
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
    if not oriented and abs(told["printed_height_mm"] - tall) > step + 0.05:
        raise Refused(f"The print would be {told['printed_height_mm']} mm tall and the part is {tall:.2f} mm. Nothing was released.")
    walls = laid & (names == "Outer wall")
    if len(parts) == copies == 1 and not oriented and walls.any():
        edge = np.ptp(moves[walls, :2], axis=0) + float(np.median(w[walls]))
        size = np.ptp(parts[0], axis=(0, 1))[:2]
        told["footprint_error_mm"] = round(float(np.abs(edge - size).max()), 3)
        if told["footprint_error_mm"] > 0.6:
            raise Refused(f"The print would be {edge[0]:.2f} x {edge[1]:.2f} mm and the part is {size[0]:.2f} x {size[1]:.2f} mm. Nothing was released.")
    return told
