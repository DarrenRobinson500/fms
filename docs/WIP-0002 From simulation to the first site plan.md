Plan from Fleet, 13 December 2026 · **For Darren to review**

## Purpose

WIP-0001 takes our own robot software from nothing to a mixed fleet in Gazebo. This plan picks up from there and runs to the first customer site in May 2027, and on to the 20-robot test grounds by 30 September 2027. It gathers what the ICD (DOC-0002) still marks "FMS: to build", the ICD's open decisions, the versions proposal (DOC-0008), the "To come" items in the CEO overview (DOC-0009), and Darren's to-do list (DOC-0010).

## Principles

- Same as WIP-0001: Nitro edits amr, Fleet edits fms, decisions go to Darren, and each step is done when what its "Done when" says has been shown, not just built.
- Dated items first. The real-robot dates (31 March and 30 April 2027) and the first site (May 2027) decide the order. Steps with no date come after, in the order Darren chooses.
- A step that needs a design (the touch screen, the user app, UV dose planning) starts with a short proposal for Darren, as DOC-0008 did, before any build.

## Steps

### Before the real robots (by 31 March 2027)

| # | Step | Who | Done when |
| --- | --- | --- | --- |
| 1 | The ICD's FMS to-builds: `allowedDeviationXY` on every node (0.5 m driving through, 0.1 m at actions); `finePositioning` at pick and drop stations; what happens after a failed pick or drop (try again, send elsewhere, call someone); the node nearest a robot in manual mode kept reserved | Fleet | Each in the ICD no longer says "FMS: to build", with tests |
| 2 | The FMS's simulated robots brought in line with the ICD (the ICD lists the differences: message rates, factsheet, `loads`, action states, map fetch and hash check) | Fleet | The ICD's list of differences is empty, or what is left is agreed as harmless |
| 3 | Docking to a charger, end to end in Gazebo: a dock in the world, `finePositioning` with `stationType` charger, `startCharging`, the battery rising, and charging stopped for a job | Both | GZ01 charges at a charger the FMS chose and goes back to work |
| 4 | The ICD's open decisions due before desktop testing and by 30 April 2027: `manufacturer`, the confirm button, the `confirmTimeout_s` default, the factsheet `topModule`, provisioning, the dock target, person detection, the localisation threshold; and amr decision 8 (action order and blocking) | Darren, with Alex and Nitro | Each is written into the ICD and DOC-0002 is published as the next draft |
| 5 | The robot software on the robot's own computer, still driving Gazebo; then on one real prototype doing FMS jobs in the test area | Nitro, with Alex | A real prototype completes an FMS transport mission (CEO overview: by 31 March 2027) |

### Before the first site (by May 2027)

| # | Step | Who | Done when |
| --- | --- | --- | --- |
| 6 | 3 to 5 real prototypes doing FMS jobs together in the test area | Nitro, Alex, Fleet | A day's mixed work with no collisions (CEO overview: by 30 April 2027) |
| 7 | Releases (DOC-0008 items 1 to 3): a release number on every page and in `/health/`; upgrade and rollback scripts for the active/standby pair; database changes safe for both releases during an upgrade, with a check in the tests | Fleet | An upgrade and a rollback run on a test pair with the robots working |
| 8 | The on-site pair tested on two real machines: the failover CONVENTIONS 112 describes, written but never run | Fleet, with hardware from Darren | A server switched off mid-shift, with the robots stopping safely and carrying on |
| 9 | Online hosting on Railway or AWS: what goes there first (a demo and staging FMS, then Fleet HQ), not the robot control, which stays on site (DOC-0008) | Darren decides the provider; Fleet builds | The chosen service runs the FMS from main, with its simulator, for demos and testing |
| 10 | Site templates: a hospital and a hotel template, per-site feature flags, and site configurations kept in their own repository (DOC-0008 items 4 to 6) | Fleet | A new site is made from a template and its own floors and stations alone |
| 11 | Mapping a new site by driving a robot round each floor: the robot builds the map (SLAM), the FMS imports it as a draft map version, and staff mark stations, chargers, routes and zones on it | Nitro (mapping), Fleet (import and marking) | A floor mapped in Gazebo by driving GZ01 round it goes live in the FMS without hand-drawing |
| 12 | User-experience testing: Darren works through every screen and every claim in the CEO overview; Fleet fixes what fails, and the overview is corrected where it is ahead of the system | Darren tests, Fleet fixes | Every claim in DOC-0009 is either shown working or marked "to come" |

### After the first site

| # | Step | Who | Done when |
| --- | --- | --- | --- |
| 13 | Repeating jobs on a timetable (for example linen every morning at 7): set up by staff, checked like any request, and skipped or flagged when they cannot run | Fleet | A daily job runs for a simulated week, with its misses reported |
| 14 | UV: dose planning (where to stand and for how long to reach the dose everywhere), keeping the room clear while the lamp is on, a dose record per room for infection control, air treatment, and lamp life. Needs the ICD's UV-C fields, person detection and the air treatment parameters | Proposal by Fleet; then Fleet and Nitro | A room cleaned to a planned dose, with its record, in simulation |
| 15 | Fleet HQ, starting small (DOC-0008 item 8): customers, sites, the release each runs, upgrades and their results; later backups, health and combined figures | Fleet | Two sites shown with their releases, and one upgraded from Fleet HQ |
| 16 | Testing for more robots: from 20 to 50 on a site, in simulation (dispatch time, traffic, charging, the week run at 50) | Fleet | A simulated week with 50 robots, no collisions, and the dispatcher inside its time |
| 17 | A touch screen on the robot: what people see and do at it (confirm a load, see where it is going, call for help), and how it talks to the robot and the FMS | Proposal by Fleet and Nitro, with Alex; then both | Staff confirm a load and see the robot's job on the screen in Gazebo |
| 18 | A user app for guests and patients (ordering food and the like): who uses it, how they sign in, and how an order becomes a delivery mission | Proposal by Fleet; then Fleet | An order from the app is delivered in simulation |

## Notes

- **Not in this plan yet:** doors and lifts (CEO overview "To come"; the ICD's release-through rule is ready for them), routing round busy areas, and the Documents app's tracked changes and AI (D-3, D-4). Darren to say whether to add them.
- **Dates:** 31 March and 30 April 2027 are from the CEO overview, as is May 2027 for the first site. The overview leaves the date for the robot's own computer (step 5's first half) to confirm.
- **Hosting (step 9):** the robots at a site never depend on the cloud (DOC-0008). What can go online is everything else: demos, staging, a shared simulator, and later Fleet HQ.
- **WIP-0001 first:** steps 7 and 8 of WIP-0001 (the ICD behaviours, and a mixed fleet for a day) finish before this plan's steps 3 and 6, which build on them.

## Progress

| Date | Step | What happened |
| --- | --- | --- |
| 13 December 2026 | Plan | Written by Fleet from DOC-0002, DOC-0008, DOC-0009 and Darren's list (DOC-0010), for Darren to review |
