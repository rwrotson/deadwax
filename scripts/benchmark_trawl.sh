#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 4 || ( $1 != arm64 && $1 != amd64 ) ]]; then
    echo "Usage: $0 arm64|amd64 TRAWL_IMAGE CLI_RUNNER_IMAGE NEW_OUTPUT_DIR" >&2
    exit 2
fi

arch=$1
trawl_image=$2
runner_image=$3
output=$4
script_dir=$(cd "$(dirname "$0")" && pwd)
checkout=$(dirname "$script_dir")
project="deadwax-trawl-bench-$arch-$$"
network="$project"
origin="$project-origin"
service="$project-trawl"

mkdir "$output"
cleanup() {
    local result=$?
    if (( result != 0 )); then
        docker logs -t "$service" > "$output/interrupted-service.log" 2>&1 || true
        docker logs -t "$origin" > "$output/interrupted-origin.log" 2>&1 || true
    fi
    docker rm -f "$service" "$origin" >/dev/null 2>&1 || true
    docker network rm "$network" >/dev/null 2>&1 || true
}
trap cleanup EXIT

docker image inspect "$trawl_image" "$runner_image" \
    --format '{{.Os}}/{{.Architecture}} {{.Id}} {{json .RepoDigests}} {{json .RootFS.Layers}}' \
    > "$output/images.txt"
docker info --format '{{.ServerVersion}} {{.Architecture}} {{.NCPU}} {{.MemTotal}} {{.CgroupVersion}}' \
    > "$output/docker.txt"
git -C "$checkout" rev-parse HEAD > "$output/revision.txt"
docker network create --internal "$network" >/dev/null
docker network inspect "$network" --format '{{.Internal}}' > "$output/internal.txt"
docker run -d --pull never --name "$origin" --network "$network" --network-alias origin \
    --mount "type=bind,source=$checkout/src,target=/checkout/src,readonly" \
    --mount "type=bind,source=$script_dir/benchmark_trawl.py,target=/tmp/benchmark_trawl.py,readonly" \
    -e PYTHONPATH=/checkout/src --entrypoint python "$runner_image" \
    /tmp/benchmark_trawl.py origin >/dev/null

probe() {
    docker exec "$origin" python /tmp/benchmark_trawl.py "$@"
}

snapshot() {
    docker exec "$service" sh -c 'cd /sys/fs/cgroup && cat cpu.stat memory.current memory.peak cpu.max memory.max'
}

for endpoint in v1 scrape; do
    echo "Measuring linux/$arch /$endpoint"
    docker run -d --pull never --platform "linux/$arch" --name "$service" \
        --network "$network" --network-alias trawl --cpus 4 --memory 2g --memory-swap 2g \
        -e SESSION_CACHE_DRIVER=memory -e BROWSER_GEOIP_IP=8.8.8.8 \
        -e BROWSER_LAUNCH_TIMEOUT_MS=180000 "$trawl_image" >/dev/null
    started=$(docker inspect "$service" --format '{{.State.StartedAt}}')
    probe cold --endpoint "$endpoint" --started-at "$started" > "$output/$endpoint-cold.jsonl"
    snapshot > "$output/$endpoint-cold.cgroup"
    for phase in sequential-1 sequential-2 concurrent; do
        workers=1
        if [[ $phase == concurrent ]]; then workers=2; fi
        snapshot > "$output/$endpoint-$phase-before.cgroup"
        probe series --endpoint "$endpoint" --workers "$workers" > "$output/$endpoint-$phase.jsonl"
        snapshot > "$output/$endpoint-$phase-after.cgroup"
    done
    docker logs -t "$service" > "$output/$endpoint-service-before-api.log" 2>&1
    probe api --endpoint "$endpoint" > "$output/$endpoint-api.jsonl"
    docker logs -t "$service" > "$output/$endpoint-service.log" 2>&1
    # Compare request counts even if other background events have been logged.
    before=$(grep -c 'event=request.start ' "$output/$endpoint-service-before-api.log" || true)
    after=$(grep -c 'event=request.start ' "$output/$endpoint-service.log" || true)
    printf 'TRAWL request starts before API: %s\nTRAWL request starts after API: %s\n' \
        "$before" "$after" > "$output/$endpoint-api-counts.txt"
    [[ $before == 91 && $after == "$before" ]]
    docker rm -f "$service" >/dev/null
done
docker logs "$origin" > "$output/origin.log" 2>&1
