## Purpose and scope

This ICD fixes every message, timing and behaviour that crosses the link between the robot software and the Fleet Management System (FMS). It is the contract both sides build and test against. Draft 2 corrected Draft 1 against the FMS as built (8 December 2026) and added Darren's decisions of the same day; Draft 3 fills the gaps a robot engineer would hit. Claude writes both sides until the robotics software engineer joins in February 2027, who reviews it then (see Changing this document).

- **Standard:** VDA 5050 version 2.1 over MQTT. This ICD only adds to it: where it is silent, VDA 5050 2.1 applies.
- **Robot side:** ROS 2 Jazzy on a Jetson Orin Nano 8GB, the robot's only computer: there is no separate safety or motor controller. The e-stop and bumpers stop the motors through hardware (Safety and UV-C interlocks).
- **FMS side:** the FMS's MQTT bridge and its map API. The FMS's built-in simulated robots are to follow this ICD and become its reference implementation; today they differ in places (see Conformance testing). Until they match, this document is what counts.
- **Dates it serves:** 1 to 2 prototypes by 30 April 2027, 20 units built by 31 July 2027, a 20-unit demo in our own test grounds by 30 September 2027.
- **Out of scope:** the design of the robot's e-stop and bumper circuits, motor control, the lift interface (designed per site), and the FMS's own user interface.
- **FMS: to build** marks what the FMS does not do yet. The robot team builds to the rule as written; the FMS will meet it before desktop testing unless the item says otherwise.

**Changing this document:** a change to any message, field or timing needs both sides to agree and a new ICD version. Both sides then change together, and the FMS's simulated robot is updated in the same release. Version 1 is frozen in January 2027. The robotics software engineer reviews it in their first two weeks (February 2027); what they change is released as version 1.1, with a compatibility note.

### Changes in Draft 6 (proposed)

- Scanning a floor (Maps): two goals the person can send from the FMS's live view while a robot scans, `exploreToward` (a point tapped on the map so far) and `returnToStart`, and two new `scan` phases, `travelling` and `waiting`. The robot plans and drives to the goal itself; the FMS still never steers it, and the joystick still takes over at any time. The FMS link stays Wi-Fi only: no Bluetooth or cable link to the robot during a scan (17 December 2026, Darren).
- Scanning a floor, upload: the form's field names (`yaml`, `image`, `pose_graph`), and slam_toolbox's two pose graph files sent as one tar (17 December 2026).
- Scanning a floor, stopping: a joystick that reconnects does not start the robot again; it waits for the stick or resume. At `maxDuration_s` the robot stops and keeps its grid, and the person chooses to finish or throw it away; the scan no longer fails for running out of time. Two new `scan` phases say why the robot has stopped: `lowBattery` (until now reported as `held`) and `timeUp`; `held` is now only the joystick (18 December 2026, Darren). `lowBattery` comes at a scan reserve, 15 %, above the cut-off, so the person can still drive the robot back; the earlier wording put it at the cut-off, where `batteryEmpty` stops the robot (18 December 2026, Darren, from Nitro).
- Scanning a floor, re-scans (proposed 18 December 2026, Darren): a floor that already has a robot map is not scanned from scratch. The robot starts localised on the floor's current map (`startMapping` `fromMap`), so the grid comes out in that map's frame with no start pose to mark, and the FMS shows the person only the differences from the current map, each to accept or reject. A first scan, from scratch, is for a floor with no robot map, even if it has a floor plan. Needs a working robot to switch from its map to mapping and back.
- Scanning a floor, hand-back (18 December 2026, Darren): after a scan the robot drives to the nearest route graph node before it reports `AUTOMATIC`, so it can be given orders and maps; an idle robot within 1.0 m of a node takes it as `lastNodeId`. The FMS lines a re-scan up with the map before comparing.
- Camera (proposed 18 December 2026, Darren, DOC-0014): `captureImage`, a still picture with people blurred on the robot, failing closed, uploaded over HTTPS; the `no_camera` zone kind.
- Robot hardware (25 December 2026, from Nitro): no separate safety or motor controller. The e-stop and bumpers stop the motors in hardware; the lidar fields and the speed limit are software on the Orin Nano and not safety-rated. What the robot reports does not change.
- Reset after a stop (26 December 2026, Darren): after an e-stop, a bump or being switched on, the robot stays stopped until a person presses its reset button. It reports `eStop` `MANUAL` or `bumperContact` until then, and after any reset it beeps and waits 5 s before it moves by itself. No new fields or error types.
- Navigation software down (26 December 2026, Darren, from Nitro): new error `navigationDown`, FATAL. The robot drops its order and never resumes it; a load aboard stays with its mission, which the FMS sends again.

### Changes in Draft 4 (proposed)

- Scanning a floor (Maps): the FMS starts and finishes a robot's scan, which explores on its own or is driven with a joystick, always with a person with it; the grid goes straight into the floor's draft version. New: `startMapping`, `resumeExploring`, `stopMapping`, the `scan` information entry and the `scanMap` topic (16 December 2026, not yet agreed). Its starting pose (`x`, `y`, `theta`), so a scan lines up with the floor plan (16 December 2026).

### Changes in Draft 3

- Docking: stations, with their docking pose and kind, in the map package; `finePositioning` takes VDA 5050's `stationType` and `stationName`.
- The robot's pause button, and who resumes.
- Blocked and stuck: when each is reported.
- Leaving a charger, speed limits, and the robot never deciding to charge by itself.
- Errors: `validationError` for an order or instant action that fails the JSON Schemas; `mapDownloadRefused` also covers a malformed package (12 December 2026, from the robot adapter).
- JSON Schemas: absolute `$id` values, so older validators resolve them (12 December 2026).
- Manual and service modes: the robot drops its order on a takeover; `MANUAL` keeps the mission and sends it again when the robot is back, `SERVICE` fails it (14 December 2026).
- An edge into a `keep_out` zone: the robot holds at the node before it and reports `pathBlocked` at once, not `stuck` 30 s later (15 December 2026, from the robot adapter, amr 7c23795).
- UV-C, from the desktop check with GZ02 (15 December 2026): what `stopIrradiation` and a second `startIrradiation` do; `AUTOMATIC` as an interlock, and every interlock checked the whole time the lamps are on; the lamp reserve, 20 %; the reason in `resultDescription`; a UV mission fails as soon as its lamps are seen off, and no longer stays with a faulted robot.
- Built in the FMS (commit f6b9f60): order updates sent again until shown; the map push in two steps, with refusals shown and the first map pushed; rollbacks that loosen zones need a second person.

### Changes from Draft 1

- VDA 5050 2.1 throughout, with edge corridors (Orders).
- Corrected against the FMS code: reference values and `loadPosition` are strings; any valid message keeps a robot online; mapIds are opaque; the map download link is a path on the FMS; what FATAL errors and fleet stop really do; what the FMS reads from `state`.
- Added: repeated commands, MQTT keep-alive and reconnect, returning to the last node after a stop between nodes, compartment confirm button and wait time, the full map package and how the robot uses its zones, recovery (start-up, clearing errors, manual mode), example messages and JSON Schemas.
- FMS behaviour the robot must expect, now written down: order not taken in 15 s, lamp on within 10 s, stale state, order done, map push order.

## Transport

Each robot connects to the site's MQTT broker with its own client certificate over TLS. Topics follow VDA 5050: `<interface>/v2/<manufacturer>/<serialNumber>/<topic>`, with interface `uagv` by default (set per site).

| Topic | Direction | QoS | Retained | Notes |
| --- | --- | --- | --- | --- |
| `order` | FMS to robot | 0 | No | A new order or an update to the current one |
| `instantActions` | FMS to robot | 0 | No | Includes the FMS heartbeat about once a second |
| `state` | Robot to FMS | 0 | No | At least 2 Hz and on every change, at most 10 Hz |
| `visualization` | Robot to FMS | 0 | No | 5 to 10 Hz, position and velocity only |
| `connection` | Robot to FMS | 1 | Yes | `ONLINE` on connect, `OFFLINE` on a clean shutdown, `CONNECTIONBROKEN` as the MQTT last will |
| `factsheet` | Robot to FMS | 1 | Yes | On connect and whenever the fitted top module changes |
| `mapChanges` | Robot to FMS | 0 | No | Custom topic for this ICD: things the robot sees that are not on its map |

- **Broker:** MQTT 3.1.1 or 5, on the FMS server at the site. Port 8883 with TLS; plain 1883 only on the bench. The FMS subscribes at QoS 0, so QoS 0 is all either side can rely on: see Repeated commands.
- **Client id:** the robot's serial number. One connection per robot.
- **Certificates:** one client certificate per robot, issued by the site CA. The broker allows a robot to publish only under its own serial number.
- **Keep-alive:** the robot connects with an MQTT keep-alive of 2 s and a clean session. The broker then publishes the robot's `CONNECTIONBROKEN` last will within 4 s of losing it (it drops a client 1.5 keep-alives after its last packet, checked about once a second). The FMS's own 2.5 s rule (Timing and link loss) usually notices first; the last will is the backstop.
- **Reconnect:** after a lost connection the robot retries after 1 s, then backs off to at most every 5 s, for as long as it takes. On each connect it publishes, in this order: `connection` `ONLINE`, `factsheet`, then `state` at once.
- **Size:** the FMS reads messages up to 256 KiB and drops anything larger. The robot keeps `state` well under that (see State, `actionStates`).
- **Checking:** the FMS drops any message that is not JSON, fails its VDA 5050 schema, or names a manufacturer or serial number different from its topic. Every drop is written to the FMS's log with the reason. Drops are also shown as an event against the robot, at most one event per robot every 10 s with the count of drops since the last. Drops from unregistered robots, or with a malformed topic, go to the log only.
- **Stale commands:** the FMS does not send a command later than 2 s after it decided on it. Nothing queued while its bridge is down is sent afterwards; the FMS decides again from the robot's state.

