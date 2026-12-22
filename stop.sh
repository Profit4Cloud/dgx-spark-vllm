#!/bin/sh
# Stop whichever model profile is running, then observability.
# Never uses `down -v`: volumes hold metrics, dashboards and traces.
set -eu

cd -- "$(dirname -- "$0")"

if [ "$#" -ne 0 ]; then
    echo "Usage: $0" >&2
    exit 2
fi

stopped=false
for f in */compose.yaml; do
    profile=${f%/compose.yaml}
    [ -f "$profile/targets.yml" ] || continue
    # Unregister even if not running, to clear a stale target left by a crash.
    if [ -f "observability/targets/$profile.yml" ]; then
        ./scripts/profile.sh unregister "$profile"
    fi
    if [ -n "$(docker compose -f "$profile/compose.yaml" ps -aq)" ]; then
        echo "Stopping $profile ..."
        docker compose -f "$profile/compose.yaml" down
        stopped=true
    fi
done
$stopped || echo "No model profile running."

docker compose -f observability/compose.yaml down
