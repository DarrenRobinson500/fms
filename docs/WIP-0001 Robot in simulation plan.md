12 December 2026 · Work in progress · Darren

## Purpose

The next steps to get an amr robot, simulated in Gazebo on the Nitro, doing FMS missions over Wi-Fi as the ICD (DOC-0002) describes. Fleet works on fms, Nitro on amr (see `docs/operating-procedure.md` in the fms repo). This plan is the shared to-do list: tick a step when it's done, and change the plan here, not in either session's memory.

The master copy is WIP-0001 in the FMS Documents editor. A copy is kept in the fms repo at `docs/WIP-0001 Robot in simulation plan.md` so Nitro can read it; Fleet keeps the two the same.

## Principles

- **State before orders.** amr sends `state` and `visualization` to the FMS before the FMS sends it orders. A Gazebo robot showing on the FMS's live map proves the link, certificates, topics and map coordinates in one go; an order then adds one new thing.
- **One map: the FMS's.** The Gazebo world and the Nav2 map are built from an FMS map package (the grid image and the route graph), never drawn separately, as the ICD lives only in fms.
- **The Wi-Fi link early.** It needs no Gazebo, so it runs alongside step 1.

## Steps

| # | Step | Who | Done when |
| --- | --- | --- | --- |
| 1 ✓ | ROS 2 Jazzy, Gazebo and Nav2 running on the Nitro (Ubuntu 24.04) with a stock robot | Nitro | A stock robot drives to a goal in Gazebo |
| 2 ✓ | Wi-Fi link: the FMS laptop's Mosquitto reachable from the Nitro. Windows firewall opened for the broker (Darren's OK), then TLS client certificates as the ICD has them | Fleet, then Nitro | The Nitro receives the FMS heartbeat `instantActions` |
| 3 ✓ | Agree the site and robot: which FMS site and floor; robot size, lidar and top speed close to the real AMR | Darren decides; Fleet and Nitro propose | Written here, and in the ICD where it is part of the contract |
| 4 ✓ | Map to Gazebo: Fleet exports the FMS map package; Nitro turns it into a Gazebo world and a Nav2 map | Nitro (Fleet exports) | The robot localises in Gazebo on the FMS map |
| 5 ✓ | amr ROS node: MQTT to the adapter core to Nav2. Sends `connection`, `state` and `visualization` first. The robot registered in the FMS | Nitro (Fleet registers the robot) | The Gazebo robot moves on the FMS's live map |
| 6 ✓ | Orders: the FMS dispatches a mission and the robot drives it | Both | A mission completes end to end (Gate B) |
| 7 | ICD behaviours: link loss and hold, path blocked and stuck, docking and charging, compartments | Nitro, with FMS fixes from Fleet | Contract tests pass |
| 8 | More robots: a few in Gazebo, mixed with the FMS's own simulated robots | Both | A mixed fleet runs for a day |

## Notes

- **How many Gazebo robots:** the Nitro (RTX 3060 6 GB, 16 GB RAM) will run about 3 to 5, not 20. A mixed fleet of ICD robots in Gazebo plus the FMS's simulated robots stands in for the 20-robot test grounds demo (30 September 2027).
- **Dates:** 1 to 2 prototypes by 30 April 2027. Steps 1 to 6 should be done well before then, so the prototypes run the same amr software.
- **Open:** decision 8 in amr's CONVENTIONS.md (action order and blocking) may belong in the ICD; Darren to decide.
- **Step 7 to do.** Robot (Nitro): hold Nav2 inside each edge's corridor (`width_m` / 2 either side); after a cancel on an edge, drive back to the last node, or report `pathBlocked` with `edgeId` where it cannot (ICD, Stopped between nodes); a scan-to-map check so a confident wrong pose is reported as `localisationLost`; an obstacle's centre and radius from the extent of its points; loads kept across an adapter restart; docking and charging. FMS (Fleet): send `corridor` on every released edge; orders starting at the far end of the edge a robot stopped on, and the edge and node behind it kept reserved (ICD, FMS: to build); then the box test again, for the 60 s reroute.
- **Open: localisation accuracy.** The ICD sets no localisation accuracy of its own. What it does set is `allowedDeviationXY`: 1.0 m on an order's first node, 0.5 m on nodes driven through, 0.1 m on nodes with actions; and the `localizationScore` threshold for `localisationLost` is due 30 April 2027. The Gazebo robot's error (step 4) is well inside 0.5 m but not inside 0.1 m. Whether 0.1 m at action nodes comes from localisation or from docking alignment at the node is for step 7; Darren to decide whether the ICD should say.

## Site and robot (step 3)

Darren's choices, 12 December 2026.

