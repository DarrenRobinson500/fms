# Simulation files for amr

Files Nitro builds the Gazebo simulation from (WIP-0001). Binary or exact data goes to amr this way, through git, never pasted into a message.

| File | What | Made by |
| --- | --- | --- |
| `grid-hall-package.json` | The map package for Sim crossing, floor Grid hall, map version 3 (`floor6-v3`, FMS map version id 10), byte for byte as `GET /api/map/versions/10/package/` returns it: grid PNG, route graph, stations, mapHash, sequence and signature | Fleet, 12 December 2026 |

The signature verifies with the development map-signing key, whose public half is `GET /api/map/signing-key/` (development only: it is derived from the dev `SECRET_KEY`). When the floor's map is published again, this file is made again from the API.
