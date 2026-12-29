# ovmake

Turns a finished part into a program for a machine, checks that program, and shows the whole job as a film before anything moves.

| Job | From | To | How |
|---|---|---|---|
| 3D print | STL | G-code for 1,248 printers | OrcaSlicer's engine and settings, without its window |
| CNC mill or router, 3 axes, one or both sides | STL | G-code for GRBL, or one file with tool changes | OpenCAMLib, raygeo and our own planner |
| Laser cutter | flat STL, SVG or DXF | G-code for GRBL lasers | raygeo, with the width of the cut taken off and copies nested |

Every command prints one JSON object, so a person or an agent can use it. It writes the machine program, a `.json` with what was checked and the sha256 of every file, and a `.glb` film that plays in OpenVertical.

```sh
git clone https://github.com/amugoodbad229/ovmake && cd ovmake
uv sync
uv run ovmake engine                       # once, only for 3D printing
uv run ovmake printers p1s                 # what is my printer called?
uv run ovmake print part.stl --printer "Bambu Lab P1S 0.4 nozzle" --material PLA --out job
uv run ovmake cnc part.stl --material aluminium --both-sides --out job
uv run ovmake laser plate.svg --material plywood --thickness 3 --copies 3 --out job
```

## What is checked before a file is released

- The part is a closed solid and fits the machine.
- The finished G-code is read again and compared with the plan, move by move.
- CNC: how deep the tool would cut into the part, whether a fast move would hit material, and what is left standing.
- Laser: whether the piece that falls out has the shape of the drawing. PVC and other materials that harm people are refused.
- Print: whether height and footprint match the part.

When a check fails, no program is written and the program of an earlier run is removed.

## Before you start a machine

ovmake never starts one. Speeds, feeds and laser power are starting values: watch the film, then try a small piece first. A CNC job assumes the block is clamped and zeroed at its front left top corner.

## Not there yet

Multi-colour printing, 4 and 5 axes, turning, laser photo engraving, and the slicing engine on Macs with an Intel processor.

## Licence

AGPL-3.0, because it uses OrcaSlicer's engine. See [NOTICE.md](NOTICE.md). The engine is built in the open by [this workflow](.github/workflows/release.yml) from the OrcaSlicer version in [engine/ORCA_TAG](engine/ORCA_TAG).
