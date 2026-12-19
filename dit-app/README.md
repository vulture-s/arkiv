# arkiv DIT (macOS)

A standalone Mac app for on-set card offload. Insert a card and it copies the card to every destination drive, hash-verifies each file, writes an ASC MHL manifest, saves a camera report CSV, and ejects the card. It needs no arkiv server, library or Python install.

It is a shell around arkiv's own scripts, run by a bundled portable Python:

| Step | What runs | Gate |
|---|---|---|
| Copy + verify + MHL | `offload.py --src <card> --dst … --progress json --resume <state>` | exit 0 = every clip on every drive verified, with a manifest |
| Camera report | `camera_report.py --from-dir <card> --output <reports>/<date>_<card>_<time>.csv` | only after exit 0 |
| Eject | `NSWorkspace.unmountAndEjectDevice` | only after exit 0 |

The app **never deletes or formats the card**. `offload.py` is copy-only, and ejecting is the only thing the app does to the card. Format in the camera.

## Behaviour

- **Auto-start**: cards inserted while the app is open start by themselves. This follows the same rule as `offload.py --watch`: cards already mounted when the app opens are listed but not started, each card runs once per insertion, and unplugging the card re-arms it. If a card arrives while another is running, it waits in a queue.
- **What counts as a card**: a local volume with `DCIM/` or Sony's `PRIVATE/`, or with media files at its root. Network volumes, the system disk, and any volume that holds a destination are never treated as cards.
- **Resume**: progress for each card is kept in `~/Library/Application Support/arkiv DIT/state/<volume UUID>.json`. Start a cancelled or interrupted card again and it continues where it stopped. If that state file belongs to a different card, `offload.py` refuses to resume and copies nothing. The app then renames the old state aside and starts fresh.
- **Quitting the app stops the offload**, via `orphan_guard`. It can be resumed later.
- **Reports** go to `~/Movies/arkiv DIT/reports/` by default, and never onto a destination drive. If a report sat on a backup drive, the next offload's MHL would record it as footage, and rewriting it later would look like data changing.
- **No ffprobe on the Mac** (it is not bundled, for licensing reasons): the report's TC-in / TC-out / Duration / FPS columns stay empty, and the app says so. ExifTool is bundled.
- When a report has been written and arkiv is not installed, the result panel suggests arkiv for the edit: searchable library, Resolve plugin.
- Logs: `~/Library/Logs/arkiv DIT/`.

## Build

```bash
bash dit-app/build.sh            # Swift tests → compile → assemble → bundle smoke → dit-app/build/
bash dit-app/build.sh --install  # …and copy to ~/Applications
```

The build downloads python-build-standalone (same pin as `src-tauri/assemble-backend.sh`), ExifTool, and the `xxhash` wheel (pinned in `constraints.txt`). Each download is checked against the publisher's SHA-256 list and cached in `dit-app/.cache/`. The bundle smoke test offloads three synthetic files to two destinations with the bundled Python, then checks `done` code 0, the MHL on each drive, byte equality, and that a report is written.

The app is ad-hoc signed, which is fine on the Mac that built it. Distributing it needs a Developer ID and notarization.

Changing `offload.py` / `mhl.py` / `camera_report.py` / `clipmeta.py`: rebuild, because the app carries its own copy.
