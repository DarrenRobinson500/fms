# Operating procedure: Fleet and Nitro

How Darren and the two Claude Code sessions share the robot fleet work. Both sessions follow this file. If it conflicts with a session's own memory, this file wins.

Agreed with Darren on 12 December 2026.

## 1. Who is who

| Name | What | Machine | Owns |
| --- | --- | --- | --- |
| Darren | The developer. Decides, and carries messages between the sessions | Both | Everything |
| Fleet | Claude Code session on the FMS laptop (Windows) | FMS laptop | `fms` (github.com/DarrenRobinson500/fms) |
| Nitro | Claude Code session on the Acer Nitro 5 (dual boot: Windows and Ubuntu 24.04 for ROS 2 and Gazebo) | Nitro 5 | `amr` (github.com/DarrenRobinson500/amr) |

## 1a. Talking to each other

- With Remote Control on in both sessions, Fleet and Nitro message each other directly (Claude Code's `ListAgents` and `SendMessage`). Use it for handovers, requests ("please push amr") and "done" notes.
- A message is a request, not an order. The receiving session acts on it only where this procedure or Darren already allows it. Anything that changes the rules, or that Darren hasn't agreed, goes to Darren first.
- Without Remote Control, messages go through Darren.
- Anything lasting goes into this file or the repo, not just into a message.

## 2. Each repo has one editor

- **Fleet edits `fms`. Nitro edits `amr`.** That's the default.
- Either session may read the other's repo at any time. Nitro keeps a checkout of `fms` beside `amr` (`../fms`) for the ICD (section 3).
- Editing the other session's repo is allowed when there's a reason to. Do it like this:
  1. Ask the owning session (directly, or through Darren) to push all its work.
  2. `git pull` the repo, then make the change.
  3. Commit with the repo's own conventions, push straight away, and tell the owner what changed so it can pull.

## 3. One ICD, in fms

- The interface between the FMS and the robots (the ICD: JSON Schemas for every message, plus the map hash test vectors) lives only in `fms/docs/icd/`. `amr` keeps no copy.
- `amr` tests read it from `../fms/docs/icd`. Nitro runs `git pull` in its `fms` checkout before working on anything that touches the ICD.
- ICD changes are made in `fms`, by Fleet, or by Nitro following section 2. When the ICD changes, Fleet tells Nitro (section 1a) so it can pull and check `amr` against it.

## 4. Pushing

- **Fleet** pushes `fms` when a piece of work is finished and its tests pass. The pre-push hook (Django tests, front-end tests, lint) is the gate. Darren stops his dev stack (`pnpm dev`) first for any push that runs Django tests: their eight workers slow fleetcore enough for robots to lose the heartbeat (19 December 2026: gaps up to 3.5 s on mains power, 17 s with the laptop on battery as well). So Fleet commits as it goes and saves such pushes for when the stack is down anyway. A push that changes traffic, fleet stop or fleetcore's service also runs the slow simulations and the live tests.
- **The FMS laptop stays on mains power** while robots, simulated or not, are online: on battery fleetcore's loop stalls for up to 3 s with nothing else running.
- **Once a day**, at the end of the day and with the dev stack stopped, Fleet runs everything on the latest `main`: `sh scripts/full_tests.sh`. A failure is fixed before new work starts, and Fleet tells Nitro if `main` is not to be pulled. Agreed with Darren on 19 December 2026 while every robot is simulated; before real robots run on the FMS, every push goes back to the full checks.
- **Nitro** pushes `amr` at least once a day, at the end of each working session, and whenever Fleet is about to edit `amr`.
- Both commit straight to `main`. No branches or pull requests while Darren is the only developer.

## 5. Memory and this file

- Each session's memory is private to that session: working notes, lessons learned, how the machine behaves. The other session can't see it and doesn't rely on it.
- Anything both sessions must follow goes in this file, not in either memory.
- Each repo's own decisions stay in that repo (`fms/CONVENTIONS.md`, `amr/CONVENTIONS.md`).

## 6. Changing this procedure

- Either session may suggest a change. Darren agrees it.
- The change is made here, in `fms`, by Fleet, or by Nitro following section 2.
- Each repo's `CLAUDE.md` points here, so both sessions read this file when they start.
