# How sprue works

This document describes every step from a part to a machine program: what is computed, why, how it is checked, and which published work it comes from. The numbers can be repeated with [`benchmarks/run.py`](benchmarks/run.py). Nothing here has been tried on a physical machine by us yet; where a method was proven on one by its authors, that is said.

## 1. The whole way

```
STL ──> closed? right way out? ──> 3D print:  presets ─> OrcaSlicer engine ─> [waves] ──┐
                                   CNC:       block ─> paths ─> feed by force ──────────┼─> finished file ─> read again ─> checks ─> release + film
                                   laser:     outlines ─> width of the cut ─> nesting ──┘
```

Three rules hold everywhere.

1. **The file is checked, not the plan.** The finished program is read back from its text and compared with what was meant, so a mistake in writing it is found too.
2. **A failed check leaves nothing to run.** No program is written, and the one of an earlier run is deleted.
3. **sprue never starts a machine.** It ends with a file, its sha256 and a film. A person starts the job.

| File | What it does |
|---|---|
| `mesh.py`, `shapes.py` | Triangles, sections, flat outlines: grow, cut, join |
| `printer.py`, `engine/` | Finds the settings of a printer and runs the engine |
| `setup.py` | The part on the bed, before slicing |
| `waves.py` | Overhangs in the air |
| `mill.py`, `feeds.py` | Tool paths and feeds for the mill |
| `laser.py` | Laser cutting and nesting |
| `gcode.py` | Writes programs and reads them back |
| `check.py`, `stock.py` | Runs a program on a block of material in the computer |
| `replay.py`, `scene.py` | The film |

## 2. 3D printing

The slicing itself is OrcaSlicer's `libslic3r`, built without its window (`engine/`). The presets of 1,248 printers are packed into `data/profiles.zip`; a printer's machine, process and filament presets are flattened with everything they inherit and handed to the engine. Slicing is done well by that engine, and we did not write it again.

After slicing, height and footprint of the laid lines are compared with the part.

### 2.1 Wave overhangs (`--waves`)

