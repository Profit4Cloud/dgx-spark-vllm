#!/bin/sh
# Start a model profile: observability, the model, registration (Prometheus, AnythingLLM), then the chat UIs.
# Any other running profile is stopped first, so this also switches profiles.
set -eu

cd -- "$(dirname -- "$0")"

profiles() {
    for f in */compose.yaml; do
        d=${f%/compose.yaml}
        [ -f "$d/targets.yml" ] && echo "$d"
    done
}

if [ "$#" -ne 1 ]; then
    echo "Usage: $0 PROFILE" >&2
    echo "Profiles: $(profiles | tr '\n' ' ')" >&2
    exit 2
fi

profile=${1%/}   # accept tab-completed "qwen4-solo/"
if [ ! -f "$profile/compose.yaml" ] || [ ! -f "$profile/targets.yml" ]; then
    echo "Unknown profile: $profile" >&2
    echo "Profiles: $(profiles | tr '\n' ' ')" >&2
    exit 2
fi

for other in $(profiles); do
    [ "$other" = "$profile" ] && continue
    if [ -n "$(docker compose -f "$other/compose.yaml" ps -aq)" ]; then
        echo "Stopping $other ..."
        ./profile.py unregister "$other"
        docker compose -f "$other/compose.yaml" down
    fi
done

# Shared by observability, the profiles and the chat UIs, so no stack owns it.
docker network inspect dgx-vllm >/dev/null 2>&1 || docker network create dgx-vllm >/dev/null

# Volumes are external so `down -v` cannot delete them; create any that are missing.
# Names come from the resolved config, so overrides in .env are honoured.
for stack in observability chat; do
    for volume in $(docker compose -f "$stack/compose.yaml" config --format json | python3 -c '
import json, sys
print(*(v["name"] for v in json.load(sys.stdin).get("volumes", {}).values() if v.get("external")))'); do
        if ! docker volume inspect "$volume" >/dev/null 2>&1; then
            echo "Creating volume $volume"
            docker volume create "$volume" >/dev/null
        fi
    done
done

docker compose -f observability/compose.yaml up -d

echo "Starting $profile; loading takes about 5 min (solo) or 13 min (dual)."
echo "Follow progress in another shell: docker compose -f $profile/compose.yaml logs -f"
docker compose -f "$profile/compose.yaml" up -d --wait --wait-timeout 1200

./profile.py register "$profile"
# Recreates AnythingLLM if registration changed its model.
docker compose -f chat/compose.yaml up -d
echo "$profile is up."
