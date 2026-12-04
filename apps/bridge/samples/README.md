# Recorded VDA 5050 messages

The S3 acceptance set: every message in `valid/` must pass the bridge's checks and every one in `invalid/`
must be refused, for the reason in its `expect` field. `apps/bridge/tests/test_samples.py` runs them all.

Each file is `{"topic", "why", "payload"}`, with `"raw"` instead of `"payload"` for a message that is not
JSON. Add a file whenever a robot sends something new: a message from the bench rig, the mule or P1 that
was refused or accepted wrongly is a sample worth keeping.