> J. C. Andersons, I. Sanchez, T. Vaneker, *Wave-inspired path-planning strategy for support-free horizontal overhangs in FDM*, Additive Manufacturing Letters 18 (2026) 100392. [doi:10.1016/j.addlet.2026.100392](https://doi.org/10.1016/j.addlet.2026.100392). Open data: [doi:10.17632/xhw8xkjyc2](https://doi.org/10.17632/xhw8xkjyc2).

A level overhang normally needs supports, because a line laid in the air falls. A line laid slowly against the *side* of a line that is already solid does not. The waves start at the edge of the layer below and move outwards, each hanging on the one before.

**Finding the overhang.** The outline of every layer is taken from its outer walls. The overhang is this layer's outline minus the one below. Three things are left to the engine:
- parts narrower than 1.2 mm, which its own slow walls handle;
- bridges, recognised because at least 80 % of the engine's bridge lines rest at both ends;
- pieces with nothing beside them to start from. sprue says so and asks for supports.

**The waves.** With the filled area $A_n$, the outline of the layer moved inwards $B$ and the wavelength $\lambda$,

$$A_{n+1} = (A_n \oplus \lambda) \cap B, \qquad \text{wave}_{n+1} = \partial A_{n+1} \setminus (\partial B \cup A_n)$$

where $\oplus\,\lambda$ moves every edge outwards by $\lambda$ with round corners. This is Huygens' principle, and it is why the waves bend round corners and through narrow necks by themselves. A last line runs along the free edge.

**Settings, all from the paper:** $\lambda$ = 0.35 mm for a 0.4 mm nozzle, bead cross-section 0.147 mm², 2 mm/s, full fan, 200 °C for PLA, 1 mm of filament pulled back between waves.

**Changing the file.** The engine's lines are cut exactly at the edge of the overhang, with the plastic shared out by length. The waves follow at the end of the layer. Then temperature, fan, speed and position are put back to what the engine expects.

**What we added to the published method.**
- Where the last wave ends too far from the line along the edge, that line would hang free. A thin line at half flow goes between them.
- The head moves straight up after a wave. A wipe would drag the soft line down. (Found by the people who bring this method to OrcaSlicer itself: Ednaordinary and ianalexis.)
- The finished file is read again and every 0.2 mm of every wave is tested: does it touch something that was laid before? Under 98 %, the job is refused.

**Measured** against the G-code the authors printed:

| Their test shape | Our lines / theirs | Distance of their lines from ours, median | 95 % of the length within |
|---|---|---|---|
| easy | 26 / 26 | 0.003 mm | 0.040 mm |
| medium | 53 / 53 | 0.005 mm | 0.012 mm |
| hard | 121 / 123 | 0.014 mm | 0.133 mm |

On their demonstrator part, printed on a Bambu Lab A1 mini with sprue's settings, waves need 24 % less plastic than the engine's supports and 28 % more time (calculated, not printed). 99.4 % of the wave length touches earlier material.

**Limits.** The authors proved it with PLA on one printer. They report curling at the edges, and did not test strength. Try a small piece first.

### 2.2 Smooth tops (`--smooth-top`)

A gently curved top turns into steps, one for every layer. The engine can lift and lower the nozzle inside a layer so that the last lines follow the surface. It calls this Z anti-aliasing; sprue makes it one option and measures it.

On a dome of 100 mm radius the mean error of the surface falls from 109 µm to 23 µm for 5 % more time.

> The idea is from Song et al., *Anti-aliasing for fused filament deposition* (2017), a historical baseline. The current state is described in *Double QuickCurve: revisiting 3-axis non-planar 3D printing*, Eurographics 2025, [hal-05466215](https://hal.science/hal-05466215).

### 2.3 Before slicing (`sprue setup`)

**The bed.** Outline, height and the rectangle the printer keeps free come from the preset of the printer. The outline is a rectangle for most and a polygon for round beds. The grid has a line every 10 mm, a stronger one every 50 mm.

**The best way up.** Every flat face, the 80 largest at most, is tried as the foot. For each, the area steeper than the preset's support angle is multiplied by its height above the bed, which is the room the supports would fill. The way with the least wins; between ways that differ by less than 5 % of the part's volume, the larger foot wins. Ways with a foot under 5 % of the largest one are left out.

Supports are counted down to the bed, also where the part itself is in between, so a part with a deep hollow can be judged worse than it is. The result is a proposal: `--then x`, `y`, `z` and `--face-down` change it.

> Trying every flat face is the idea of Schranz's *Tweaker* (2016), a historical baseline. Its fitted weights are left out.

**Copies.** They stand in rows, 5 mm apart, in the arrangement that fills the bed most evenly. All of them are written as one STL. The engine centres one object on the bed, so the print lies where the preview shows it: within 0.01 mm on a Prusa MK4S and an Anycubic Predator. On the Bambu Lab P1S the program is 2 mm off in Y, which is the nozzle offset in Bambu's own preset.

## 3. CNC milling

Three axes, from one side or both. The part stands in a block; zero is the front left corner on its top.

**Order of work**
1. *Clear the bulk* with a flat tool. At every depth the cut starts where material is already gone and grows outwards by 0.3 tool diameters at a time, using the same operation as the waves above. A closed pocket is entered on a 3° spiral.
2. *Walls*, step by step from the top. This also empties slots that were too narrow for the large tool.
3. *Level floors*, exactly at their height.
4. *Round holes* with a drill, in steps of one diameter.
5. *Curved faces* with a ball tool in parallel lines. Their distance follows from the ridge that may stay: $2\sqrt{2rh - h^2}$. [OpenCAMLib](https://github.com/aewallin/opencamlib) computes how low the ball can go at every point, and every step that is not straight on the part is halved until it is within 0.005 mm.

### 3.1 Feed by force

> Zeng et al., *Optimization method of milling feed rate for complex tool path trajectories based on a constant cutting force prediction model*, Chinese Journal of Mechanical Engineering (2025) 100102. [doi:10.1016/j.cjme.2025.100102](https://doi.org/10.1016/j.cjme.2025.100102)

A fixed feed is a guess for the worst place. In a corner the tool is overloaded, along a straight edge it loses time.

The block is a grid of heights. The tool eats it away in steps of at most half its radius, which gives the depth $a_p$ and the width $a_e$ of every bite. The force follows

$$F = C \, a_p \, a_e^{0.771} \, f^{0.602}$$

The two powers are fitted to the 36 forces the authors measured (table 1). Tested on points left out of the fit, the mean error is 5 % and the largest 13 %. The feed that keeps the force of a normal bite is then

$$f = f_0 \left( \frac{a_p \, a_e^{0.771}}{a_{p,0} \, a_{e,0}^{0.771}} \right)^{-1/0.602}$$

$C$ drops out, so the tool and the material only have to be known through their normal feed $f_0$. The feed stays between 0.25 and 1.5 times $f_0$ and under the machine's own limit, slows down *before* a wide bite, and never rises above $f_0$ in finishing cuts, because a faster cut leaves a rougher wall.

**Measured** (calculated load, 1 = the bite the feed is meant for):

| Part | Highest load while clearing | Clearing time |
|---|---|---|
| Round pocket, 40 × 30 × 12 mm | 1.68 → 1.00 | 14.6 → 11.2 min |
| Housing | 1.82 → 1.00 | 65.2 → 55.5 min |

This check also found a weakness in our own order of work: finishing floors before walls sent the small tool into full slots at 7 times its normal load. Walls now come first, and that load is 1.0.

**Limits.** The forces were measured on aluminium with cuts up to 1.2 mm wide on a 10 mm tool. Wider cuts and other materials use the same powers without proof. Machine acceleration, which the paper also treats, is left to the controller.

### 3.2 Checks

The program is read back and run on the grid. A job is refused when the tool would cut deeper into the part than the tolerance (0.05 mm), or when a fast move would meet material. Reported besides: what is left standing, and recesses no tool can reach from above.

## 4. Laser cutting

Outlines from SVG, DXF or a flat STL are moved outwards by half the width of the cut, inner ones first. Copies are nested on the sheet by [raygeo](https://pypi.org/project/raygeo/). The check rebuilds the piece that falls out and compares it with the drawing; more than 0.05 mm away is refused. So are PVC and other materials that give off harmful fumes.

## 5. The film

Every job is written as one GLB file: the part, every kind of path as its own piece, the block while it is cut, and the moving tool, all on the machine's own clock. OpenVertical plays it, and any glTF viewer can open it.

## 6. Next

In the order we expect to do it. Ideas and pull requests are welcome.

- **Paths along the stress.** Lines that follow the load make a part stiffer for the same weight: about 10 % in Guidetti, Balta, Lygeros, *Swarm-Based Trajectory Generation and Optimization for Stress-Aligned 3D Printing*, IEEE Access (2025). OpenVertical already computes the stress.
- **The best way to clamp a part**, found by testing directions instead of asking.
- **More colours and materials.**
- **4 and 5 axes.**
- **Metal printing.** Machines that weld wire or melt powder are getting cheaper. Paths along walls, overhangs that carry themselves and feed control carry over; heat does not. It needs a model of how a part warms up and warps, and a machine to test on. That is future work, and nothing in sprue should be used for it today.

## 7. How to add a method

1. Choose published work with numbers in it, and say where it was proven.
2. Put it in a file of its own, with the paper and its DOI at the top and the settings with their origin.
3. Compare it with the authors' numbers in `benchmarks/run.py`.
4. Add a test, and a check of the finished file that refuses the job when the method fails.
5. Describe it here, with its limits.
