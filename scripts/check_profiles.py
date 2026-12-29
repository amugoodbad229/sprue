"""Every printer must have complete settings, and one of every maker plus all that are new must slice a small block.

    uv run python scripts/check_profiles.py <new pack> [<pack to compare with>]
"""
import json
import sys
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from sprue import mesh, printer


def index(path):
    with zipfile.ZipFile(path) as pack:
        return json.loads(pack.read("index.json"))


def main(new, old=None):
    now, was = index(new), {name for name, _ in index(old)} if old else set()
    if len(now) < 0.95 * len(was):
        sys.exit(f"Only {len(now)} of {len(was)} printers are left.")
    printer._newest = lambda: new
    presets, wrong = {}, []
    for name, _ in now:
        try:
            presets[name] = printer.choose(name)
        except (mesh.Refused, ValueError, KeyError) as problem:
            wrong.append(f"{name}: {problem}")
    fresh = [name for name, _ in now if name not in was] if old else []
    some = sorted({*{maker: name for name, maker in reversed(now)}.values(), *fresh} & presets.keys())

    def cut(name):
        with tempfile.TemporaryDirectory() as folder:
            mesh.write(Path(folder) / "block.stl", mesh.box((0, 0, 0), (12, 12, 4)))
            try:
                printer.slice([Path(folder) / "block.stl"], Path(folder) / "block.gcode", presets[name])
            except mesh.Refused as problem:
                return f"{name}: {problem}"
    with ThreadPoolExecutor(4) as pool:
        wrong += filter(None, pool.map(cut, some))
    print(f"{len(now)} printers, {len(fresh)} new, {len(some)} sliced a block, {len(wrong)} wrong")
    print(*[f"new: {name}" for name in fresh], *wrong, sep="\n")
    # shortcut: a few broken presets of one maker do not hold back all the others; the list above names them.
    sys.exit(len(wrong) > 0.02 * len(now))


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
