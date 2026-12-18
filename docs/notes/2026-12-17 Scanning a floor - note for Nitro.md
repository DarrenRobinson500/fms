# Scanning a floor: note for Nitro

From Fleet, 17 December 2026. Agreed with Darren.

## What this is

A new piece of work for `amr`: the robot side of **scanning a floor from the FMS**. Today a floor's occupancy grid is made by hand: someone drives a robot with slam_toolbox, saves the map and uploads the files to the FMS. Instead, the FMS starts a scan on a robot standing on the floor. The robot explores the floor by itself (or a person drives it), with a person always beside it holding a joystick paired straight to the robot. The person watches progress on a tablet, and when they press Finish the robot uploads its grid into the floor's draft map in the FMS.

**The contract is DOC-0002, the ICD:** Maps, then "Scanning a floor (proposed)". Read the whole section before starting. It is in `fms/docs/icd/DOC-0002 AMR-FMS ICD.md`; `git pull` your fms checkout first. The messages are proposed, not frozen: if something doesn't work on the robot, say so (through Darren) rather than work round it. The ICD is changed in fms, not in amr.

## Decisions already made (don't reopen without Darren)

- **A person is always with the robot.** In both modes the robot moves only while its joystick is connected. If the joystick drops out, the robot stops and reports `scan` `phase` `held`. Moving the stick takes over from exploring or from a goal.
- **The joystick pairs with the robot directly**, not through the FMS. It's for taking over and for tight spots, and it must work whatever the FMS or the network is doing.
- **Wi-Fi is the only FMS link.** No Bluetooth, cable or robot hotspot to the FMS or the tablet during a scan (17 December 2026, Darren).
- **The FMS never steers the robot in real time.** It sends goals at most: `exploreToward` (a point the person tapped on the map so far) and `returnToStart`. The robot plans and drives to them itself with Nav2.
- **`operatingMode` is `TEACHIN` for the whole scan.** Losing the FMS does not hold a scanning robot (unlike `AUTOMATIC`): the person supervises, and the scan is how the dead spots are found. It keeps mapping and catches up when the link is back.
- **The grid's frame:** `startMapping` may carry `x`, `y` and `theta`, which the person marked on the floor plan. slam_toolbox starts with that as its pose, so the grid lines up with the plan. Without them, it starts at 0, 0, 0.

## The messages, in short (the ICD is what counts)

