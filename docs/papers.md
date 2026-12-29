# What we read, and what we decided

sprue grows by building in published methods. This page lists the papers behind each job, what they prove, and why a method went in or stayed out. Of the 27 in the tables we read **22 from beginning to end**; the other five are marked **(partly read)**, and no method rests on one of them alone. Another 11, of which we know only the abstract, are [at the end](#only-the-abstract). "Proven" says how: *machine* means real parts were made and measured, *computed* means the authors compared programs or simulations.

The rule: a method goes in when its numbers hold up against others on the same task, when they are about something sprue does, and when we could repeat the gain with sprue itself.

## 3D printing: which way up

| Paper | What it shows | Proven | Decision |
|---|---|---|---|
| de Castro, Sacht, *Normal-field-based global orientation for support reduction in 3D printing*, J. Brazilian Computer Society 32:1 (2026), [10.5753/jbcs.2026.8759](https://doi.org/10.5753/jbcs.2026.8759) | On 9 shapes, against the way they were delivered: 41.9 % less support, 19.3 % less filament, 14.5 % less time. As good as computing the true support volume, and 17 to 177 times faster | computed, with PrusaSlicer | **In** (`setup --then best`, `print --orient`). Only organic shapes were tested, so we added a rule for flat faces and measured 13 mechanical parts too |

### Strongest, not only easiest to print

| Paper | What it shows | Proven | Decision |
|---|---|---|---|
| Liu, Shan, Mao, *Minimizing Delamination*, Manufacturing Letters 49 Suppl. (2026) 944–950 ([S2213846326001604](https://www.sciencedirect.com/science/article/pii/S2213846326001604)) | One stress analysis, and the layers go across the main pull. Dog bones carried 4.7 and 8.4 times as much as in other positions. A number says when the position hardly matters | machine, one shape, load known | **In, as the principle** (`--then strong`). The load is usually not known here, so we put 15 general ones in its place |
| Mukras, Omar, review, Polymers 19:35 (2027), [mdpi 19/1/35](https://www.mdpi.com/2073-4360/19/1/35) | Upright against flat: PETG 51 % weaker, ABS 45 %, PLA 37 to 77 % | machine, many studies | **In**: the one number of the method, 0.5. The plastics differ, so we tried 0.23 to 0.63 on the 8 parts of `scripts/strength.py`: the same way up won every time |
| Azcaray et al., PETG (2026), [mdpi 16/19/9401](https://www.mdpi.com/2076-3417/16/19/9401) | Pressed, the weaker position keeps 90 % of the strength. Pulled, 29 %, but that test turned the lines within a layer, not the layers | machine, 3 of each kind | **In**: pressed layers count as whole. Its pulling number is not used |
| Ulu et al. 2015, and Ulu's thesis, [arXiv 1811.00548](https://arxiv.org/abs/1811.00548) **(partly read)** | Compare positions by the weakest place in the part | computed and machine | **In, as the principle**; historical baseline |
| Umetani, Schmidt, *Cross-sectional structural analysis* (2013) | From the shape alone, by bending of cross-sections: 0.4 to 3.7 kgf | machine | **Out.** Autodesk holds a patent on it, US 10,239,258, until 2037. sprue does not cut parts into cross-sections |
| Zhou, Panetta, Zorin, *Worst-case structural analysis* (2013) **(partly read:** the patent decided**)** | The weakest place under any load, from the ways a part vibrates | computed and machine | **Out.** Patent application US 2015/0278414, granted, until 2036. sprue does not use vibrations |

## 3D printing: supports

| Paper | What it shows | Proven | Decision |
|---|---|---|---|
| Boaventura et al., *Influence of support structures parameters on surface quality in FDM parts*, Matéria (2025) | The gap decides. 0.2 mm: comes off easily, Ra about 9 µm. No gap: bad. One or two closed layers under the part help. The pattern hardly matters | machine, 54 parts of PLA | **In.** Most makers' settings are like this already; where there is no gap, sprue sets 0.2 mm |
| Andersons, Sanchez, Vaneker (2026), below | No support at all under level overhangs | machine, PLA | **In** (`--waves`) |

As the pattern hardly matters for the surface, we chose it by plastic and time: [METHOD.md 2.4](../METHOD.md#24-supports).

## 3D printing: strength

| Paper | What it shows | Proven | Decision |
|---|---|---|---|
| Noor, *Stress-Guided Localized Infill Variation for Improving the Mechanical Efficiency of FDM-Printed L-Bracket Structures*, Polymers (2026), [10.3390/polym18192321](https://doi.org/10.3390/polym18192321) | 30 % infill where the stress is high in a bracket of 15 %: 53 % more load for 13 % more time. 30 → 50 %: 13 % more load for 21 % more time. 15 → 70 %: only 10 % | machine: 80 PLA brackets broken, 8 of each kind | **In** (`print --strong`), with twice the infill and never over 50 %, because the large steps did worse. One shape, one plastic, one steady load |
| Wade, Beck, MacCurdy, *Functionally Grading the Slicing Process by Compiling Design Intent into Slicer Projects* (2026), [arXiv 2607.25326](https://arxiv.org/abs/2607.25326) | Regions with settings of their own can be handed to Prusa- and OrcaSlicer as modifier bodies | feasibility, no strength test | **In**, as the way `--strong` reaches the engine |
| Bean, Vel, Lopez-Anido, *Investigation of the nonlinear response of gyroid infills for prediction of the effective yield strength*, Progress in Additive Manufacturing (2025), [10.1007/s40964-025-01200-7](https://doi.org/10.1007/s40964-025-01200-7) | One equation for stiffness and strength from 0 to 100 % filled, within 2.2 %. Gyroid is nearly as stiff in every direction. Quadratic elements need far fewer of them | computed, compared with tests | **In** for the stiffness (zones for `print --zone`). Its strength is 1.3 to 4.5 times what Netto measured in thin infill, so not that |
| Netto, Sardinha, Leite, *Influence of the cell size and wall thickness on the compressive behaviour of fused filament fabricated PLA gyroid structures*, Mechanics of Materials 195 (2024), [S0167663624001431](https://www.sciencedirect.com/science/article/pii/S0167663624001431) **(partly read)** | Stiffness and strength under pressure of gyroids 9 to 40 % full | machine | **In**: the strength of thin infill is fitted to its table |
| Ebrahimi, *Synergetic infill-stress correlation (SISCO): a stress-driven infill strategy for FFF additive manufacturing*, Results in Engineering (2026), [10.1016/j.rineng.2026.111584](https://doi.org/10.1016/j.rineng.2026.111584) | Five regions by stress: 38.5 % stiffer for the weight. Seven are not better than five. 10 % more strength for the weight, which may be chance. Stress jumps where regions meet | machine | **In**: few zones, and stiffness is what they surely bring |
| Gocyk, Afshar, Abali, *On Strength Variations Effected by Infill Patterns Such as Honeycomb, Gyroid, and Archimedean Chords Used in Additive Manufacturing*, Polymers (2026), [10.3390/polym18131619](https://doi.org/10.3390/polym18131619) | Gyroid is a good middle between strength and weight. Half the infill saves only 20 % of the weight, as the walls weigh the same | machine | **In**: gyroid for all zones |
| Birosz, Andó, *Simplified local infill size optimization for FDM printed PLA parts*, Scientific Reports (2023), [10.1038/s41598-023-33181-4](https://doi.org/10.1038/s41598-023-33181-4) **(partly read)** | Cells that get smaller where the stress is high make a part stronger with the same plastic | machine | The same idea with cells instead of zones. It needs a slicer of its own for every part; zones need none |
| Zois, Antoniou, *OptiFill* (2026), [engrXiv 9193](https://engrxiv.org/preprint/view/9193) | A workflow from stress analysis to local infill | computed | Same idea as Noor; its up to 70 % infill is not used, see above |
| Dick, *Evaluation of a Novel Method for Fused Deposition Modeling Wall Construction*, thesis, University of Wisconsin-Stout (2025) **(partly read)** | Walls laid like bricks. ABS pulled upright became 6.1 MPa (sideways offset) and 12.3 MPa (upward offset) weaker | machine | **Out.** Often recommended as stronger; this test shows the opposite |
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
| Zeng et al., feed by cutting force (2025), [10.1016/j.cjme.2025.100102](https://doi.org/10.1016/j.cjme.2025.100102) | A feed that keeps the force even: 42, 12 and 6 % less time on three parts, and smoother walls | machine: 36 measured forces, one tool, one aluminium | **In** (always on). We take only how the force grows with width and feed, not its size, so it also serves other tools |
| Xu, Verl, *Lexicographic optimization for real-time CNC feedrate planning* (2026), [arXiv 2606.12151](https://arxiv.org/abs/2606.12151) | 15 % shorter finishing | machine | **Out here.** It runs inside the controller of the machine, which sprue does not replace |

## Laser: parts on a sheet

| Paper | What it shows | Proven | Decision |
|---|---|---|---|
| Fornlund, *Dunnock, an open-source nesting engine for sheet metal* (2026), [arXiv 2612.29492](https://arxiv.org/abs/2612.29492) | Ten seconds each: less material than the best of six other open programs in 19 of 23 public tasks and in all 12 kept aside | computed | **In.** Several sheets, many copies and short times are what a laser job looks like |
| Gardeyn, Vanden Berghe, Wauters, *An open-source heuristic to reboot 2D nesting research* (Sparrow), [arXiv 2509.13329](https://arxiv.org/abs/2509.13329) | The best results on 13 academic tasks, with 20 minutes each | computed | **Out.** One endless strip only, and the authors name its weak spot: many copies of the same shape |

## Only the abstract

Nothing was decided from these. They are the next to read: Omede', Festa, Grande 2026 on orientation ([10.1080/00207543.2026.2647003](https://doi.org/10.1080/00207543.2026.2647003)), Prasad 2025 on tree supports (ASME IMECE-India), Chaudhary 2026, a review of supports ([10.1007/s00170-026-18633-1](https://doi.org/10.1007/s00170-026-18633-1)), Bacciaglia 2024 ([10.1007/s00170-024-14039-z](https://doi.org/10.1007/s00170-024-14039-z)), Montalti 2026 ([10.1007/s00170-026-19258-0](https://doi.org/10.1007/s00170-026-19258-0)), Xu 2024 on interlocking layers, El-Sherbiny 2025 on stitching in Z, Held 2025 on trochoidal milling, and arXiv [2406.03966](https://arxiv.org/abs/2406.03966), [2609.39738](https://arxiv.org/abs/2609.39738), [2603.03504](https://arxiv.org/abs/2603.03504).

Know a better one? [How to add a method](../METHOD.md#7-how-to-add-a-method).
