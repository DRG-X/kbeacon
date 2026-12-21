#!/usr/bin/env bash
# Exercise Discovery Doctor from separate local Docker network namespaces.
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
cd "$root"
image=roslens-m0-jazzy:test
if [[ "${ROSLENS_DISCOVERY_REQUIRE_ALL:-0}" == 1 && -z "${ROSLENS_FIREWALL_IMAGE:-}" ]]; then
  echo 'Complete discovery acceptance requires the firewall fixture image.' >&2
  exit 2
fi
case "$(docker image inspect --format '{{.Architecture}}' "$image")" in
  amd64) arch=x86_64 ;;
  arm64) arch=aarch64 ;;
  *) echo 'Use an amd64 or arm64 Jazzy fixture image' >&2; exit 2 ;;
esac
stage=$(mktemp -d)
project="roslens-discovery-${stage##*.}"
project=${project,,}
compose=(docker compose --file "$root/fixtures/discovery_chaos/compose.yaml" --project-name "$project")
cleanup() {
  "${compose[@]}" --profile firewall down --remove-orphans >/dev/null 2>&1 || true
  rm -rf -- "$stage"
}
trap cleanup EXIT
export ROSLENS_DISCOVERY_IMAGE=$image ROSLENS_DISCOVERY_STAGE=$stage
export ROSLENS_DISCOVERY_USER="$(id -u):$(id -g)"
export ROSLENS_PAIR_CODE=$(python3 -c 'import secrets; print(secrets.token_hex(16))')
octet=$((1 + RANDOM % 250))
export ROSLENS_CONTROL_LISTENER="10.227.$octet.2" ROSLENS_CONTROL_INITIATOR="10.227.$octet.3"
export ROSLENS_CONTROL_FIREWALL="10.227.$octet.4"
export ROSLENS_MULTICAST_LISTENER="10.228.$octet.2" ROSLENS_MULTICAST_INITIATOR="10.229.$octet.2"
export ROSLENS_CONTROL_SUBNET="10.227.$octet.0/24"
export ROSLENS_LISTENER_SUBNET="10.228.$octet.0/24"
export ROSLENS_INITIATOR_SUBNET="10.229.$octet.0/24"

uv export --locked --package roslens --no-dev --no-emit-workspace --output-file "$stage/cli.txt" >/dev/null
uv pip install --require-hashes --only-binary :all: --python-version 3.12 \
  --python-platform "$arch-manylinux_2_28" --target "$stage/python" -r "$stage/cli.txt"
for component in core cli; do
  cp -r "packages/lens-$component/src/lens_$component" "$stage/python/"
done
uv build --package lens-server --wheel --out-dir "$stage/wheels"
uv pip install --no-deps --target "$stage/python" "$stage/wheels"/lens_server-*.whl
# Exercise real Fast DDS startup in an isolated network namespace before pairing.
docker run --rm --pull never --network none --read-only --cap-drop ALL \
  --security-opt no-new-privileges --tmpfs /tmp:rw,nosuid,nodev \
  --mount "type=bind,source=$stage/python,target=/fixture/python,readonly" \
  --mount "type=bind,source=$root/fixtures/discovery_chaos/verify_participant.py,target=/fixture/verify.py,readonly" \
  --env HOME=/tmp --env PYTHONDONTWRITEBYTECODE=1 "$image" bash -ec '
    export PYTHONPATH="/fixture/python:${PYTHONPATH:-}"
    timeout --kill-after=5s 90s python3 /fixture/verify.py'
services=(listener initiator)
if [[ -n "${ROSLENS_FIREWALL_IMAGE:-}" ]]; then
  services+=(udp_filter)
fi
timeout --kill-after=10s 180s "${compose[@]}" --profile firewall up -d --no-build "${services[@]}"
doctor=(python3 -m lens_cli.main doctor --network --json --fail-on never)

pair() {
  local scenario=$1 service=$2 address=$3
  local -a prefix=() listen_flags=() connect_flags=()
  case "$scenario" in
    domain) prefix=(-e ROS_DOMAIN_ID=16) ;;
    middleware) prefix=(-e RMW_IMPLEMENTATION=rmw_fastrtps_cpp) ;;
    localhost) prefix=(-e ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST) ;;
    bridge)
      listen_flags=(--multicast-interface "$ROSLENS_MULTICAST_LISTENER" --bridge)
      connect_flags=(--multicast-interface "$ROSLENS_MULTICAST_INITIATOR")
      ;;
  esac
  timeout --kill-after=5s 45s "${compose[@]}" exec -T --user "$ROSLENS_DISCOVERY_USER" \
    "$service" "${doctor[@]}" \
    --listen --bind "$address" --udp-port 11160 "${listen_flags[@]}" \
    >"$stage/listener.json" 2>"$stage/listener.log" &
  local listener_pid=$!
  local deadline=$((SECONDS + 15))
  until grep -q 'Pairing listener ready' "$stage/listener.log"; do
    if ((SECONDS >= deadline)) || ! kill -0 "$listener_pid" 2>/dev/null; then
      cat "$stage/listener.log" >&2
      return 1
    fi
    sleep 0.2
  done
  timeout --kill-after=5s 20s "${compose[@]}" exec -T "${prefix[@]}" initiator "${doctor[@]}" \
    --peer "$address" "${connect_flags[@]}" >"$stage/$scenario.json"
  wait "$listener_pid"
  uv run --locked python fixtures/discovery_chaos/verify.py "$scenario" \
    "$stage/$scenario.json" "$stage/healthy.json"
}

for scenario in healthy domain middleware localhost bridge; do
  pair "$scenario" listener "$ROSLENS_CONTROL_LISTENER"
done
if [[ -n "${ROSLENS_FIREWALL_IMAGE:-}" ]]; then
  pair udp udp_filter "$ROSLENS_CONTROL_FIREWALL"
else
  echo 'UDP firewall injection pending. Set ROSLENS_FIREWALL_IMAGE to an authorized local Jazzy image with iptables.' >&2
fi