## Identity and message header

Every message in both directions carries the VDA 5050 header. The FMS refuses a message whose header is wrong.

| Field | Rule |
| --- | --- |
| `headerId` | Robot: counts up by 1 per message, per topic, starting at 0; resets on reboot. FMS: starts at 1 per robot per topic and never resets, as it survives FMS restarts. Neither side may drop a message because its `headerId` is lower or has a gap; the FMS does not check it. |
| `timestamp` | ISO 8601 in UTC with a Z, e.g. `2027-04-12T03:15:07.250Z`. Up to 3 decimal places from the FMS; the FMS accepts any number. A timestamp without a time zone is refused. |
| `version` | `2.1.0`. The FMS accepts any 2.x. |
| `manufacturer` | Fixed per robot model; to be agreed (open item). |
| `serialNumber` | Unique per unit, printed on the robot, and the same as its MQTT client id and certificate name. |

- **Clock:** the robot keeps UTC by NTP from the FMS server. Its clock must stay within 100 ms of the FMS. The FMS gives no work to a robot whose newest state timestamp is more than 5 s behind its own clock, and does not follow it.
- **Registration:** the FMS ignores a robot until an operator registers its serial number against a robot model and a floor. Messages from an unknown robot are logged and dropped. A robot on a floor with no published map gets no work.

## Orders

The robot drives only on nodes and edges the FMS has released, and stops at the end of what is released. The FMS releases only what it has reserved for that robot, and sends the rest of the route unreleased as the horizon. It aims to keep at least 10 s of travel released ahead of a moving robot. That is a target, not a promise: when the way ahead is taken it releases less, or nothing, and the robot stops at the end of what it has.

### Graph

- **Nodes:** every node carries `nodePosition` with `x`, `y` in metres in the map frame (see Maps) and `mapId`. The position is where on that node the robot should drive: on wide paths the FMS offsets it towards the left side of the way, so it may differ from the node's position in the map package. No `theta` is sent; heading at stations is set by `finePositioning`.
- **Node reached:** the robot counts a node as reached when its kinematic centre is within the node's `allowedDeviationXY`. The FMS sends it on every node: 1.0 m on the first node, 0.5 m on nodes it drives through, 0.1 m on nodes with actions. FMS: to build (it sends it on the first node only today). On reaching a node the robot updates `lastNodeId` and `lastNodeSequenceId`; the FMS tracks progress and frees space behind the robot from `lastNodeSequenceId`.
- **Edges:** join consecutive nodes by `startNodeId` and `endNodeId`, and carry `maxSpeed` (m/s). `edgeId` is for reference only; do not read meaning into it.
- **Speed:** the robot drives no faster than the lowest of the edge's `maxSpeed`, any `slow` zone it is in (Maps), and its own limits, the safety speed cap included. It may always go slower.
- **Corridors (VDA 5050 2.1):** every released edge carries `corridor` (`leftWidth`, `rightWidth` in metres, `corridorRefPoint` `KINEMATICCENTER`), from the usable width of that edge. The robot plans its own path along the edge and may leave the straight line to get around something, but only inside the corridor. If it cannot get past inside the corridor it stops and waits, and reports `pathBlocked` once it has been unable to pass for 5 s; it never leaves the corridor to find a way round, and keeps trying inside it. FMS: to build (corridors).
- **sequenceId:** nodes are numbered 0, 2, 4 and edges 1, 3, 5 along the route. An order update may change the horizon (a different route beyond what is released) and reuse sequenceIds there; released nodes and edges never change.

### Order rules

