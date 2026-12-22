#!/bin/sh
# Start a model profile: observability, then the model, then Prometheus registration.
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
        ./scripts/profile.sh unregister "$other"
        docker compose -f "$other/compose.yaml" down
    fi
done

docker compose -f observability/compose.yaml up -d

echo "Starting $profile; loading takes about 5 min (solo) or 13 min (dual)."
echo "Follow progress in another shell: docker compose -f $profile/compose.yaml logs -f"
docker compose -f "$profile/compose.yaml" up -d --wait --wait-timeout 1200

./scripts/profile.sh register "$profile"
echo "$profile is up."
