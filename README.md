# sprue

An open slicer for 3D printers, CNC mills and laser cutters. It turns a finished part into a program for the machine, checks that program, and shows the whole job as a film before anything moves. A sprue is the channel that feeds a casting.

![Three moments of a print: wings grow out of a post in mid-air, line by line, without supports, and the part is finished on top of them](docs/waves.png)
*An overhang printed in the air with `--waves`: each line hangs on the one before.*

| Job | From | To | How |
|---|---|---|---|
| 3D print | STL | G-code for 1,248 printers | OrcaSlicer's engine and settings, without its window |
| CNC mill or router, 3 axes, one or both sides | STL | G-code for GRBL, or one file with tool changes | OpenCAMLib, raygeo and our own planner |
| Laser cutter | flat STL, SVG or DXF | G-code for GRBL lasers | raygeo, with the width of the cut taken off and copies nested |

Every command prints one JSON object, so a person or an agent can use it. It writes the machine program, a `.json` with what was checked and the sha256 of every file, and a `.glb` film that plays in OpenVertical.

```sh
git clone https://github.com/amugoodbad229/sprue && cd sprue
uv sync
uv run sprue engine                       # once, only for 3D printing
uv run sprue printers p1s                 # what is my printer called?
uv run sprue print part.stl --printer "Bambu Lab P1S 0.4 nozzle" --material PLA --out job
uv run sprue print arm.stl --printer "Bambu Lab A1 mini 0.4 nozzle" --waves --out job
uv run sprue cnc part.stl --material aluminium --both-sides --out job
uv run sprue laser plate.svg --material plywood --thickness 3 --copies 3 --out job
```

## Built from published methods

| What | Option | Result | Source |
|---|---|---|---|
| Level overhangs without supports | `print --waves` | 24 % less plastic and 28 % more time than with supports on the authors' demonstrator; lines within 0.014 mm (median) of theirs | [Andersons et al., 2026](https://doi.org/10.1016/j.addlet.2026.100392) |
| Curved tops without steps | `print --smooth-top` | mean error of a dome 109 → 23 µm for 5 % more time | OrcaSlicer's engine; [Inria, 2025](https://hal.science/hal-05466215) |
| Feed that follows the cutting force | `cnc`, always on | highest load 1.8 → 1.0 times normal, clearing 15 to 23 % faster | [Zeng et al., 2025](https://doi.org/10.1016/j.cjme.2025.100102) |

These numbers are calculated from the finished programs, not measured on a machine. [METHOD.md](METHOD.md) explains every step, the formulas, the limits and what comes next, and `benchmarks/run.py` repeats the measurements.

## What is checked before a file is released

- The part is a closed solid and fits the machine.
- The finished G-code is read again and compared with the plan, move by move.
- CNC: how deep the tool would cut into the part, whether a fast move would hit material, and what is left standing.
- Laser: whether the piece that falls out has the shape of the drawing. PVC and other materials that harm people are refused.
- Print: whether height and footprint match the part, and whether every line of a wave touches something laid before it.

When a check fails, no program is written and the program of an earlier run is removed.

## Before you start a machine

sprue never starts one. Speeds, feeds and laser power are starting values: watch the film, then try a small piece first. A CNC job assumes the block is clamped and zeroed at its front left top corner.

## Not there yet

Multi-colour printing, 4 and 5 axes, turning, laser photo engraving, and the slicing engine on Macs with an Intel processor. Metal printing is on the [list for later](METHOD.md#6-next).

Know a paper that belongs in here? [How to add a method](METHOD.md#7-how-to-add-a-method).

## Licence

AGPL-3.0, because it uses OrcaSlicer's engine. See [NOTICE.md](NOTICE.md). The engine is built in the open by [this workflow](.github/workflows/release.yml) from the OrcaSlicer version in [engine/ORCA_TAG](engine/ORCA_TAG).
