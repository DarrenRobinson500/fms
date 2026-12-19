#!/bin/sh
# The daily run: every check the pre-push hook can do, slow simulations and live tests too, on the commit checked
# out, without pushing (CONVENTIONS 166). Stop the dev stack (`pnpm dev`) first: the live tests time real processes.
# A pass is noted in .git/fleet-full-tests, and the hook says so when the last one is more than a day old.
cd "$(git rev-parse --show-toplevel)" || exit 1
if [ -n "$(git status --porcelain)" ]; then
  echo "There are uncommitted changes: commit them first, so the result is about a commit."
  exit 1
fi
COMMIT=$(git rev-parse HEAD)
FLEET_TEST_ALL=1 sh .githooks/pre-push < /dev/null || exit 1
echo "$(date +%s) $COMMIT" > "$(git rev-parse --git-path fleet-full-tests)"
echo "Full run passed on $(git log --oneline -1 "$COMMIT" | cut -c1-100)"
