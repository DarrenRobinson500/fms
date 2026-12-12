# Simulation files for amr

Files Nitro builds the Gazebo simulation from (WIP-0001). Binary or exact data goes to amr this way, through git, never pasted into a message.

| File | What | Made by |
| --- | --- | --- |
| `gazebo-grid-hall-package.json` | **Current.** The map package for site Gazebo, floor Grid hall, map version 1 (`floor9-v1`, FMS map version id 12), byte for byte as `GET /api/map/versions/12/package/` returns it. Same grid, route graph and stations as `floor6-v3`, so the same mapHash; the mapId, sequence and signature differ. GZ01 is on this floor | Fleet, 12 December 2026 |
| `grid-hall-package.json` | Superseded by the file above: the FMS simulator republishes its own grid on Sim crossing whenever a scenario runs there, so `floor6-v3` is no longer current. The map package for Sim crossing, floor Grid hall, map version 3 (`floor6-v3`, FMS map version id 10), byte for byte as `GET /api/map/versions/10/package/` returns it: grid PNG, route graph, stations, mapHash, sequence and signature | Fleet, 12 December 2026 |

The signature verifies with the development map-signing key, whose public half is `GET /api/map/signing-key/` (development only: it is derived from the dev `SECRET_KEY`). When the floor's map is published again, this file is made again from the API.

The Gazebo site is a real site (not `is_simulated`), so the FMS simulator refuses any scenario that names it (`apps.sim.setup.ownership_problems`) and never publishes over its floors. Only a person publishes a new Gazebo map.