- **First node:** an order starts at the node the robot is on, with `allowedDeviationXY` 1.0 m, so a robot a little off the node (pushed aside, or stopped short) still accepts it. An order may also start at either end of the edge the robot is stopped on (see Stopped between nodes). Otherwise the robot refuses the order with `noRouteError`.
- **Updates:** as more is reserved, the FMS sends the same `orderId` with `orderUpdateId` one higher, releasing more nodes. The update starts at the last released node, and repeats that node with its actions and their `actionId`s unchanged: the robot does not run them a second time. The robot silently ignores an update whose `orderUpdateId` is not higher than the one it holds. It refuses an update that does not start at its last released node, with `orderUpdateError`.
- **Horizon:** unreleased nodes and edges are for information only. The robot never drives onto them.
- **New order:** a new `orderId` is accepted only when the robot has finished or cancelled the last one; otherwise it is refused with `orderError`. Action states from an earlier order whose `actionId` the new order reuses are dropped, so an old `FAILED` is not read as this order's. If the robot's state does not show the new `orderId` within 15 s, the FMS takes the order back and gives the work to a robot again.
- **Order kinds:** besides missions with actions, the FMS sends orders with no actions (to park, to patrol, or to move a robot out of another's way), and orders of a single node (the robot is already there; it reports the order finished at once, after any actions on that node).
- **Order done:** the FMS counts an order done when the robot shows no `nodeStates`, is not driving, and has no action other than `fmsHeartbeat` `WAITING`, `INITIALIZING`, `RUNNING` or `PAUSED`. An instant action left `RUNNING` therefore holds up new work and map pushes: the robot must always bring every action to `FINISHED` or `FAILED`.
- **Cancel:** `cancelOrder` (instant action) stops the robot at once, as smoothly as it safely can. The running order action and those not yet started are reported `FAILED`, and the order is cleared. Loads stay in the compartments and in `state.loads`. The FMS sends `cancelOrder` only while the robot shows that order with nodes left, and repeats it every 2 s with the same `actionId` until the robot is stopped with no nodes left.
- **Where it stops:** at the last released node; at any node with a `HARD` or `SOFT` action; at a node where it must turn on the spot. It drives through other nodes without stopping.
- **Offline robots keep their space:** while a robot is offline, the FMS keeps everything reserved for it, so no other robot is sent there. An operator can release it by hand once someone has checked where the robot is; the node the robot is on stays reserved.
- **Closed ahead:** if the way already released to a robot is closed (a hazard reported, an obstacle that stays), the FMS cancels the order and sends the work again by another way.

### Stopped between nodes

A robot that stops on an edge and has no order (after `cancelOrder`, or after an order ends there) does this:

1. **Back to the last node:** if it can, it drives back along that edge to `lastNodeId`, inside the edge's corridor, at no more than the edge's `maxSpeed`, and reports it in `state`: no order, `driving` true. Arriving, it is on a node and takes the next order as normal.
2. **Otherwise it stops:** if it cannot go back (the way is blocked, it is not localised, or the edge was one-way), it stays where it is and reports `pathBlocked` with the `edgeId` in `errorReferences`. It waits until the FMS sends an order starting at either end of that edge, or a person takes it over.

The FMS keeps the edge and the node behind the robot reserved until it reports reaching a node. FMS: to build: the reservation behind, and orders starting at the far end of the edge.

## Actions

The robot reports every action it is given, order or instant, in `state.actionStates`: `WAITING`, then `RUNNING` (for actions that take time), then `FINISHED` or `FAILED`. An action it does not know is reported `FAILED` with a `WARNING` error, never ignored. Parameters are VDA 5050 `actionParameters` (`key`, `value`); the types below are the JSON type of `value`.

### Order actions (on a node)

| actionType | Blocking | Parameters | What the robot does |
| --- | --- | --- | --- |
| `pick` | HARD | `lhd` (string, compartment number), `loadId` (string), `secured` (boolean, present only if the compartment locks), `confirmTimeout_s` (number) | Opens the compartment and waits for a person to put the load in and press the confirm button; then closes it and locks it if `secured`. `FINISHED` on the press. `FAILED` if the compartment is full, or if nobody confirms within `confirmTimeout_s` (it closes the compartment empty). Adds the load to `state.loads` on `FINISHED`. |
| `drop` | HARD | `lhd`, `loadId`, `secured`, `confirmTimeout_s` | Unlocks and opens the compartment and waits for a person to take the load and press the confirm button. `FINISHED` on the press; removes the load from `state.loads`. `FAILED` if nobody confirms in time: it closes and relocks the compartment and keeps the load in `state.loads`. |
| `finePositioning` | HARD | `stationType` (string: `charger`, `pickup`, `dropoff`, `parking` or `swap`), `stationName` (string, as in the map package's `graph.stations`) | Docks at that station's docking pose (Maps, The map package), using the robot's own docking sensing. `FINISHED` once within the robot model's docking tolerance; `FAILED` if it cannot get there. |
| `startCharging` | HARD | none | Starts charging. `FINISHED` once `batteryState.charging` is true. `FAILED` with `chargingNotPossible` if not docked on a charger. |

- **Confirm button:** each compartment has a confirm button (or one button confirms the compartment that is open). A press confirms whichever `pick` or `drop` is `RUNNING`. A press with nothing running does nothing.
- **Wait time:** `confirmTimeout_s` is set per site in the FMS (default 300 s) and sent with each `pick` and `drop`, so the robot holds no setting of its own. While waiting, the action is `RUNNING`.
- **Docking:** VDA 5050's standard `finePositioning` parameters. How the robot finds the dock (marker, reflector, charger contacts) is the robot's own design; the ICD only fixes where the dock is. At a charger the FMS sends `finePositioning` with `stationType` `charger` and `stationName`, the station's name in the map package. Pick and drop stations get no `finePositioning` yet. FMS: to build for those.
- **One-compartment robots** get `pick` and `drop` with only `confirmTimeout_s`.
- **After a failed pick or drop**, the FMS decides what happens next (try again, send the load elsewhere, call someone); the robot just waits for its next order. FMS: to build.

### Charging

- **Leaving a charger:** an order whose first edge leaves a charger ends the charge: the robot stops charging (`batteryState.charging` false) and undocks along that edge. The FMS sends `stopCharging` before such an order today; the robot treats it as normal, but does not need it.
- **The FMS decides when to charge:** the robot never goes to a charger, refuses an order or leaves one because of its battery. Charging is the FMS's job, from `batteryState.batteryCharge`. The only exceptions are the robot's own: it stops with `batteryEmpty` below its cut-off, and refuses `startIrradiation`, or cuts it short, at or below its lamp reserve (Safety and UV-C interlocks).

### Instant actions

| actionType | Blocking | Parameters | What the robot does |
| --- | --- | --- | --- |
| `fmsHeartbeat` | NONE | none | Custom. Proves the link is up. Report `FINISHED`; keep only the latest one in `actionStates`. |
| `startPause` | HARD | none | Stops as soon as safely possible and holds. Lamps off. Sets `paused` true. `FINISHED` once stopped. |
| `stopPause` | NONE | none | Ends the FMS's pause. The robot resumes the order where it left off, unless its pause button is also holding it (Pause button). |
| `cancelOrder` | NONE | none | See Orders. `FINISHED` once stopped and the order is cleared. |
| `startIrradiation` | NONE | `duration_s` (number, at least 1.0) | Custom. Lamps on for that long, if every interlock allows (see Safety). `RUNNING` while the lamps are on, `FINISHED` when the time is up, `FAILED` if an interlock refused it, or if an interlock or `stopIrradiation` cut it short. A second `startIrradiation` while the lamps are on is `FAILED`; the first carries on. The lamps must show `ON` in `lampState` within 10 s, or the FMS fails the mission. |
| `stopIrradiation` | NONE | none | Custom. Lamps off now. `FINISHED`; the `startIrradiation` it cuts short is `FAILED`. |
| `startCharging` | NONE | none | Restarts charging when the robot is already docked. |
| `stopCharging` | NONE | none | Stops charging; the robot stays docked until its next order. |
| `initPosition` | NONE | VDA 5050 standard: `x`, `y`, `theta`, `mapId`, `lastNodeId` | Resets localisation to that pose. `FAILED` if it cannot localise there. Sent when an operator sets a robot's position on the FMS's live map. |
| `downloadMap` | NONE | `mapId`, `mapVersion`, `sequence` (number), `mapHash`, `mapDownloadLink`, `signature` (all others strings) | See Maps. `RUNNING` while downloading, `FINISHED` once stored and checked. |
| `enableMap` | NONE | `mapId` | See Maps. |
| `captureImage` | NONE | `imageId` (string), `reason` (`operator` or `blocked`), `maxWidth` (number, pixels, default 1280) | Custom (proposed 18 December 2026). Takes one still picture with the robot's camera, people blurred, and uploads it (Camera, below). `RUNNING` while it does, `FINISHED` once the FMS has answered 200, `FAILED` with the reason in `resultDescription` otherwise. Does not stop or slow the robot. |

### Pause button

A person at the robot can pause it with its pause button; the robot stops as for `startPause`, lamps off, and sets `paused` true.

- **Only the button resumes a button pause:** a person paused it while standing beside it, so it must not move off because someone elsewhere pressed resume. A second press resumes it. `stopPause` from the FMS does not.
- **Two pauses, both released:** while both the FMS (`startPause`) and the button hold the robot, it resumes only when both are released.
- **Reported:** `paused` is true while either holds it, and the information entry `pause` says which (below). The FMS shows an operator a robot paused at the robot as such, and gives it no new work.

Reserved for later top modules: `startAirTreatment` and `stopAirTreatment` (custom, parameters to be agreed).

### Camera

Proposed 18 December 2026 (Darren; DOC-0014, Seeing what a robot's camera sees). An operator or administrator can see a still picture from a robot's camera, to see what is in front of it before walking over. There is no video, audio or recording. Each robot has one camera, a Stereolabs ZED 2i, placed by the robot's designer.

- **Asked for by** the FMS: when a person presses **What it sees**, once a second for up to 60 s while they **Watch**, and, where the site has it turned on, once when the robot reports `pathBlocked` or `stuck` (at most once a minute per robot). Each with a new `imageId`, sent only to that robot.
- **People blurred, on the robot, always:** the robot finds people with the camera's person detection and blurs each one whole, not only faces, generously (the person's box with a margin, or its mask grown), before the picture leaves the robot. **It fails closed:** if person detection is not running or has failed, it sends no picture and reports `FAILED` "person detection not ready", never an unblurred picture.
- **The picture:** the left camera's rectified image, scaled to at most `maxWidth` pixels wide, as a JPEG of at most 1 MB. The robot may add a strip along the bottom with the distance to the nearest obstacle straight ahead. It keeps no copy.
- **Upload:** HTTPS POST to `/api/fleet/images/{imageId}/`, `multipart/form-data` with the field `image` (the JPEG) and optionally `x`, `y`, `theta` (where the robot was, map frame), using the robot's FMS API token as for map downloads and scan grids. The FMS answers 200 with `{"imageId", "status": "received"}`, also to the same picture sent again; 400 with `detail` if it cannot take it (not a JPEG, too big, an `imageId` it did not ask for, or one it has given up on). If the upload gets no answer, a 5xx, 408 or 429, the robot tries twice more, 5 s apart, then reports `FAILED` "upload failed". Any other 4xx (such as 400) is final: the robot does not try again, and reports the same.
- **Refused** (`FAILED`, with these words): "no camera", "camera fault", "person detection not ready", "camera not allowed here" (the robot is in a `no_camera` zone, judged from its own pose, or is not localised on a map that has any), "imageId missing" (missing or empty), "upload failed".
- **No-camera zones:** see What the robot does with zones. The robot still uses its camera to drive there; it only refuses pictures.
- **In the FMS:** pictures are kept 24 hours (a setting) and then deleted; every request and every view is in the audit log; only operators and administrators (a capability) can ask for or see one. Built on 19 December 2026; the FMS's simulated robots answer `captureImage` with a drawn picture.

### Repeated commands

Messages go at QoS 0 and can be lost, so the FMS repeats what matters, and the robot must take a repeat calmly.

- **Same** `actionId`**, not run twice:** the robot remembers every `actionId` of its current order, and every instant `actionId` it has had in the last 60 s. An action with an `actionId` it already holds is not started again; the robot keeps reporting the state it already has. This covers the stitching node repeated in each order update, a repeated `cancelOrder`, and a repeated map push.
- **Same order update, ignored:** an update whose `orderUpdateId` is not higher than the one held is ignored (Orders).
- **What the FMS repeats:**

| Command | Repeated | Until |
| --- | --- | --- |
| `fmsHeartbeat` | Every 1 s, new `actionId` each time | Always, to every registered robot |
| `cancelOrder` | Every 2 s, same `actionId` | The robot is stopped with no nodes left |
| `startPause` (fleet stop) | Every 1 s, new `actionId` | The operator resumes; a repeat while paused finishes at once |
| Order update | Every 2 s, same `orderUpdateId`; nothing newer until it is shown | `state.orderUpdateId` shows it |
| `downloadMap` and `enableMap` | Every 30 s, same `actionId`s | `agvPosition.mapId` shows the new map |

- `actionStates` **size:** order actions stay until the order is replaced. Instant actions other than the heartbeat stay for at least 10 s after they finish and are then dropped, so `state` does not grow without limit.

## State

The robot publishes `state` at least twice a second, at once on any change (a node reached, an action's status, an error, charging starting or stopping, the lamp), and no more than 10 times a second. The FMS marks a robot offline after 2.5 s without any valid message from it: `state`, `visualization`, `factsheet` or `connection` `ONLINE` all count, `mapChanges` does not. The robot must not rely on `visualization` to stay online: it is `state` the FMS works from.

| Field | Required | Rule | FMS reads it for |
| --- | --- | --- | --- |
| `orderId`, `orderUpdateId` | Yes | The order held; empty string and 0 when there is none | Order taken, update taken |
| `lastNodeId`, `lastNodeSequenceId` | Yes | The last node reached | Progress, freeing space behind |
| `nodeStates`, `edgeStates` | Yes | What is left of the order, each with `released` | Order done, cancel done |
| `actionStates` | Yes | Every action of the current order, and recent instant actions (see Repeated commands) | Actions, pick and drop, charging, UV |
| `driving` | Yes | True while the wheels are moving | Order and cancel done |
| `paused` | Yes for this ICD | True after `startPause` or a pause button press | Stored; not yet acted on |
| `operatingMode` | Yes | `AUTOMATIC` when the FMS is in charge; `MANUAL` or `SERVICE` when a person is | See Recovery |
| `agvPosition` | Yes for this ICD | x, y, theta (−π to π), `mapId`, `positionInitialized`, `localizationScore` 0 to 1 | Position, map, localised |
| `velocity` | Recommended | vx, vy, omega | Live map |
| `batteryState` | Yes | `batteryCharge` 0 to 100 %, `charging`; voltage and health recommended | Charging decisions |
| `loads` | Yes for this ICD | One entry per occupied compartment, `loadPosition` = the compartment number as a string, `loadId` as picked | Checked. A drop that fails while `loads` still shows the load raises a critical alert, and that compartment gets no new load until `loads` no longer shows it |
| `errors` | Yes | See Errors | Error level |
| `safetyState` | Yes | `eStop` (`NONE`, `AUTOACK`, `MANUAL`, `REMOTE`), `fieldViolation` | Any `eStop` other than `NONE` is treated as a stop |
| `distanceSinceLastNode` | Recommended | Metres | Live map |
| `information` | Yes for this ICD | The entries below | UV, Wi-Fi |

The FMS rejects out-of-range values, such as a battery of 140 % or a heading of 7 radians: the whole message is dropped.

### Information entries

| infoType | infoReferences | When | FMS status |
| --- | --- | --- | --- |
| `lampState` | `lamp` = `"ON"` or `"OFF"` | Robots with a UV-C module, every state | Read today |
| `uvIrradiance` | `irradiance_w_m2` = number as a string, e.g. `"12.40"` | Robots with a UV-C module, every state | Stored today |
| `wifi` | `rssi_dbm` = number as a string, e.g. `"-61"`; `bssid` = access point MAC | Every state | Proposed, for the Wi-Fi coverage map |
| `pause` | `fms` = `"true"` or `"false"`; `button` = `"true"` or `"false"` | Every state while `paused` is true | Read |

All entries use `infoLevel` `INFO`. **Every** `referenceValue`**, in** `information` **and in** `errors`**, is a JSON string, as VDA 5050 defines it.** A number there makes the FMS drop the whole message.

## Other topics

### mapChanges (custom)

While the robot sees something that differs from its map, it sends change candidates at least every 1.5 s, for as long as it still sees it. The FMS decides what each one is: a passing obstacle, a shelf left in a corridor, a new wall, or a hazard that blocks the way at once. A thing in the robot's view that it stops reporting for 5 s is taken as gone.

| Field | Rule |
| --- | --- |
| header | As every message |
| `candidates` | At least one |
| `candidateId` | Stable while the robot keeps seeing the same thing |
| `observedAt` | UTC timestamp |
| `mapId` | The map the position is in |
| `geometry` | GeoJSON Point `[x, y]` in the map frame, metres |
| `extentM` | Radius, 0 to 50 m; 0.3 m if left out |
| `kind` | `obstacle` (the default), `free_space` (the map shows something that is gone), `localisation` (the scan does not match), or `hazard` (spill, drop-off, cable, a door that no longer opens) |
| `confidence` | 0 to 1 |

The FMS groups reports by kind and by position within 1 m; it does not yet use `candidateId`, `observedAt` or `confidence`. Robots send them anyway: they cost nothing and the FMS will use them.

### visualization

Position and velocity at 5 to 10 Hz, for the live map. Same `agvPosition` and `velocity` as `state`. It keeps a robot online, but the FMS takes no decision from it.

### connection

`ONLINE` once connected; `OFFLINE` before a clean disconnect; `CONNECTIONBROKEN` set as the MQTT last will, so the broker publishes it if the robot drops. All QoS 1, retained. The FMS marks the robot offline at once on `OFFLINE` or `CONNECTIONBROKEN`.

### factsheet

VDA 5050 factsheet, sent on connect and when the top module changes. `typeSpecification` and `physicalParameters` are required. The FMS records it today but does not act on it. It will read the fitted top module, needed by March 2027. Proposed field, in `typeSpecification`:

```json
"topModule": {"type": "transport", "compartments": 2, "compartmentsLock": true}
```

`type` is `transport`, `uv` or `none`. For `uv`, add `lampIrradianceWm2`.

## Maps

The FMS owns the map each robot drives on. A robot takes a new map only if the FMS signed it and its sequence number is newer than the one it holds, and switches only when idle.

### Map frame

Each floor has one map frame: x and y in metres, x to the right and y up as seen on the map, angles in radians anticlockwise from x, −π to π. Node positions, zones, `agvPosition`, `mapChanges` and `initPosition` all use it.

### mapId

A mapId names one version of one floor's map, such as `floor3-v7`. It is the FMS's: the robot stores and compares mapIds but never builds one or reads meaning into it.

### Steps

1. **Mapping:** a robot builds the occupancy grid with slam_toolbox. The grid (PNG or PGM plus its YAML) is imported into the FMS (or, proposed, comes straight from the robot: Scanning a floor), where people add the route graph, stations, zones, doors and lifts, then publish it.
2. **Push:** when a floor's current map changes (published, an approved map change, or a rollback), the FMS waits until each robot on that floor is idle or parked, and gives it no new work until it has the map. Then it sends `downloadMap`. Once the robot reports it `FINISHED`, the FMS sends `enableMap`. Each repeats every 30 s, unchanged, until the robot answers it.
3. **Check:** the robot verifies `signature` (Ed25519, base64) over the text `mapId|sequence|mapHash`, using the FMS public key it was given when provisioned. It refuses a bad signature or a sequence not newer than its own with `mapDownloadRefused`. A rollback gets a new, higher sequence too.
4. **Fetch:** `mapDownloadLink` is a path on the FMS, such as `/api/map/versions/41/package/`. The robot fetches it with HTTPS GET from the FMS address it was given when provisioned, sending its FMS API token as `Authorization: Token <token>`. The robot checks that the package matches `mapHash`.
5. **Enable:** `enableMap` with the same `mapId`. Refused with `mapEnableRefused` if the robot is not idle or has not downloaded that map. Once enabled, `agvPosition.mapId` shows the new map.
6. **Refusals:** when the robot reports `downloadMap` or `enableMap` `FAILED`, the FMS shows an operator an alert with the robot's `errorDescription`, then starts the push again after 30 s with new `actionId`s.
7. **First map:** a robot with no map, or a map of another floor, is sent its floor's current map like any other, and gets no work until it has it.

### The map package

The package is JSON:

| Field | Holds |
| --- | --- |
| `mapId`, `mapVersion` | As in `downloadMap` |
| `mapHash` | As in `downloadMap` |
| `sequence`, `signature` | Present only while this is still the floor's current map; the robot uses the values from `downloadMap` |
| `grid.png_base64` | The occupancy grid: an 8-bit greyscale PNG, base64. Cells are 0 occupied, 254 free, 205 unknown (ROS `map_server`'s own values). Row 0 is the top of the map. Empty when the version has no grid |
| `grid.resolution_m` | Metres per cell |
| `grid.origin` | `[x, y, theta]`: the map-frame position of the bottom-left cell, as in a ROS map YAML |
| `graph.format` | `fleet-route-graph/1` |
| `graph.nodes` | `key`, `x_m`, `y_m`, `kind` (`waypoint`, `station`, `passing`, `door`, `lift`), `station` (name or null). `key` is the `nodeId` orders use |
| `graph.edges` | `from`, `to` (node keys), `width_m`, `max_speed_mps`, `one_way` |
| `graph.zones` | `name`, `kind`, `polygon` (GeoJSON Polygon, map frame), `parameters` |
| `graph.stations` | `name`, `kind` (`charger`, `pickup`, `dropoff`, `parking`, `swap`), `node` (the key of its node), and its docking pose `x_m`, `y_m`, `theta_rad` (the heading the robot faces when docked). Fixed when the version is published |

A station's node is where the robot arrives; its docking pose is where `finePositioning` takes it, which may be a little way off the node. Stations are part of the hash, like the rest of the graph.

To load the grid into Nav2's map server, write a YAML beside it with `resolution` and `origin` from the package, `negate: 0`, `occupied_thresh: 0.65`, `free_thresh: 0.196` and `mode: trinary`.

### What the robot does with zones

| Zone kind | Parameters | Robot |
| --- | --- | --- |
| `keep_out` | none | Never drives inside, also when getting round something in a corridor (Nav2 keepout filter). A released edge whose line, in its lane, comes within 0.33 m of one (half the robot's width and a little padding) is not driven: the robot stops at the node before it and reports `pathBlocked` at once |
| `slow` | `max_speed_mps` | Keeps to that speed inside (Nav2 speed filter), as well as the edge's `maxSpeed` |
| `no_stop` | none | Does not stop or hold inside, except for safety. The FMS puts no hold, parking or end of release inside one |
| `one_way` | as set | Nothing: the FMS keeps traffic one way through its edges |
| `uv_prohibited` | none | Refuses `startIrradiation` while any part of the robot is inside, as well as the FMS's own check |
| `uv_permitted` | none | Nothing: for the FMS's planning |
| `no_camera` | none | Refuses `captureImage` while it is inside, by its own pose, or while it is not localised on a map with any such zone (`FAILED` "camera not allowed here"). Still uses the camera to drive. Drawn where each client says: patient rooms, bathrooms, theatres (proposed 18 December 2026) |

A zone kind the robot does not know is ignored and logged. New kinds are added to this table first.

### Keys and hash

- **Public key:** `GET /api/map/signing-key/` returns `{"algorithm": "Ed25519", "public_key": ...}`. It is loaded onto each robot when it is provisioned, not fetched at run time.
- **Hash:** `mapHash` is the SHA-256 (hex) of a JSON text built from the grid's own SHA-256, the resolution, the origin and the graph, with keys sorted. Rebuilding it outside the FMS means matching Python's JSON spacing and number formatting exactly, so the FMS publishes test vectors with each ICD version: packages, the exact JSON text and the expected hash, in `docs/icd/map-hash-vectors.json` in the FMS repository.

### Scanning a floor (proposed)

Proposed 16 December 2026, not yet agreed. Today a floor's occupancy grid is made outside the FMS and uploaded by hand: someone drives a robot round the floor with slam_toolbox running, saves the map on the robot, copies the two files off and uploads them. This proposal lets the FMS run the scan with a robot, so that no files change hands. Uploading stays as a second way in: for scans made elsewhere, other makes of robot, or when the link is poor.

**Who drives:** on a floor it has never seen, the robot has no map, so the FMS cannot send it orders. It either explores on its own or a person drives it. The FMS starts and finishes the scan and shows its progress, but never steers the robot: on a floor not yet surveyed, Wi-Fi dead spots are unknown, steering through the FMS adds delay, and the person beside the robot is the one who can see what it is about to do. The person may send it a goal from the FMS (`exploreToward`, `returnToStart`): the robot plans and drives there itself, as it does when exploring, and the joystick still takes over at any time.

**One link, Wi-Fi:** the person carries the FMS's live view on a tablet over the site's Wi-Fi, as any other FMS screen. There is no second link to the robot for scanning (Bluetooth, a cable, or the robot's own hotspot): the FMS is on a server, not with the person, so a local link reaches the person's tablet but not the FMS, and in a dead spot the tablet is out of Wi-Fi too; a cable would catch under the wheels; and many sites do not allow their own access points beside the site's. The joystick is the only direct link, and it is for taking over, not for the FMS.

**Two modes:**

- `explore`: the robot maps the floor on its own. slam_toolbox builds the grid; an exploration node (such as m-explore, the ROS 2 port of explore_lite) finds the edges between known and unknown space and sends Nav2 to each in turn, until none is left. A person stays with it, with a joystick paired to the robot, and can take over at any time.
- `drive`: a person drives the robot with the joystick the whole time. For floors where exploring is not safe or not allowed, and for filling in what `explore` missed.

**Supervised, always.** In both modes the robot moves only while its joystick is connected to it. The joystick connects to the robot directly, not through the FMS, so a person with it is always within range. If the joystick drops out, the robot stops and holds until it is back. When it is back the robot still does not move on its own: it waits for the person to move the stick or press resume. In `explore`, moving the stick pauses exploring and the person drives; exploring resumes when they press resume on the joystick or in the FMS. The pause button and `startPause` work as always.

**What a 2D lidar misses**, and why the person stays with it on a first scan: glass walls and doors, table tops and other overhangs, low objects, and stairs and drop-offs. Sensors that see these, such as cliff sensors or a depth camera, are Alex's choice and would let `explore` run with less supervision. With no map yet there are no `keep_out` zones either, so rooms the robot must not enter are closed off, or the person stops it.

#### Messages

| Message | Kind | Parameters or fields | What happens |
| --- | --- | --- | --- |
| `startMapping` | Instant action, custom | `scanId` (string), `mode` (`explore` or `drive`), `maxSpeed_mps` (number, default 0.5), `maxDuration_s` (number, default 7200); optional `x`, `y`, `theta` (numbers: where the robot stands, in metres and radians); optional `fromMap` (string: a `mapId`, for a re-scan, below; then no `x`, `y` or `theta`) | The robot must be idle, with no order, and its joystick connected; with `fromMap`, also localised on that map (`FAILED` otherwise, saying why). It puts its current map aside, starts slam_toolbox from where it stands (with `x`, `y` and `theta` as its starting pose, so the scan comes out in that frame; at 0, 0, 0 without them), sets `operatingMode` `TEACHIN` (VDA 5050's mode for a robot being taught, such as mapping, with a person supervising) and takes no orders until the scan ends. `RUNNING` for the whole scan; `FINISHED` once the grid has been uploaded; `FAILED` if it cannot start (`errorDescription` says why), or if the scan is thrown away. At `maxDuration_s` the robot stops, keeps its grid and reports `scan` `phase` `timeUp`; it does not end the scan itself, and waits for `stopMapping` from the person with it (`keep` true or false). |
| `resumeExploring` | Instant action, custom | `scanId` | In `explore`, starts exploring again after the joystick, a pause or a goal stopped it, including once a dropped joystick is back (`held`). `FAILED` in `drive`, and in `lowBattery` or `timeUp`. |
| `exploreToward` | Instant action, custom (proposed 17 December 2026) | `scanId`, `x`, `y` (numbers, metres, in the scan's frame: the frame `scanMap`'s grid is in) | In either mode. The robot stops exploring, plans with Nav2 on the map so far (unknown space allowed) and drives to the point, mapping as it goes; `scan` `phase` is `travelling`. If the point is in a wall or unknown space it cannot reach, it goes as close as it can, within 1 m. On arrival: in `explore` it carries on exploring from there, nearest edges first; in `drive` it stops, `phase` `waiting`. `RUNNING` on the way, `FINISHED` on arrival, `FAILED` (with the reason in `resultDescription`) if there is no way there, the person moves the joystick, or another goal, `resumeExploring` or `stopMapping` replaces it. |
| `returnToStart` | Instant action, custom (proposed 17 December 2026) | `scanId` | In either mode. The robot drives back to where the scan started, facing as it started (the `x`, `y` and `theta` of `startMapping`, or 0, 0, 0), through mapped space only; `phase` `travelling`, then `waiting`. Coming back over known ground lets slam_toolbox close the loop, and it brings the robot back to the person. It then waits for `resumeExploring`, a goal, the joystick or `stopMapping`. `RUNNING`, `FINISHED` and `FAILED` as for `exploreToward`. |
| `stopMapping` | Instant action, custom | `scanId`, `keep` (boolean) | Stops the robot. With `keep` true, it saves the grid and uploads it (below); with `keep` false, it throws the scan away. Either way it then goes back to the map it had, or to none, and `operatingMode` returns to what it was. |
| `scan` | Information entry, custom, in `state` | `infoReferences`: `scanId`, `phase` (`exploring`, `driving`, `travelling`, `waiting`, `explored`, `held`, `lowBattery`, `timeUp`, `saving`, `uploading`), `area_m2` (mapped so far), `distance_m` (driven), `frontiers` (edges left to explore) | Sent with every `state` while a scan runs. `explored` means exploring found nothing left: the robot stops and waits for `stopMapping`, so the person can drive it into anything it missed. `held` means the joystick dropped out, and stays until the person moves the stick or presses resume, even once the joystick is back. `lowBattery` means the battery reached the scan reserve (Battery, below): the robot stops exploring and goes no further on its own, but the person may still drive it until the cut-off. `timeUp` means `maxDuration_s` was reached: the robot stops and waits for `stopMapping`; the joystick still moves it. The FMS shows each with what to do next. `travelling` means going to a goal from the FMS; `waiting` means stopped at one, until told what next. |
| `scanMap` | Topic, custom: `uagv/v2/{manufacturer}/{serialNumber}/scanMap` | `scanId`, `grid` (as the map package's `grid`: `png_base64`, `resolution_m`, `origin`), `agvPosition` | The map so far, every 5 s while a scan runs, at no finer than 0.1 m a cell to keep it small. QoS 0, not retained: a lost one is replaced 5 s later. The FMS shows it live. |

**Starting pose:** the person starting a scan may mark on the floor's plan where the robot stands and which way it faces. The FMS sends that as `x`, `y` and `theta`, so the grid comes out in the floor plan's frame, and a route graph already drawn on the plan lines up with it, give or take how well the plan was placed and marked. Without them the grid's frame starts wherever the robot stood.

**Re-scanning a floor that has a robot map** (proposed 18 December 2026, Darren). A first scan, as above, starts from nothing: it is for a floor with no robot map yet (a floor plan does not count: a robot cannot localise on a picture). A floor that has a robot map, scanned or uploaded, is re-scanned instead, taking the map as right and finding what has changed:

- The FMS sends `startMapping` with `fromMap`, the floor's current `mapId`, and no `x`, `y` or `theta`. The robot must be on that map and localised, as for any order. It starts slam_toolbox at its localised pose in that map's frame, so the new grid lines up with the current one, give or take its localisation (centimetres, not the degrees a marked pose can be out). If it has a saved pose graph for that map it may carry on from it instead. Its `state` keeps `mapId` as `fromMap` throughout, since the grid is in that map's frame (a first scan reports `mapId` `""` from `startMapping` until the scan ends).
- Everything else is as for a first scan: the modes, the joystick, the goals, `scan`, `scanMap`, `stopMapping` and the upload. A re-scan may cover only part of a floor: the person finishes when the part that changed is done.
- After `stopMapping`, either way, the robot goes back to the map it had (`fromMap`) and localises on it again, where it stands, without being told where it is by the FMS or a person (its own last pose from the scan, in that map's frame, is its starting guess); `operatingMode` returns to `AUTOMATIC`. Until it is localised again it reports `positionInitialized` false and is given no work.
- **Back on the route graph** (18 December 2026, Darren): a scan ends wherever exploring stopped, which may be more than 1.0 m from any node, and the FMS gives no order, and pushes no map, to a robot that is not at a node. So after `stopMapping` (either way), once it has localised on its map, the robot drives itself to the nearest node of that map's route graph, through free space on the map, before it hands back: only then does it report `operatingMode` `AUTOMATIC`, with `lastNodeId` that node. Until then it stays `TEACHIN`, with `scan` phase `travelling`. If no node can be reached, it hands back where it stands, without `lastNodeId`, and the FMS shows it as not on the route graph for a person to move. Separately, an idle robot with no `lastNodeId` that comes within `allowedDeviationXY` (1.0 m) of a node takes that node as its `lastNodeId`. A first scan on a working robot does this once it has been given `initPosition`. Found in the Grid hall blind re-scan, which ended 1.3 m from node G12_22.
- **In the FMS** (built 18 December 2026): it compares the uploaded grid with the current map, only where the scan saw (cells it left unknown are not changes), first lining the scan up with the map (the turn, within 2°, and shift, within 0.4 m, that fits its walls best: a robot localised a degree out turns its whole grid) and then allowing 0.2 m for the two grids not agreeing to the cell, and lists the differences on the draft: new walls or objects, and ones gone, each drawn on the map with its size and the route graph edges and nodes it comes near, to accept or reject. The draft's grid is the current map with the accepted differences. Area the scan saw beyond the current map, or where it has nothing, is counted but not added. A draft takes a re-scan only while its grid is still the current map's. The person starting a scan on a floor with a published map gets a re-scan; a first scan there is still possible, for a floor rebuilt, but must be chosen.
- A first scan on a working robot (no `fromMap`) reports `mapId` `""` while it lasts. Afterwards the robot is back on its old map but its last pose is in the new scan's frame, not the map's, so it reports `positionInitialized` false until it is given `initPosition` (Nitro, 18 December 2026).

**Upload:** on `stopMapping` with `keep` true, the robot saves the map as ROS `map_saver` does (YAML and PGM, the same files the Maps page takes today) and sends them with HTTPS POST to `/api/map/scans/{scanId}/grid/`, using its FMS API token as for map downloads. It sends them as `multipart/form-data` with the fields `yaml` (the YAML), `image` (the PGM or PNG) and, optionally, `pose_graph`: slam_toolbox's saved pose graph, so that a later scan of the same floor can carry on from this one. slam_toolbox's `serialize_map` writes two files (`.posegraph` and `.data`); the robot sends both in one uncompressed tar, at most 50 MB. If the link is down, the robot keeps the files and tries again every 30 s; they can still be copied off the robot and uploaded by hand. The FMS answers 200 with `{"scanId", "status": "done", "version"}`, also to the same files sent again; 400 with `detail` saying why when it cannot take them (a grid it cannot read, or a scan thrown away or already done with another grid).

**Link loss during a scan:** unlike `AUTOMATIC`, losing the FMS does not hold the robot, because the person with the joystick, not the FMS, is supervising it, and the scan is how the dead spots are found. The robot keeps mapping and sends its `scanMap` and `state` again when the link comes back.

**Battery:** the scan reserve is 15 % of the battery, a robot setting above its cut-off, to be set once the real battery is known. At or below it the robot stops exploring, takes no goals and reports `scan` `lowBattery`; the person drives it back with the joystick, since there is no map of the chargers yet. At the cut-off itself `batteryEmpty` stops it, as on any other job (Errors), and the phase stays `lowBattery`. A scan of a large floor can be done in parts: finish one, charge, and carry on from the saved pose graph (open items).

#### In the FMS (built 16 December 2026)

- On a floor's draft version: **Scan with a robot**, choosing an online, idle robot standing on that floor and the mode. The FMS records who started it, when, and with which robot.
- A live view for the person, on a tablet: the map growing, the robot's position, the edges still to explore, and the Wi-Fi signal along the way. That last one gives a first coverage map of the floor for free (Timing and link loss, Weak Wi-Fi zones).
- **Finish** or **Throw away**. The uploaded grid goes into the draft version, the version's checks run, and people add the route graph, stations, zones, doors and lifts as for an uploaded grid.
- The check's message becomes: "No robot scan yet. Scan this floor with a robot, or upload a scan."
- The FMS's simulated robots scan too, revealing the scenario's own walls as they explore, so the flow can be tried without Gazebo. They stand in for frontier exploration by visiting the route graph's nodes, and `frontiers` counts the nodes left.
- The FMS sends `startMapping` and `stopMapping` again, unchanged, every 30 s until the robot reports them, as for map pushes; the robot ignores an `actionId` it has had. `resumeExploring` is sent once each time a person asks, with a new `actionId`.
- **FMS** (proposed 17 December 2026, built 20 December 2026): on the live view, tap the map so far and choose **Explore over there** (`exploreToward`), and a **Back to start** button (`returnToStart`); each sent once per tap, with a new `actionId`. The goal is drawn on the map until it is `FINISHED` or `FAILED`, and `FAILED` shows the robot's reason. The FMS sends no goal in `lowBattery` or `timeUp`, as for `resumeExploring`; Back to start included (Darren, 20 December 2026). Its simulated robots take both goals, along the floor's route graph. Built 19 December 2026: every `scan` phase is shown, with what to do next once the robot has stopped (`lowBattery`: drive it back, finish or throw away, then charge; `timeUp`: finish or throw away); the FMS does not send `resumeExploring` in `lowBattery` or `timeUp`; and its simulated robots stop at `maxDuration_s` and at the scan reserve as above. A phase the FMS does not know is left blank.

**Trying it first:** on the Nitro, in Gazebo, with Nav2 and slam_toolbox as they are today: explore the simulated floors and compare each grid with the walls it was drawn from. That shows how good an explored map is before any robot arrives in April 2027.

## Timing and link loss

A robot that loses the FMS finishes what was released to it, then holds; it never takes on new space by itself. The FMS keeps that robot's reserved space until it is back or an operator releases it.

| Seconds since the last message | FMS | Robot |
| --- | --- | --- |
| 0 to 1 | Sends `fmsHeartbeat` to every registered robot every 1 s | Sends `state` every 0.5 s or less |
| 2.5 | Marks the robot offline; plans other robots around its reserved space | Carries on along released edges |
| 3 (no heartbeat) | Keeps the robot's reservations | Finishes to the next node and holds; UV-C lamps off; no new order or lamp cycle |
| Link back | Marks it online on the first valid message and carries on from the state it reports | Sends `state` at once; carries on along the path already released; the FMS releases more as usual |

- **Only the heartbeat counts:** the robot's 3 s timer restarts on every `fmsHeartbeat`. An order or other instant action does not count as a heartbeat.
- **No buffering of old state:** on reconnect the robot sends its current state at once, not a replay of what it missed. The FMS needs where the robot is now. Logs kept while offline are uploaded separately for diagnosis, outside this interface.
- **Thresholds:** 2.5 s and 3 s are fixed here. They are tuned during test-ground trials, and both sides change together.

### Weak Wi-Fi zones (proposed)

The FMS marks nodes and edges where dropouts are likely, from the `wifi` information entry and from site surveys. Through a marked zone, it releases the path to the first node beyond it with good coverage. The robot then finishes that released path without a link and holds only outside the zone. The FMS shows a robot that goes quiet in a marked zone as an expected dropout, raising a fault only if it does not reappear in time. Hold, parking and charging nodes go only where coverage is good. UV-C lamps still go off on link loss.

### Lifts (proposed)

The same rule applies to a lift: before the robot enters, the FMS releases the whole hop (in, ride, out, and the first hold node clear of the doors). Without a link the robot completes it and holds outside the car, never inside. How the FMS calls and holds the lift depends on each lift. Many Australian lifts cannot be wired to the FMS, so this part is designed for each site when its lift is known.

## Safety and UV-C interlocks

Safety never depends on the link: the robot stops itself and turns its lamps off whatever the FMS says. The FMS adds conditions of its own on top and never overrides the robot's.

### Robot side (always)

- **Stops in hardware:** the e-stop button cuts the motors' power, and the bumpers trigger the motor drivers' own quick-stop inputs. Neither needs the Orin Nano or its software to be working. The Orin Nano also reads both, only to report them.
- **Stops in software:** the lidar protective fields and the speed limit run on the Orin Nano. The lidar is not safety-rated, so these are not safety-rated functions, and they do not work if the Orin Nano or its software fails.
- **Reporting:** the robot reports its stops in `safetyState` (`eStop`, `fieldViolation`) and as errors, whichever way they are made.
- **Reset by a person:** after an e-stop, a bump or being switched on, the robot stays stopped, in hardware, until a person presses its reset button. Releasing the e-stop button or the bumper is not enough.
- **Waiting for reset, e-stop or switched on:** `eStop` is `MANUAL` while the e-stop is pressed and until the reset, so a robot that has just been switched on reports `MANUAL` too.
- **Waiting for reset, bump:** `bumperContact` is reported from the bump until the reset, also after the bumper is released or the robot's software restarts. A bump on its own leaves `eStop` `NONE`, so that staff see it was a bump. If both apply, the robot reports both.
- **Moving after a reset:** after any reset the robot beeps, then waits 5 s before it moves by itself, whatever the FMS has sent. It may take an order in that time. The 5 s is a starting value, to be tuned on the real robot.
- **Lamp interlocks:** the lamps may be on only while every one of these holds: an FMS heartbeat within 3 s; no person detected; lamp healthy; battery above the lamp reserve; not paused; not e-stopped; `operatingMode` `AUTOMATIC`; no part of the robot inside a `uv_prohibited` zone. All of them are checked when `startIrradiation` arrives and the whole time the lamps are on.
- **Lamp reserve:** 20 % of the battery. At or below it the robot refuses `startIrradiation`, and turns lamps that are on off. The FMS keeps its own reserve for UV-C robots above this, so that it never sends a clean the robot would refuse or cut short: it gives a robot a clean only if it expects at least 25 % left at the end of the lamp time.
- **No restart by itself:** when an interlock turns the lamps off, the irradiation is over and `startIrradiation` is `FAILED`. The lamps never come back on by themselves; the FMS must send `startIrradiation` again. The robot reports `startIrradiation` `FAILED` if any interlock fails when it is asked.
- **Why:** whenever `startIrradiation` is `FAILED`, refused or cut short, the robot says which interlock or what else ended it in that action's `resultDescription`, in words for staff, e.g. "a person is detected near the robot". The FMS shows those words in the mission's failure and its alert, as they are, and never acts on them.
- **Telemetry:** `lampState` and `uvIrradiance` in every state, so the FMS can see the lamp is really off.

### FMS side

- **Before** `startIrradiation`**:** the robot is online with fresh state, it is on the mission's station, and that station is outside every UV-prohibited zone.
- **During:** if the lamps do not show `ON` within 10 s, or go off before the time is up, whatever turned them off, the FMS fails that UV mission and does not try again by itself. If it could not follow the robot at the time (link lost, fleet stop), it does so once it can again, and does not count the time in between as lamp time.
- **Fleet stop:** an operator's fleet stop, for the whole site or chosen floors, sends `startPause` (HARD) to every robot there, repeated every second while it lasts, and `stopIrradiation` to every robot whose lamps show on. Resuming, per robot or per floor, sends `stopPause`.
- **Zone changes:** any change to a floor's zones needs a second person, other than the one who edited it, to publish it before it reaches robots. A rollback to an earlier map that loosens zones (removes or shrinks a keep-out, UV-prohibited, no-stop or one-way zone, makes a slow zone faster or smaller, or grows a UV-permitted area) needs a second person to confirm it too; one that only tightens goes through at once.

## Errors

The robot reports each problem in `state.errors` for as long as it lasts, and takes it out as soon as it is over. The FMS acts on `errorLevel`, not on `errorType`; the type and description are for the people reading them.

- `FATAL`**:** the robot cannot carry on without help. The FMS gives it no new work and raises a fault alert. Missions it had not yet loaded go to other robots; missions already loaded stay with it until it recovers. A mission that was irradiating fails as soon as the FMS sees the lamps off (Safety and UV-C interlocks, FMS side), as they never come back on by themselves. The FMS treats an `eStop` other than `NONE` and `positionInitialized` false the same way.
- `WARNING`**:** the robot can carry on, or the FMS can work around it.

| errorType | Level | When | Cleared |
| --- | --- | --- | --- |
| `bumperContact` | FATAL | A bumper was pressed, or the robot is still waiting for its reset after one was | By a person on the robot, after checking (reset button); not by the bumper's release |
| `localisationLost` | FATAL | `positionInitialized` false or the localisation score below threshold | Once localised again, by itself or after `initPosition` |
| `navigationDown` | FATAL | The robot's navigation software is not running or not active (it crashed, or is restarting), so the robot cannot drive. Reported within 5 s, not as `stuck` | By itself, once navigation has been active for 10 s without a break and the robot is localised |
| `lampFailure` | FATAL | A UV-C lamp or its sensor has failed | By maintenance, in `SERVICE` mode |
| `batteryEmpty` | FATAL | Below the cut-off; the robot cannot move | Once charged above the cut-off |
| `stuck` | WARNING | Released path, not paused, not blocked, and no progress along it for 30 s (localisation or drive trouble, a wheel caught) | When it moves along the path again |
| `pathBlocked` | WARNING | Something has been in the way on a released edge for 5 s and it cannot pass inside the corridor, or it cannot return to its last node; or, as soon as it is released, an edge goes into a `keep_out` zone (the robot holds at the node before it, and `stuck` does not follow); description says what | When the way is clear or a new order (or `cancelOrder`) takes it elsewhere |
| `noRouteError` | WARNING | The order does not start where the robot is | With the next order taken |
| `validationError` | WARNING | An order or instant action is not valid against the JSON Schemas (a required field missing, a wrong type, or not JSON); it is refused whole, and nothing in it is taken | With the next order taken |
| `orderError` | WARNING | A new order arrived while another is running, or while not `AUTOMATIC` | With the next order taken |
| `orderUpdateError` | WARNING | The update does not start at the last released node | With the next update or order taken |
| `chargingNotPossible` | WARNING | `startCharging` when not docked on a charger | With the next order taken |
| `mapDownloadRefused` | WARNING | Bad signature, old sequence, the download failed, the package is malformed, or it does not match its hash | With the next map taken |
| `mapEnableRefused` | WARNING | Not idle, or that map was not downloaded | With the next map taken |

- **Description:** each error carries an `errorDescription` in plain English that an operator can act on.
- **References:** add `errorReferences` with the `nodeId`, `edgeId` or `actionId` concerned where there is one. Values are strings.
- **New types:** the robot team may add types. They are listed here before they are sent, with their level and how they clear.

## Recovery

### Start-up

1. The robot stores its pose and `mapId` whenever it stops, and on shutdown.
2. On start-up it loads that map and pose and checks the pose against its scan. If they match (score at or above the localisation threshold), it reports `positionInitialized` true and is ready for work.
3. If they do not match, it reports `positionInitialized` false and `localisationLost`. An operator sets its position on the FMS's live map, which sends `initPosition`. A person may instead drive it to a known node in `MANUAL` mode and set it there.
4. It then connects (Transport, Reconnect) and the FMS takes it from the state it reports.

### Back to work after an error

The FMS gives a robot work again by itself, with no operator step, once all of these hold: no `FATAL` error, `eStop` `NONE`, `positionInitialized` true, `operatingMode` `AUTOMATIC`, and state fresh. Missions that stayed with the robot carry on.

After a reset the FMS may therefore send work at once; it is the robot that beeps and waits before it moves (Safety and UV-C interlocks, Robot side).

### Navigation software down

- When its navigation software stops, the robot stops, reports `navigationDown` and drops its order as on a takeover (Manual and service modes): every action of that order not yet done is `FAILED`, and it keeps the order's `orderId`. It never drives on with that order, even once navigation is back.
- The robot restarts its navigation software by itself. Once the error clears it is idle and takes new orders.
- A transport whose load is aboard stays with the robot, and the dropped actions do not count as a failed pick or drop. Once the robot is back, the FMS sends what is left of the job as a new order from the robot's node. Other missions are treated as for any `FATAL` error.

### Manual and service modes

- When a person takes a robot over, it reports `operatingMode` `MANUAL` (driving it) or `SERVICE` (maintenance). It refuses orders with `orderError` until it is back in `AUTOMATIC`, and keeps reporting `state` throughout.
- On a takeover the robot drops its order: it stops, reports every action of that order not yet done as `FAILED`, and keeps the order's `orderId`. Loads stay aboard and in `state.loads`.
- The FMS gives it no new work. It is to keep the node nearest the robot reserved as it moves, so other robots keep clear of it. FMS: to build (that reservation). What happens to a transport mission the robot had depends on the mode (decided 14 December 2026):
  - `SERVICE` (maintenance): the mission fails and staff are alerted. A load still aboard gets its own alert, and someone takes it off.
  - `MANUAL` (a person driving it, for example moving it out of a bed's way): the mission stays with the robot, and the actions dropped by the takeover do not count as a failed pick or drop. Once the robot is back in `AUTOMATIC`, the FMS sends what is left of the job again, as a new order from the robot's node: straight to the drop if the load is aboard. If the robot is not back in `AUTOMATIC` within 10 minutes, the FMS raises an alert, and the mission still waits for it.
  - Other missions (UV, charging, patrol) are treated as for a `FATAL` error.
- Back in `AUTOMATIC`, the robot must be within 1.0 m of a node; the FMS then sends work as normal. If it is not, it reports `noRouteError` on the next order and a person moves it.

## Message formats

### JSON Schemas

The FMS publishes a JSON Schema for every message in this ICD, both directions, generated from its own message models, with each ICD version, alongside the map hash test vectors. They are in `docs/icd/schemas/` in the FMS repository (`robot-to-fms/` and `fms-to-robot/`, one file per topic), with the test vectors beside them. Each schema's `$id` is an absolute name, `urn:fleet:icd:<direction>:<topic>` (for example `urn:fleet:icd:robot-to-fms:state`): a relative one breaks the schemas' internal references in jsonschema before 4.18, which Ubuntu 24.04 and ROS 2 Jazzy's test tools use. The robot team validates its messages against them in its own tests.

### Examples

Order with a pick (`orderUpdateId` 0: the first two nodes released, the third on the horizon):

```json
{"headerId": 57, "timestamp": "2027-04-12T03:15:07.250Z", "version": "2.1.0",
 "manufacturer": "TBD", "serialNumber": "AMR-0001",
 "orderId": "m1042-1", "orderUpdateId": 0,
 "nodes": [
  {"nodeId": "A3", "sequenceId": 0, "released": true, "actions": [],
   "nodePosition": {"x": 12.4, "y": 3.1, "mapId": "floor3-v7", "allowedDeviationXY": 1.0}},
  {"nodeId": "B3", "sequenceId": 2, "released": true,
   "nodePosition": {"x": 18.0, "y": 3.1, "mapId": "floor3-v7", "allowedDeviationXY": 0.1},
   "actions": [{"actionId": "m1042-pick", "actionType": "pick", "blockingType": "HARD",
     "actionParameters": [{"key": "lhd", "value": "1"}, {"key": "loadId", "value": "L-88"},
       {"key": "secured", "value": true}, {"key": "confirmTimeout_s", "value": 300}]}]},
  {"nodeId": "C3", "sequenceId": 4, "released": false, "actions": [],
   "nodePosition": {"x": 18.0, "y": 9.5, "mapId": "floor3-v7", "allowedDeviationXY": 0.5}}],
 "edges": [
  {"edgeId": "A3-B3", "sequenceId": 1, "released": true, "startNodeId": "A3", "endNodeId": "B3",
   "maxSpeed": 1.0, "corridor": {"leftWidth": 0.6, "rightWidth": 0.4, "corridorRefPoint": "KINEMATICCENTER"},
   "actions": []},
  {"edgeId": "B3-C3", "sequenceId": 3, "released": false, "startNodeId": "B3", "endNodeId": "C3",
   "maxSpeed": 0.5, "actions": []}]}
```

Instant actions, heartbeat and a lamp start:

```json
{"headerId": 9001, "timestamp": "2027-04-12T03:15:08.000Z", "version": "2.1.0",
 "manufacturer": "TBD", "serialNumber": "AMR-0002",
 "actions": [
  {"actionId": "hb-9001", "actionType": "fmsHeartbeat", "blockingType": "NONE", "actionParameters": []},
  {"actionId": "uv-77", "actionType": "startIrradiation", "blockingType": "NONE",
   "actionParameters": [{"key": "duration_s", "value": 600.0}]}]}
```

Map push (two messages: `enableMap` follows once `downloadMap` is `FINISHED`):

```json
{"actions": [{"actionId": "map-12-download", "actionType": "downloadMap", "blockingType": "NONE",
  "actionParameters": [{"key": "mapId", "value": "floor3-v8"}, {"key": "mapVersion", "value": "8"},
   {"key": "sequence", "value": 12}, {"key": "mapHash", "value": "9f2c…"},
   {"key": "mapDownloadLink", "value": "/api/map/versions/41/package/"},
   {"key": "signature", "value": "kQ3…=="}]}]}
```

```json
{"actions": [{"actionId": "map-12-enable", "actionType": "enableMap", "blockingType": "NONE",
  "actionParameters": [{"key": "mapId", "value": "floor3-v8"}]}]}
```

State while picking, UV-C module not fitted (header as above, fields abridged):

```json
{"orderId": "m1042-1", "orderUpdateId": 0, "lastNodeId": "B3", "lastNodeSequenceId": 2,
 "nodeStates": [{"nodeId": "C3", "sequenceId": 4, "released": false}],
 "edgeStates": [{"edgeId": "B3-C3", "sequenceId": 3, "released": false}],
 "actionStates": [{"actionId": "m1042-pick", "actionType": "pick", "actionStatus": "RUNNING"},
   {"actionId": "hb-9001", "actionType": "fmsHeartbeat", "actionStatus": "FINISHED"}],
 "driving": false, "paused": false, "operatingMode": "AUTOMATIC",
 "agvPosition": {"x": 18.02, "y": 3.09, "theta": 1.571, "mapId": "floor3-v7",
   "positionInitialized": true, "localizationScore": 0.93},
 "velocity": {"vx": 0.0, "vy": 0.0, "omega": 0.0},
 "batteryState": {"batteryCharge": 71.5, "charging": false},
 "loads": [{"loadId": "L-31", "loadPosition": "2"}],
 "errors": [],
 "safetyState": {"eStop": "NONE", "fieldViolation": false},
 "information": [{"infoType": "wifi", "infoLevel": "INFO",
   "infoReferences": [{"referenceKey": "rssi_dbm", "referenceValue": "-61"},
     {"referenceKey": "bssid", "referenceValue": "a4:2b:b0:11:22:33"}]}]}
```

An error with a reference:

```json
{"errorType": "pathBlocked", "errorLevel": "WARNING",
 "errorDescription": "Trolley across the corridor; cannot pass inside the corridor.",
 "errorReferences": [{"referenceKey": "edgeId", "referenceValue": "B3-C3"}]}
```

mapChanges:

```json
{"headerId": 812, "timestamp": "2027-04-12T03:15:07.250Z", "version": "2.1.0",
 "manufacturer": "TBD", "serialNumber": "AMR-0001",
 "candidates": [{"candidateId": "c-41", "observedAt": "2027-04-12T03:15:07.100Z", "mapId": "floor3-v7",
   "geometry": {"type": "Point", "coordinates": [12.4, 3.1]}, "extentM": 0.6,
   "kind": "obstacle", "confidence": 0.9}]}
```

## Conformance testing

The robot software passes each stage against the real FMS before moving to the next. The FMS logs every message it refuses, with the reason, so each failure points at its field.

1. **Desktop:** robot stack in Gazebo on a desktop PC, talking to the FMS on a second PC over the office network. Alongside the FMS's own simulated robots.
2. **Orin Nano dev kit:** the same stack on the target computer, still in simulation, to check timing (state at 2 Hz under full load).
3. **First prototypes, by 30 April 2027:** 1 to 2 robots in the test grounds on real Wi-Fi.
4. **20 units, built by 31 July 2027:** the full fleet in the test grounds, then the 20-unit demo by 30 September 2027. The FMS's 7-day fleet run is repeated beforehand, about August 2027.

### The FMS's simulated robots

To be the reference, the FMS's simulated robots are brought into line with this ICD before desktop testing. FMS: to build. Where they differ today: state at 1 Hz and visualization at 2 Hz; no factsheet; `connection` `headerId` always 0; no `loads`; a new `candidateId` every second; the lamp does not check `uv_prohibited` zones; unknown instant actions reported `FINISHED`; order actions reported only on arrival, and left `WAITING` on cancel; `orderUpdateError` never cleared; no package fetch or hash check.

### Checks every stage repeats

- \[ \] Connect: `ONLINE`, factsheet, state at 2 Hz or faster; pull the network and see `CONNECTIONBROKEN` within 4 s; reconnect by itself
- \[ \] Every message valid against the JSON Schemas; reference values as strings
- \[ \] Order with updates: drives only on released edges, stays inside each corridor, holds at the end of what is released
- \[ \] Repeated update ignored; update from the wrong node refused with `orderUpdateError`; repeated actions (same `actionId`) not run twice
- \[ \] `pick` and `drop` with compartments: confirm button, a full compartment (`FAILED`), and no confirm within `confirmTimeout_s` (`FAILED`, compartment closed)
- \[ \] Dock and charge: `finePositioning` to a charger's docking pose by `stationName`, `startCharging`, `stopCharging`; an order off the charger ends the charge and undocks
- \[ \] Pause button: pauses; `stopPause` does not resume it; a second press does; both pauses held, both needed to resume
- \[ \] Speed: never above the lowest of edge, slow zone and own cap
- \[ \] Blocked: `pathBlocked` after 5 s unable to pass; `stuck` after 30 s with no progress
- \[ \] `startPause`, `stopPause`, `cancelOrder` mid-edge; back to the last node after the cancel, and `pathBlocked` when the way back is blocked
- \[ \] UV-C: `startIrradiation` with each interlock failing in turn; lamps never come back on by themselves; refused inside a `uv_prohibited` zone
- \[ \] Link loss: heartbeat stopped for 2 s (carries on), then 4 s (holds at the next node, lamps off); reconnect
- \[ \] Map push: good package taken; bad signature, old sequence and wrong hash refused; enable refused while busy; hash matches the test vectors; keep-out and slow zones obeyed, and an edge into a keep-out zone gets `pathBlocked` at once
- \[ \] Start-up: localises from its stored pose; `initPosition` from the FMS when it cannot
- \[ \] Reset: after switching on and after an e-stop, `eStop` `MANUAL` until the reset button is pressed; after a bump, `bumperContact` until then; releasing the e-stop or bumper alone clears nothing; a beep and 5 s before it moves
- \[ \] `MANUAL` mode: orders refused, back to work in `AUTOMATIC`
- \[ \] `mapChanges`: an obstacle placed in a corridor shows in the FMS within 5 s
- \[ \] Every error type in the Errors table raised once, seen in the FMS, and cleared as the table says

## Open items

| Item | Decision needed | Needed by |
| --- | --- | --- |
| Manufacturer | The `manufacturer` string for our robots | Desktop testing |
| Dock target | What the robot docks against (marker, reflector, charger contacts) and the docking tolerance per robot model. Robot design, not a message: listed so it is not forgotten | 30 April 2027 |
| Confirm button | One button per compartment or one per robot; where it sits; whether it lights while waiting | Desktop testing |
| `confirmTimeout_s` default | 300 s proposed; confirm with the wards | Desktop testing |
| Factsheet `topModule` | Agree the proposed field so the FMS can read the fitted module | March 2027 |
| Provisioning | Who runs the site CA, issues robot certificates and FMS API tokens, and loads the map public key, the FMS address and the first map onto each robot | 30 April 2027 |
| Person detection | Which sensor feeds the lamp interlock, and how it is reported in state | 30 April 2027 |
| Localisation threshold | The `localizationScore` below which the robot reports `localisationLost` | 30 April 2027 |
| UV-C dose and zone clearance | Field names for dose delivered and zone clearance status | Before UV-C trials |
| `wifi` entry and weak zones | Agree the information entry; the FMS's coverage map and weak-zone marking are a later FMS slice | 30 September 2027 |
| Camera | Where the one camera is mounted and the Orin's headroom for person detection (Alex); where each client wants `no_camera` zones; whether faces on screens and in reflections must be blurred too (to be tested) | Before a real robot runs near patients |
| Lifts | Designed per site when its lift is known; release-through rule as above | First site with a lift |
| Air treatment | Parameters for `startAirTreatment` and `stopAirTreatment` | When that module is designed |
| Scan joystick | Which joystick, how it pairs with its robot, and its resume and stop buttons | 30 April 2027 |
| Exploring unsupervised | Whether `explore` may ever run without a person with it; depends on the sensors for glass, overhangs and drop-offs | Before the first site scan |
| Re-scanning a mapped floor | A new scan starts a new map frame, so the existing route graph would no longer line up. Carry on from the saved pose graph, or align the new grid to the old one in the FMS | Before a site's first re-scan |
