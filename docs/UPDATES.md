# Keeping up with OrcaSlicer

Internal instructions. OrcaSlicer comes out every week or two, and nearly every time with new printers. Two things of it are in sprue, and they age differently.

| What | Where it comes from | Who renews it |
|---|---|---|
| **Settings of the printers** (what is in the printer list) | `resources/profiles` of OrcaSlicer | A robot, every day. Nobody has to do anything |
| **The slicing engine** `ovslice` | `libslic3r` of the OrcaSlicer version in `engine/ORCA_TAG` | You, when it is worth it: see below |

## The printers: by themselves

1. `.github/workflows/printers.yml` runs every day at 04:23 UTC. If the newest OrcaSlicer release is already published, it stops there.
2. Otherwise it packs the presets (`scripts/profiles.py`), looks every printer up, and slices a block with one printer of every maker and with **every new one** (`scripts/check_profiles.py`).
3. Only then does it replace `profiles.zip` in the release called [`printers`](https://github.com/amugoodbad229/sprue/releases/tag/printers). The notes there list the new printers.
4. `sprue update` fetches that file, checks its sha256 and puts it next to the engine. It is used if it is newer than the one in the package.
5. OpenVertical runs `sprue update` when it starts and once a day (`backend/prints.py`). Users only see that their printer is in the list. Without internet, the old list stays.

Start it by hand: `gh workflow run printers.yml -R amugoodbad229/sprue`

### When the robot fails

GitHub sends an e-mail. Users keep the last good list, so there is no hurry. Open the run and read the last lines:

| It says | Do this |
|---|---|
| `The settings '…' are missing` or a new rule in `compatible_printers_condition` | OrcaSlicer writes its presets in a new way. Teach `_flat` or `_meets` in `src/sprue/printer.py`, release a new sprue |
| Many printers fail with a message of the engine | The new presets need the new engine. Renew the engine |
| `Only … of … printers are left` | OrcaSlicer moved its files. Look into `resources/profiles` and mend `scripts/profiles.py` |

If the pack itself has to look different, give it `"format": 2` in `scripts/profiles.py` and in `printer.about`. Older versions of sprue then keep their list instead of breaking.

## The engine: by hand

Worth it when OrcaSlicer mends something in slicing that we use, or when the robot asks for it. Not for every release.

1. Write the new tag into `engine/ORCA_TAG`.
2. `uv run python scripts/profiles.py <checkout>/resources/profiles <tag> src/sprue/data/profiles.zip`
3. Commit and push. **The version stays 0.1** until the first official release: move the tag instead, `git tag -f v0.1 && git push -f origin v0.1`. GitHub builds and tests Windows, Linux and Mac (about an hour and a half with a new engine, two minutes without) and adds three files to the release `v0.1`, with the commit in their names. The older files stay: an OpenVertical that was not updated still asks for them. **Never build the engine on your own computer.**
4. In OpenVertical, put the new addresses and sha256 of the three files into `backend/toolbox.json`, row `sprue`.
