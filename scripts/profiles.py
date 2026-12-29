"""Packs OrcaSlicer's printer presets. A robot does it every day (docs/UPDATES.md); by hand only when engine/ORCA_TAG changes.

    uv run python scripts/profiles.py <OrcaSlicer checkout>/resources/profiles <its tag> src/sprue/data/profiles.zip
"""
import json
import sys
import zipfile
from pathlib import Path

KINDS = {"machine_list": "machine", "process_list": "process", "filament_list": "filament"}


def main(source, tag, target):
    packs, index = {}, []
    for file in sorted(source.glob("*.json")):
        told = json.loads(file.read_text("utf-8-sig"))
        if not any(kind in told for kind in KINDS):
            continue
        pack = packs[file.stem] = {kind: {} for kind in KINDS.values()}
        for listed, kind in KINDS.items():
            for entry in told.get(listed, []):
                preset = json.loads((source / file.stem / entry["sub_path"]).read_text("utf-8-sig"))
                pack[kind][entry["name"]] = {k: v for k, v in preset.items() if k not in ("type", "from", "setting_id", "description")}
        index += [[name, file.stem] for name, preset in pack["machine"].items() if preset.get("instantiation") == "true"]
    target.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(target, "w", zipfile.ZIP_LZMA) as out:
        for name, content in {"about": {"orca": tag, "format": 1}, "index": index, **packs}.items():
            # The same date every time, so the same presets give the same file.
            out.writestr(zipfile.ZipInfo(f"{name}.json", (2026, 1, 1, 0, 0, 0)), json.dumps(content, ensure_ascii=False, separators=(",", ":")), zipfile.ZIP_LZMA)
    print(f"{len(index)} printers from {len(packs)} makers, {target.stat().st_size / 1e6:.2f} MB")


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3]))