- **Site and floor:** Gazebo, floor Grid hall (map `floor9-v1`; see Progress, 12 December), copied from Sim crossing, floor Grid hall (the `crossing_grid` floor of the `crossing_paths` scenario): a 3 x 3 grid of two-way aisles, eight stations round the edge, 28 x 24 m (map version 9). Aisles are 1.2 and 2.0 m wide.
- **Robot:** 0.7 m long, 0.6 m wide, top speed 0.8 m/s. In the FMS: robot model "AMR prototype (sim)", transport, one compartment, narrowest corridor 0.8 m, `sensor_range_m` 3.0. Robot `amr/GZ01` uses it.

| Lidar (stand-in) | Value |
| --- | --- |
| Type | 2D lidar, one |
| Mounting | Front centre, 0.20 m above the floor |
| Field of view | 270°, facing forward |
| Range | 0.1 to 12 m |
| Resolution and rate | 0.25° at 25 Hz |
| Noise | 1 cm standard deviation |

The lidar is a stand-in. Alex, the mechatronics engineer, is choosing the sensors and expects to name the type within days. For the prototypes he will probably trial 2 or 3 lidars, and the same for the other sensors, to choose between them. So the Gazebo robot keeps its sensor settings in one place that can be swapped, and adding a second sensor (a depth camera, step 7) shouldn't need the robot rebuilt.

## Progress