| Message | Direction | Notes |
| --- | --- | --- |
| `startMapping` | instant action to the robot | `scanId`, `mode` (`explore` or `drive`), `maxSpeed_mps` (0.5), `maxDuration_s` (7200), optional `x`, `y`, `theta`. `RUNNING` for the whole scan, `FINISHED` once the grid has been uploaded. |
| `resumeExploring` | instant action to the robot | `explore` only. |
| `exploreToward` | instant action to the robot | **New today.** `x`, `y` in the scan's frame. Goes as close as it can, within 1 m. Then exploring carries on (`explore`) or it waits (`drive`). |
| `returnToStart` | instant action to the robot | **New today.** Back to the start pose through mapped space (which also closes the loop), then waits. |
| `stopMapping` | instant action to the robot | `keep` true: save and upload; false: throw away. Then back to the map it had, and the mode it was in. |
| `scan` | information entry in every `state` | `scanId`, `phase` (`exploring`, `driving`, `travelling`, `waiting`, `explored`, `held`, `saving`, `uploading`), `area_m2`, `distance_m`, `frontiers`. |
| `scanMap` | custom topic from the robot | The map so far, every 5 s, no finer than 0.1 m a cell, QoS 0. **The FMS rejects a `png_base64` over 240,000 characters:** downsample further if a big floor gets there. |
| Upload | HTTPS POST `/api/map/scans/{scanId}/grid/` | `multipart/form-data`: `yaml`, `image` (PGM or PNG, as map_saver writes), optional `pose_graph` (slam_toolbox's `.posegraph` and `.data` in one uncompressed tar, at most 50 MB). FMS API token as for map downloads. Retry every 30 s while the link is down. A 200 response to a repeat is normal. |

How the FMS behaves, so the robot can match it:

- `startMapping` and `stopMapping` come again, unchanged, every 30 s until the robot reports them. Ignore an `actionId` you've had, as for map pushes. The FMS's `actionId`s look like `scan-<id>-start` and `scan-<id>-stop`.
- `resumeExploring`, `exploreToward` and `returnToStart` come once for each tap, each with a new `actionId`. A new goal replaces the old one, which is then `FAILED`.
- The FMS only lets a person start a scan on a robot that is online, in `AUTOMATIC`, idle (no order, not driving), with no mission, and either on that floor or on no map yet. The robot's own checks come on top: its joystick must be connected, and if it can't start it reports `FAILED` with `errorDescription`. The FMS shows that reason to the person.

## A working example: the FMS's simulated robots

The FMS's own simulated robots already do the robot side of the first set (everything except `exploreToward` and `returnToStart`). They're the quickest way to see the expected message traffic:

- `fms/apps/sim/agent.py`: `_scan_action` (start, resume, stop, refusals), the `scan` entry in `state`, and `scanMap` in outbound.
- `fms/apps/sim/scanning.py`: what gets reported and when (the info entry, `scanMap` every 5 s, the upload). Its "exploring" is a stand-in: it visits route-graph nodes, nearest first, and ray-casts the scenario's walls. It is not a model of m-explore.
- `fms/apps/map/scans.py`: the FMS side (resending, following `actionStates`, receiving the upload).

## Suggested order

1. **Exploration in Gazebo, no FMS** (the main risk). Run slam_toolbox, m-explore (the ROS 2 port of explore_lite) and Nav2 on the Gazebo floors. Compare each finished grid with the world it came from: walls in the right place, rooms missed, how long it took. Add the joystick stand-in (a gamepad on the Nitro, or teleop through a `twist_mux` priority over Nav2): moving the stick pauses exploring, and resume carries on. Treat "joystick connected" as a signal the adapter can read, so dropping it can be tested.
2. **The adapter's handlers**, in plain Python first with tests, as the rest of the adapter: the five actions, the `scan` entry, `scanMap` (PNG, downsampled, under the limit), `TEACHIN` and back, and no hold on link loss while scanning.
3. **Goals:** `exploreToward` (Nav2 goal on the live map, unknown space allowed, within 1 m) and `returnToStart` (known space only). Arriving, failing and being replaced, each reported as the ICD says.
4. **Save and upload:** map_saver files, `serialize_map` into a tar, POST with retries, and the start action `FINISHED` once the upload is accepted.
5. **End to end against the FMS on Fleet's laptop**, with GZ01 or GZ02:
   - On the FMS's Sites page, select a floor, open its draft, turn on Edit and press "Scan" under the map. Explore first, then drive.
   - Darren migrates the FMS database and restarts `pnpm dev` beforehand.
   - The FMS needs the scanning commits pushed: Darren pushes fms, and you `git pull` fms.

## Things that aren't decided (ask, don't choose)

- **Re-scanning a floor that already has a map:** decided 18 December (ICD Draft 6, proposed): the robot starts localised on the floor's map (`startMapping` `fromMap`), scans in that frame, goes back to the map afterwards, and the FMS shows the differences. It needs option B, a working robot switching from its map to mapping and back.
- **Exploring without a person:** not allowed for now. It depends on Alex's sensors for glass, overhangs and drop-offs.
- **Which joystick,** how it pairs and where its resume and stop buttons are (Alex and Darren). Use any gamepad as a stand-in.
- **Doing a floor in parts across charges** is still open. Decided 18 December (ICD Draft 6): at the scan reserve (15 %, a robot setting above the cut-off) the robot reports `lowBattery`, not `held`, and the person can still drive it; `batteryEmpty` still stops it at the cut-off; at `maxDuration_s` it stops, keeps its grid and reports `timeUp` until the person finishes or throws the scan away; and a joystick that reconnects waits for the stick or resume.

## The FMS side still to build (Fleet)

The live view's "Explore over there" (tap the map) and "Back to start" buttons, and showing the `travelling` and `waiting` phases. Until then the FMS shows those phases blank. Fleet builds this when the robot side gets there, or sooner if Darren asks.
