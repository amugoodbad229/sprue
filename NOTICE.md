# Notices

sprue is licensed under the GNU Affero General Public License 3.0 (see LICENSE), because its printing engine is built from OrcaSlicer.

| Part | Licence | Where it is used |
|---|---|---|
| [OrcaSlicer](https://github.com/OrcaSlicer/OrcaSlicer) (from Bambu Studio, PrusaSlicer and Slic3r) | AGPL-3.0 | `engine/`: `ovslice` is its `libslic3r` with a small command line; the printer, process and filament presets |
| [raygeo](https://pypi.org/project/raygeo/) from the Rayforge project | MIT | outlines, offsets and laser paths |
| [OpenCAMLib](https://github.com/aewallin/opencamlib) | LGPL-2.1 | how low a tool can go over a curved surface |

The libraries inside `ovslice` keep their own licences; the exact versions are those of the OrcaSlicer tag in `engine/ORCA_TAG`.

The wave overhangs follow the paper and open data (CC BY 4.0) of Andersons, Sanchez and Vaneker, and the feed by force the paper of Zeng et al.; both are cited in [METHOD.md](METHOD.md). The demonstrator part in `docs/waves.png` is theirs.