| Date | Step | What happened |
| --- | --- | --- |
| 12 December 2026 | | Plan agreed with Darren |
| 12 December 2026 | 1 done | Nitro: a stock TurtleBot3 (waffle) drove under Nav2 in Gazebo Harmonic to (1.5, 0.5), 4.3 m from its spawn point; Nav2 reported SUCCEEDED. Rendered on the RTX 3060. ROS 2 Jazzy in a container (amr decision 1): amr `docker/` (Dockerfile, run.sh, drive_to_goal.py), amr 401c6b1 |
| 12 December 2026 | 2, first half | Windows firewall opened for TCP 1883 from the local subnet (Darren's OK). The Nitro (192.168.1.122) received the FMS heartbeat from 192.168.1.108:1883, plain MQTT: 50 robots' topics at 0.94 to 0.95 per second, valid against instantActions.schema.json. It showed FMS timestamps with 6 decimal places where the ICD says up to 3: fixed in fms. Next: TLS client certificates |
| 12 December 2026 | 2 done | TLS on the dev broker: listener 8883 needs a client certificate from the dev CA (deploy/dev/mqtt-tls.sh), the CN is the robot's serial and the ACL limits it to its own topics; 1883 now on 127.0.0.1 only, firewall opens 8883 only. Robots keep their own keys and send a CSR. amr/GZ01 signed, and registered in the FMS (model Gazebo TurtleBot3 waffle, in maintenance until step 6). Nitro: TLS 1.3 with hostname checking; no certificate is refused (alert 116); another robot's topic delivers nothing; plain 1883 unreachable |
| 12 December 2026 | 2, clocks | Nitro measured heartbeats arriving 86 to 184 ms after their timestamps: the FMS laptop's clock was about 90 ms slow (time.windows.com every 34 minutes). As the ICD has it, the FMS laptop is now the LAN time server: synced to au.pool.ntp.org every 64 s, NTP served on UDP 123 to the local subnet (Darren's OK). The Nitro takes its time only from it (systemd-timesyncd): offset under 10 ms, and heartbeat stamp to arrival now 9 to 79 ms (median 39), the rest being Wi-Fi |
| 12 December 2026 | 3 done | Site Sim crossing, floor Grid hall; robot 0.7 x 0.6 m, 0.8 m/s, with a stand-in 2D lidar until Alex chooses (see Site and robot). FMS model "AMR prototype (sim)" made and GZ01 moved onto it |
| 12 December 2026 | 4 done | Fleet exported map floor6-v3 (version 10, published with blocks so the aisles have walls to see) as `docs/sim/grid-hall-package.json`; Nitro built the Gazebo world and Nav2 map from it (0.05 m cells). AMCL first lost heading in aisles where only parallel walls show (5.6° over 4 m). Fixed by updating every 0.1 m / 0.05 rad (Nav2 defaults 0.25 m / 0.2 rad), with small gains from recovery alphas and alpha1 0.2. A 360° lidar was no better overall, so the 270° stand-in is not the limit here. Full route G00 G11 G22 S_E2 G21 X2 G11 G01 S_W1 G00 at up to 0.8 m/s, twice: every goal reached; after the first leg error mean 0.10 m, max 0.28 m, heading within 3.6°. From a start 0.30 m and 5° off it had closed only to 0.13 to 0.18 m after one leg. amr c41a609 |
| 12 December 2026 | 5, started | GZ01 on the broker over TLS: connection, state at 2.4 Hz and visualization at 5 Hz, valid against the ICD schemas (amr 64dbd09). A simulator run on Sim crossing republished its own plain grid over floor6-v3, as the simulator does on its own sites. So GZ01 has its own floor, on a real site the simulator refuses to touch (Darren's OK): site Gazebo, floor Grid hall, map `floor9-v1`, the same grid, graph and stations, the same mapHash (`docs/sim/gazebo-grid-hall-package.json`). Nitro verified it and reran localisation: mean 0.105 m, max 0.263 m. Next: Darren sets GZ01's position at G00 from the live map, then Nitro drives it to a node |
| 12 December 2026 | 5 done | Darren set GZ01's position at G00 from the FMS live map; the FMS sent initPosition, the robot localised (positionInitialized true, localisationLost cleared). Nitro drove it by a Nav2 goal from G00 (6, 4) to G01 (6, 12): the FMS live map followed it north in 40 s, ending at (6.1, 11.9), with no errors. localizationScore is now sent (provisional: 1 minus AMCL's position spread over 0.5 m; 0.75 to 0.9 while driving). Found on the way: Nav2 gave up if no pose came within 60 s of starting, which an FMS initPosition minutes later would hit on a real robot too; amr now waits for it. lastNodeId stays G00 until orders drive it (step 6) |
| 12 December 2026 | 6 done | Mission 2924, a transport from North to West 3 that Darren requested, ran end to end: the FMS dispatched it to GZ01; GZ01 drove the order's edges (Nav2 FollowPath, no planner of its own) to North, picked (confirmed 5 s later by the sim's auto-confirm), drove to West 3, dropped, and the mission closed at 09:00:28 UTC, in about 2 minutes. Found and fixed on the way. In fms: the emergency reserve counted switched-off robots (478775d); a restarted robot with no last node was placed only within 0.5 m of a node, not the ICD's 1.0 m (597dade); a failed pick did not cancel the robot's order (4c4f6c7). In amr: reversing turned off, the order's last node driven to within 0.1 m, routes split at turn-backs and at nodes with blocking actions, pick and drop with a confirm button (/amr_adapter/confirm), and a failed blocking action ending the order. Still open, for step 7: the robot reports `stuck` after 30 s without progress, and the FMS stops re-sending an order that a robot keeps refusing |
| 12 December 2026 | 7, started | FMS: after 3 refused orders in a row a robot gets a "Robot refusing orders" alert and no new work until it is acknowledged (fms 7724c9f; mission 2924 had been sent 22 times). The ICD's text is in the repo for the robot team (`docs/icd/`, fms de769cf). Robot: `stuck` and `pathBlocked` split as the ICD has them, `mapChanges` sent while blocked, stops at turns over 45° (amr d0fb3f5, 62a3a3e). Box test on G11-G11_12 (South to North, missions 2925 to 2927): pathBlocked within seconds, mapChanges received and grouped, judged semi-static at exactly 10 minutes; but GZ01 left its corridor to get round, so its point was off centre and the edge was only narrowed (1.07 m, GZ01 needs 0.8 m). In the last run it went round the box's east end, AMCL settled 5.8 m out while the box filled its view (its recovery had been turned off that morning), and it reported a wall as an obstacle; Nitro stopped it, Darren cancelled 2927, and the box is lifted. The FMS's map was not affected. Darren decided that 10 minutes behind an obstacle with a way round is too long: a robot reporting pathBlocked on the same edge for 60 s is now sent another way (fms 39fcc62, CONVENTIONS 140) |
| 13 December 2026 | 7, the 60 s reroute live | FMS: corridors on every order edge (fms 319718f), orders from the far end of an edge a robot cannot leave backwards (f818824), a robot's sequence ID counted only with its own order's node (cd52b53), and actions failed by the FMS's own cancel no longer taken for a failed pick or drop (42ae5ee: found live, mission 2928 failed falsely when the reroute cancelled it). Robot: held inside its corridor, back to its last node after a cancel, positions kept by sequenceId, a scan-to-map localisation check (amr 4b76eff, 1c96ba7, 9d4eaf7). Box test, mission 2929 South to North: pathBlocked at the box 10:52:10 UTC, the FMS cancelled 60 s later, the cancelled drop was ignored, the reroute from G11 was taken at once, and it delivered at North round the west side at 10:59:58. Open, robot side: beside the box AMCL drifted 0.45 m unflagged, which left GZ01 believing itself wedged between the box and its corridor edge, and it could not plan for 4 minutes until Nitro reset its pose in the sim |
