# What we read, and what we decided

sprue grows by building in published methods. This page lists the papers we read **from beginning to end** for each job, what they prove, and why a method went in or stayed out. "Proven" says how: *machine* means real parts were made and measured, *computed* means the authors compared programs or simulations.

The rule: a method goes in when its numbers hold up against others on the same task, when they are about something sprue does, and when we could repeat the gain with sprue itself.

## 3D printing: which way up

| Paper | What it shows | Proven | Decision |
|---|---|---|---|
| de Castro, Sacht, *Normal-field-based global orientation for support reduction in 3D printing*, J. Brazilian Computer Society 32:1 (2026), [10.5753/jbcs.2026.8759](https://doi.org/10.5753/jbcs.2026.8759) | On 9 shapes, against the way they were delivered: 41.9 % less support, 19.3 % less filament, 14.5 % less time. As good as computing the true support volume, and 17 to 177 times faster | computed, with PrusaSlicer | **In** (`setup --then best`, `print --orient`). Only organic shapes were tested, so we added a rule for flat faces and measured 13 mechanical parts too |

## 3D printing: strength

| Paper | What it shows | Proven | Decision |
|---|---|---|---|
| Noor, *Stress-Guided Localized Infill Variation for Improving the Mechanical Efficiency of FDM-Printed L-Bracket Structures*, Polymers (2026), [10.3390/polym18192321](https://doi.org/10.3390/polym18192321) | 30 % infill where the stress is high in a bracket of 15 %: 53 % more load for 13 % more time. 30 → 50 %: 13 % more load for 21 % more time. 15 → 70 %: only 10 % | machine: 80 PLA brackets broken, 8 of each kind | **In** (`print --strong`), with twice the infill and never over 50 %, because the large steps did worse. One shape, one plastic, one steady load |
| Wade, Beck, MacCurdy, *Functionally Grading the Slicing Process by Compiling Design Intent into Slicer Projects* (2026), [arXiv 2607.25326](https://arxiv.org/abs/2607.25326) | Regions with settings of their own can be handed to Prusa- and OrcaSlicer as modifier bodies | feasibility, no strength test | **In**, as the way `--strong` reaches the engine |
| Zois, Antoniou, *OptiFill* (2026), [engrXiv 9193](https://engrxiv.org/preprint/view/9193) | A workflow from stress analysis to local infill | computed | Same idea as Noor; its up to 70 % infill is not used, see above |
| Dick, *Evaluation of a Novel Method for Fused Deposition Modeling Wall Construction*, thesis, University of Wisconsin-Stout (2025) | Walls laid like bricks. ABS pulled upright became 6.1 MPa (sideways offset) and 12.3 MPa (upward offset) weaker | machine | **Out.** Often recommended as stronger; this test shows the opposite |
| Chandra, Mahato, Sharma, *Intent-Driven Strength Optimization of FDM Printed Parts* (2026), [arXiv 2612.14877](https://arxiv.org/abs/2612.14877) | A model that predicts strength from settings | records shuffled into training and test | **Out.** Test rows share their settings with training rows, so the error on new settings is unknown |

## 3D printing: without supports, and many parts

| Paper | What it shows | Proven | Decision |
|---|---|---|---|
| Andersons, Sanchez, Vaneker, wave overhangs (2026), [10.1016/j.addlet.2026.100392](https://doi.org/10.1016/j.addlet.2026.100392) | Level overhangs laid in the air | machine, PLA | **In** (`--waves`) |
| Nti, Tucker, Bambach, Wüthrich, *Automated Topography Slicing for Support-Free 3-Axis FDM* (2026), [10.1007/s00170-026-18768-1](https://doi.org/10.1007/s00170-026-18768-1) | 20 to 50 % less material with curved layers on an ordinary printer | machine | **Not now.** Shape errors up to 1.5 mm, longer prints, and it needs a long nozzle |
| Surynek, *Portfolio of Solving Strategies in CEGAR-based Object Packing and Scheduling for Sequential 3D Printing* (2026), [arXiv 2603.12224](https://arxiv.org/abs/2603.12224) | Parts printed one after the other on fewer plates | computed | **Not now.** Saves a plate now and then, and needs a theorem prover as large as sprue |

## Milling

| Paper | What it shows | Proven | Decision |
|---|---|---|---|
| Savrasov et al., *MillBill: A Machining Agent with Geometric Feedback* (2026), [arXiv 2611.22565](https://arxiv.org/abs/2611.22565) | 100 parts. Milled from above only, 66.4 % of the surface comes within 0.1 mm; with sides chosen by what a tool in its holder reaches, 97.0 %; with a language model on top, 97.4 % | computed | **In** (`cnc --every-side`), without the language model: it adds 0.4 points. Their part models are not published, so we could not repeat it on the same parts |
| Baltadouros, Lauwers, Duflou (2026), [arXiv 2609.05467](https://arxiv.org/abs/2609.05467) | Sides chosen by what can be *seen* from them | computed, 2 parts | **Out.** Seen is not reached: the holder is in the way |
| Zeng et al., feed by cutting force (2025), [10.1016/j.cjme.2025.100102](https://doi.org/10.1016/j.cjme.2025.100102) | A feed that keeps the force even | machine: 36 measured forces | **In** (always on) |
| Xu, Verl, *Lexicographic optimization for real-time CNC feedrate planning* (2026), [arXiv 2606.12151](https://arxiv.org/abs/2606.12151) | 15 % shorter finishing | machine | **Out here.** It runs inside the controller of the machine, which sprue does not replace |

## Laser: parts on a sheet

| Paper | What it shows | Proven | Decision |
|---|---|---|---|
| Fornlund, *Dunnock, an open-source nesting engine for sheet metal* (2026), [arXiv 2612.29492](https://arxiv.org/abs/2612.29492) | Ten seconds each: less material than the best of six other open programs in 19 of 23 public tasks and in all 12 kept aside | computed | **In.** Several sheets, many copies and short times are what a laser job looks like |
| Gardeyn, Vanden Berghe, Wauters, *An open-source heuristic to reboot 2D nesting research* (Sparrow), [arXiv 2509.13329](https://arxiv.org/abs/2509.13329) | The best results on 13 academic tasks, with 20 minutes each | computed | **Out.** One endless strip only, and the authors name its weak spot: many copies of the same shape |

## Only the abstract

Nothing was decided from these. They are the next to read: Bacciaglia 2024 ([10.1007/s00170-024-14039-z](https://doi.org/10.1007/s00170-024-14039-z)), Montalti 2026 ([10.1007/s00170-026-19258-0](https://doi.org/10.1007/s00170-026-19258-0)), Xu 2024 on interlocking layers, El-Sherbiny 2025 on stitching in Z, Held 2025 on trochoidal milling, and arXiv [2406.03966](https://arxiv.org/abs/2406.03966), [2609.39738](https://arxiv.org/abs/2609.39738), [2603.03504](https://arxiv.org/abs/2603.03504).

Know a better one? [How to add a method](../METHOD.md#7-how-to-add-a-method).
