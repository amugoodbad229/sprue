# sprue

An open slicer for 3D printers, CNC mills and laser cutters. It turns a finished part into a program for the machine, checks that program, and shows the whole job as a film before anything moves. A sprue is the channel that feeds a casting.

![Three moments of a print: wings grow out of a post in mid-air, line by line, without supports, and the part is finished on top of them](docs/waves.png)
*An overhang printed in the air with `--waves`: each line hangs on the one before.*

| Job | From | To | How |
|---|---|---|---|
| 3D print | STL | G-code for 1,248 printers | OrcaSlicer's engine and settings, without its window |
| CNC mill or router, 3 axes, from every side a part needs | STL | G-code for GRBL, or one file with tool changes | OpenCAMLib, raygeo and our own planner |
| Laser cutter | flat STL, SVG or DXF | G-code for GRBL lasers | raygeo, with the width of the cut taken off; Dunnock lays the parts on the sheets |

Every command prints one JSON object, so a person or an agent can use it. It writes the machine program, a `.json` with what was checked and the sha256 of every file, and a `.glb` film that plays in OpenVertical.

```sh
git clone https://github.com/amugoodbad229/sprue && cd sprue
uv sync
uv run sprue engine                       # once, only for 3D printing
uv run sprue update                       # now and then: the printers of the newest OrcaSlicer
uv run sprue printers p1s                 # what is my printer called?
uv run sprue setup part.stl --printer "Bambu Lab P1S 0.4 nozzle" --then strong --out job    # look first: turned, on the bed
uv run sprue print part.stl --printer "Bambu Lab P1S 0.4 nozzle" --material PLA --out job
uv run sprue print arm.stl --printer "Bambu Lab A1 mini 0.4 nozzle" --waves --out job
uv run sprue cnc part.stl --material aluminium --every-side --out job
uv run sprue laser plate.svg lid.svg --material plywood --thickness 3 --copies 3 --out job
```

## Look before you slice

![Four copies on the grid of the printer's own bed: as drawn, and the best way up](docs/setup.png)

*Four copies of a part on a Bambu Lab P1S: as drawn, and with `--then best`. The printer keeps the red corner free.*

`sprue setup` puts the part on the bed of the chosen printer, in its true size and shape with a line every 10 mm. `--then strong` finds the way up in which the layers come apart least easily, `--then best` the one that needs the least support, `--scale 150` makes it half as large again, `--then x`, `y` or `z` gives a quarter turn, `--face-down X Y Z` puts a face on the bed, and `--copies` fills it. What would need support is orange, seen from below. The `print_setup.stl` it writes is printed exactly where the preview shows it.

## Mill what a tool really reaches

![A block in four positions: top, front, right side and underside up, each with the tool paths of that side](docs/sides.png)

*`cnc --every-side` on a block with pockets in its top, front and right side. The slab under the part holds it until the last side takes it away.*

## Built from published methods

For each job we read several papers and compared them. [What we read, and why it went in or stayed out](docs/papers.md).

| What | Option | Result | Source |
|---|---|---|---|
| Level overhangs without supports | `print --waves` | 24 % less plastic and 28 % more time than with supports on the authors' demonstrator; lines within 0.014 mm (median) of theirs | [Andersons et al., 2026](https://doi.org/10.1016/j.addlet.2026.100392) |
| Curved tops without steps | `print --smooth-top` | mean error of a dome 109 → 23 µm for 5 % more time | OrcaSlicer's engine; [Inria, 2025](https://hal.science/hal-05466215) |
| Milling from the sides a tool in its holder reaches | `cnc --every-side` | 97.5 % of the surface finished instead of 63 % from above and 81 % from both sides (median of 7 parts) | [Savrasov et al., 2026](https://arxiv.org/abs/2611.22565) |
| The strongest way up | `setup --then strong`, `print --orient-strong` | keeps 89 % of the best possible strength under 162 clamps and loads by chance, 83 % by least support; computed, nothing was broken yet | [Liu et al., 2026](https://www.sciencedirect.com/science/article/pii/S2213846326001604); [Mukras, Omar, 2027](https://www.mdpi.com/2073-4360/19/1/35) |
| Supports that cost less and come off | `print --supports on` | 42 % less plastic and 32 % less time than grid supports, on 20 parts | [Boaventura et al., 2025](docs/papers.md#3d-printing-supports) |
| The way up that needs the least support | `setup --then best`, `print --orient` | 15 to 73 % less support than as delivered, on 7 public shapes | [de Castro, Sacht, 2026](https://doi.org/10.5753/jbcs.2026.8759) |
| More infill where the stress is | `print --strong` | 53 % more load for 13 % more time in the author's 80 broken brackets; not tested by us | [Noor, 2026](https://doi.org/10.3390/polym18192321) |
| Zones of infill, each as dense as a stress analysis asks for | `print --zone` | the infill reaches its strength at 3 to 6 times the load of the same plastic spread evenly, on 2 brackets; computed. For the 80 broken brackets the analysis gives 43 to 73 % of the load they broke at | [Bean et al., 2025](https://doi.org/10.1007/s40964-025-01200-7); [Strecs3D](https://github.com/tomohiron907/Strecs3D) |
| Parts packed on a sheet | `laser` | 10 to 100 % more parts on the first sheet than before | [Fornlund, 2026](https://arxiv.org/abs/2612.29492) |
| Feed that follows the cutting force | `cnc`, always on | highest load 1.8 → 1.0 times normal, clearing 15 to 23 % faster | [Zeng et al., 2025](https://doi.org/10.1016/j.cjme.2025.100102) |

Except for the brackets, these numbers are calculated from the finished programs, not measured on a machine. [METHOD.md](METHOD.md) explains every step, the formulas, the limits and what comes next, and `benchmarks/run.py` repeats the measurements.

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
