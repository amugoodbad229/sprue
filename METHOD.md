# How sprue works

This document describes every step from a part to a machine program: what is computed, why, how it is checked, and which published work it comes from. What we read and why a method went in or stayed out is in [docs/papers.md](docs/papers.md). The numbers can be repeated with [`benchmarks/run.py`](benchmarks/run.py). Nothing here has been tried on a physical machine by us yet; where a method was proven on one by its authors, that is said.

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
| `strong.py` | In which position a part is strongest |
| `waves.py` | Overhangs in the air |
| `mill.py`, `feeds.py` | Tool paths and feeds for the mill |
| `sides.py` | From which sides a part is milled |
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

**The best way up** (also `print --orient`).

> C. E. L. de Castro, A. Sacht, *Normal-field-based global orientation for support reduction in 3D printing*, Journal of the Brazilian Computer Society 32:1 (2026). [doi:10.5753/jbcs.2026.8759](https://doi.org/10.5753/jbcs.2026.8759)

Every face $f$ with area $A_f$, normal $n_f$ and middle $b_f$ counts with how level it is and how high it lies over the lowest point of the part, for the direction $d$ that looks up:

$$E(d) = \sum_f A_f \, (n_f \cdot d)^2 \left( b_f \cdot d - \min_v v \cdot d \right)$$

Without the minimum this is a cubic form of $d$. We add the faces up once into its coefficients and can then ask for any number of directions: 2,000 spread over the ball, then on from the best one in ever smaller steps. A part of 266,000 triangles takes 5 s.

*What we added.* The authors tested organic shapes. A machine part should stand on a flat face, so the 80 largest flat faces are asked too, and the largest one within 10 % of the least wins. Only when there is none does the part stand free.

*Measured* with sprue's own engine, Prusa MK4S, PLA, on the authors' meshes at 60 mm:

| | arm | bunny | camel | cow | knight | max | horse |
|---|---|---|---|---|---|---|---|
| Support as delivered, cm³ | 0.57 | 5.62 | 2.49 | 1.75 | 1.62 | 2.37 | 1.63 |
| Best way up, cm³ | 0.19 | 2.68 | 1.72 | 0.60 | 1.38 | 0.63 | 0.60 |

Against our earlier rule, which only tried flat faces, that is 31 % less in the median. On 13 mechanical parts it was never worse in support; one flange saves 58 % of its support but takes 7 min longer.

**The strongest way up** (`--then strong`, also `print --orient-strong`).

Layers hold on to each other about half as well as the plastic holds inside a layer (Mukras and Omar 2027). So a part breaks between layers first, and a hook that is printed standing breaks where one that lies down does not. Liu, Shan and Mao (2026) compute the stress for a known load and lay the layers along the main pull. We rarely know the load, so we ask for all of them:

1. The part is cut into about 1,500 equal blocks. Each has 8 corners and three extra modes so that it can bend.
2. 15 loads act on it, none of which moves it as a whole: 3 that stretch, 3 that shear, 6 that bend, 3 that twist. All have the same size. One solver finds all 15 answers together.
3. At every point, and for a direction $d$ that looks up, the stress $\sigma$ pulls on the layers with $n = \max(0, d \cdot \sigma d)$ and shifts them with $\tau = |\sigma d - (d \cdot \sigma d)\, d|$. Pressed layers do not come apart. The point is loaded to $\max(\sigma_1, \sqrt{n^2 + \tau^2} / 0.5)$, with $\sigma_1$ the highest pull in any direction.
4. The highest of these decides (as a mean of the 10th power, so that one odd point does not). Compared with a part without layers, that is the **share of its strength the part keeps**, `strength_percent`: 100 is as good as solid plastic, 50 is the worst.

The part stands on one of its large flat faces, in a position the printer has room for. Among those within a twentieth of the best, the one that needs the least support wins.

*Checked:* bending stress in a beam within 7 % of the textbook for 800 to 4,000 blocks. *Measured* with `scripts/strength.py`, which clamps and pushes parts and computes the strength for that very load. 100 is the best any flat face gives:

| | 8 parts as they are used (hook, bracket, lever, …) | 162 loads by chance on 27 parts |
|---|---|---|
| Any way up | | 83 |
| Least support | 74 | 83 |
| **Strongest** | **89** | **89** |
| Best one could choose for all loads | | 93 |

So it helps most for hooks and brackets, and little for lumps. All of this is computed, nothing was broken yet. It cannot know the load: a box whose wall is pushed outwards, or a handle, may want another position. If you know where the part is pulled, lay the layers along that.

Every result is a proposal. `--then x`, `y`, `z` and `--face-down` change it.

**Copies.** They stand in rows, 5 mm apart, in the arrangement that fills the bed most evenly. All of them are written as one STL. The engine centres one object on the bed, so the print lies where the preview shows it: within 0.01 mm on a Prusa MK4S and an Anycubic Predator. On the Bambu Lab P1S the program is 2 mm off in Y, which is the nozzle offset in Bambu's own preset.

### 2.4 Supports

With `--supports on` they grow only under what hangs too flat, by the angle in the printer's own settings.

> J. Boaventura et al., *Influence of support structures parameters on surface quality in FDM parts*, Matéria (2025). 54 parts of PLA.

What counts for the surface is the gap between support and part: 0.2 mm comes off easily, no gap is bad. The pattern hardly matters. So sprue keeps the gap of the maker (of 763 standard settings, 10 have none; they get 0.2 mm) and chooses the pattern by plastic and time. On 20 parts, in their strongest position, on a Bambu Lab P1S with PLA:

| Supports | Plastic for them | Time for them |
|---|---|---|
| **Snug** (close round the overhang) | **20.9 g** | **54 min** |
| Tree | 24.8 g | 88 min |
| Hybrid tree | 25.7 g | 90 min |
| Grid | 36.0 g | 79 min |

Snug was the fastest or level on every part but one, where it took 6 seconds longer. It is always used, unless `--set support_type=...` says otherwise.

### 2.5 More infill where the stress is (`--strong`)

> Noor, *Stress-Guided Localized Infill Variation for Improving the Mechanical Efficiency of FDM-Printed L-Bracket Structures*, Polymers (2026). [doi:10.3390/polym18192321](https://doi.org/10.3390/polym18192321)

`--strong X Y Z X2 Y2 Z2` names a box in the part, in the coordinates of its file. Inside it the infill is twice as dense, at most 50 %. The box should hold the place of the highest stress; OpenVertical's stress analysis tells where that is. The engine gets the box as a modifier body, as Wade, Beck and MacCurdy do it ([arXiv 2607.25326](https://arxiv.org/abs/2607.25326)).

The author broke 80 brackets of PLA. With 30 % in the stressed 15 % of the volume and 15 % elsewhere they carried 53 % more, for 13 % more printing time. From 30 to 50 % it was 13 % more. Going to 70 % at once did worse, which is why sprue only doubles.

**Limits.** One shape, one plastic, one steady load. A test here checks that the infill doubles inside the box and stays as it was outside; the strength of your part is not checked.

### 2.6 Zones from a stress analysis (`--zone`)

`--zone FILE PERCENT` gives the infill inside a closed STL a density of its own, and may be given again. Where zones overlap the last one counts, so zones that lie inside each other go from the outside in. The files are in the coordinates of the part. `sprue setup` tells how thick the walls round the infill are (`skin_mm`), because an analysis needs that.

Where the zones come from is not the business of a slicer. OpenVertical computes them: you click the faces that are held and pushed, and it finds how dense the infill has to be. The idea is that of [Strecs3D](https://github.com/tomohiron907/Strecs3D) by Tomohiro Taniguchi; the computation is our own:

1. The part is meshed with quadratic tetrahedra. The walls are solid plastic, the rest is gyroid infill.
2. Infill filled to the share d has the stiffness `d − (1 − d)^0.77 · d^1.2` of solid plastic ([Bean, Vel, Lopez-Anido, 2025](https://doi.org/10.1007/s40964-025-01200-7), equation 8) and the strength `d^2.2`. The power is ours: it meets the gyroids that [Netto, Sardinha and Leite](https://www.sciencedirect.com/science/article/pii/S0167663624001431) crushed, 9 to 40 % full, at 0.91 of their strength on average.
3. Where the stress times the safety is above that strength the infill gets denser, elsewhere thinner, 10 to 80 %. As this moves the load, the stress is computed again, until 95 % of the infill changes by less than 3 %. The density is evened out over a good half of a tetrahedron, so no edge of the mesh shows in the zones.
4. The densities are split into at most four zones, so that they take the least plastic and no place gets less than it needs. A zone more has to save 1 % of the plastic: [Ebrahimi, 2026](https://doi.org/10.1016/j.rineng.2026.111584) found nothing gained by going from five to seven, and stress jumps where zones meet.

**Checked.** Walled beams bend within 2 % of the textbook. For the ten kinds of brackets of 2.5, the load at which the computed walls reach their strength is 42 to 71 % of the load at which the real ones broke. So the number is on the safe side, and it is not a prediction of when a part breaks. The infill reaches its strength long before that (at 13 to 59 %), and the bracket still holds.

**Limits.** Steady loads, plastic that bends back, layers that hold half as well as the plastic itself. No heat, no knocks, no fatigue.

## 3. CNC milling

Three axes, from one side, from both, or from every side the part needs. The part stands in a block; zero is the front left corner on its top.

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

The program is read back and run on the grid. A job is refused when the tool would cut deeper into the part than the tolerance (0.05 mm), or when a fast move would meet material. Reported besides: what is left standing, how far every tool has to stick out of its holder, and recesses no tool can reach.

### 3.3 Every side a part needs (`--every-side`)

> Savrasov et al., *MillBill: A Machining Agent with Geometric Feedback* (2026), section 3.2. [arXiv 2611.22565](https://arxiv.org/abs/2611.22565)

A pocket in the side of a part is out of reach from above, and turning the part over does not help. What counts is not what can be *seen* from a side but what a tool **in its holder** can *reach*.

**Choosing the sides.** The space around the part is cut into small cubes. From each of the six directions sprue computes how low the clearing and the finishing tool get at every point, with the width of the tool and a holder of 34 mm (a common ER20 collet nut) that stays off the part. Mills stick out 5 times their diameter and drills 10 times. Round holes count as reached by a drill. The best side goes first. After it and the underside, the side that reaches most of the rest is added, until nothing more is gained.

**Order and clamping.** The part grows out of a slab of the block (`--base`, 6 mm). First the top. Then the sides that are needed: the slab holds the part and is its zero corner. Last the underside, which takes the slab away.

**Only what is left.** Each side is planned on the material the sides before it left, read from their simulation. Paths through air are dropped, and so are walls that are finished already. Where the holder of the small tool would touch the part, the large one, which sticks out further, finishes the wall.

**Measured:** the share of the surface with less than 0.1 mm left on it, tested against every move of the finished programs. The first two columns assume tools of any length.

| Part | From above | Both sides | Every side needed | Sides | Machine time, both → every |
|---|---|---|---|---|---|
| Bearing block | 50.9 % | 64.6 % | 97.4 % | 3 | 102 → 84 min |
| Block, drilled crosswise | 63.4 % | 80.5 % | 99.1 % | 4 | 60 → 49 min |
| Block with side pockets | 61.0 % | 80.8 % | 97.5 % | 4 | 74 → 60 min |
| L bracket | 76.0 % | 97.5 % | 98.2 % | 5 | 136 → 121 min |
| Clevis | 76.5 % | 87.3 % | 96.8 % | 4 | 74 → 57 min |
| T-slot block | 62.0 % | 80.0 % | 90.4 % | 4 | 50 → 42 min |
| Coat hook | 84.3 % | 97.3 % | 97.6 % | 3 | 503 → 332 min |

What is missing are sharp inner corners, which a round tool cannot make, and in the T-slot block the undercuts, which need a T-slot cutter; sprue says so. The authors report 66.4 % from above and 97.0 % with chosen sides on 100 other parts, which are not published.

**What we added to the published method:** the width of the tool, drills, the slab with its order of clamping, and the longer tool for deep walls.

**Limits.** Whether the clamp holds is not checked: the forces on a part that stands on 6 mm of material are for the person at the machine to judge. A deep hole is drilled from one end only.

## 4. Laser cutting

Outlines from SVG, DXF or a flat STL are moved outwards by half the width of the cut, inner ones first. Within a part the cuts inside come before the ones around them, so nothing is cut that has already fallen out. The check rebuilds the piece that falls out and compares it with the drawing; more than 0.05 mm away is refused. So are PVC and other materials that give off harmful fumes.

**Parts on a sheet.**

> E. Fornlund, *Dunnock, an open-source nesting engine for sheet metal* (2026). [arXiv 2612.29492](https://arxiv.org/abs/2612.29492)

Several drawings and any number of copies share the sheets; what does not fit goes on a further one, with a program of its own. Small parts may lie in the holes of large ones. Dunnock places them, and sprue tests every pair for overlap afterwards.

*Measured* on a sheet of 300 × 200 mm, copies on the first sheet, against the nesting sprue had before:

| L bracket 60 × 60 × 15 | triangle 50 × 40 | T 50 × 50 × 12 | disc 30 |
|---|---|---|---|
| 15 → 25 | 24 → 48 | 16 → 32 | 50 → 55 |

## 5. The film

Every job is written as one GLB file: the part, every kind of path as its own piece, the block while it is cut, and the moving tool, all on the machine's own clock. OpenVertical plays it, and any glTF viewer can open it.

## 6. Next

In the order we expect to do it. Ideas and pull requests are welcome.

- **Paths along the stress.** Lines that follow the load make a part stiffer for the same weight: about 10 % in Guidetti, Balta, Lygeros, *Swarm-Based Trajectory Generation and Optimization for Stress-Aligned 3D Printing*, IEEE Access (2025). OpenVertical already computes the stress.
- **Clamping**: whether the clamp holds against the cutting forces, which are known already.
- **More colours and materials.**
- **4 and 5 axes.**
- **Metal printing.** Machines that weld wire or melt powder are getting cheaper. Paths along walls, overhangs that carry themselves and feed control carry over; heat does not. It needs a model of how a part warms up and warps, and a machine to test on. That is future work, and nothing in sprue should be used for it today.

## 7. How to add a method

1. Read several papers on the same task from beginning to end, compare them, and write down in [docs/papers.md](docs/papers.md) what goes in, what stays out and why. Choose work with numbers in it, and say where it was proven.
2. Put it in a file of its own, with the paper and its DOI at the top and the settings with their origin.
3. Compare it with the authors' numbers in `benchmarks/run.py`.
4. Add a test, and a check of the finished file that refuses the job when the method fails.
5. Describe it here, with its limits.
