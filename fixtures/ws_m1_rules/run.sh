#!/usr/bin/env bash
set -euo pipefail

distro=${1:-jazzy}
suite=${ROSLENS_RULE_SUITE:-all}
case "$suite" in all|graph|tf-perf|timing|tf-evidence|node-exit|graph-cpu|graph-cpu-native|clock-jump|clock-throughput|cpu-node|host-resources|host-throttle|diagnostics|graph-profiles|runtime-diff) ;; *) echo "Expected all, graph, tf-perf, timing, tf-evidence, node-exit, graph-cpu, graph-cpu-native, clock-jump, clock-throughput, cpu-node, host-resources, host-throttle, diagnostics, graph-profiles or runtime-diff" >&2; exit 2 ;; esac
case "$distro" in
  humble) python_version=3.10 ;;
  jazzy) python_version=3.12 ;;
  lyrical) python_version=3.14 ;;
  *) echo "Use humble, jazzy or lyrical" >&2; exit 2 ;;
esac
if (($#)); then shift; fi
if ((!$#)); then set -- rmw_fastrtps_cpp; fi
for rmw in "$@"; do
  case "$rmw" in rmw_fastrtps_cpp|rmw_cyclonedds_cpp) ;; *) echo "Unsupported middleware: $rmw" >&2; exit 2 ;; esac
done
case "$(docker info --format '{{.Architecture}}')" in
  x86_64|amd64) arch=x86_64 ;;
  aarch64|arm64) arch=aarch64 ;;
  *) echo "Expected an x86_64 or aarch64 Docker host" >&2; exit 2 ;;
esac

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
image="roslens-m0-${distro}:test"
if ! docker image inspect "$image" >/dev/null 2>&1; then
  echo "Prepare the repository's pinned image with make integration ROS_DISTRO=$distro" >&2
  exit 2
fi
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
dependency_package=lens-core
if [[ "$suite" == runtime-diff ]]; then
  dependency_package=lens-workspace
fi
(
  cd -- "$root"
  uv export --locked --package "$dependency_package" --no-dev --no-emit-workspace \
    --output-file "$stage/core-requirements.txt" >/dev/null
)
uv pip install --require-hashes --only-binary :all: \
  --python-version "$python_version" --python-platform "$arch-manylinux_2_28" \
  --target "$stage/python" -r "$stage/core-requirements.txt"
if [[ "$suite" == graph-cpu ]]; then
  git -C "$root" show 2978669:packages/lens-agent/lens_agent/snapshot.py \
    > "$stage/python/baseline.py"
fi

docker run --rm --network none --cpus 2 --memory 2g --env "ROSLENS_RULE_SUITE=$suite" \
  --mount "type=bind,source=$root,target=/repo,readonly" \
  --mount "type=bind,source=$stage/python,target=/python,readonly" \
  "$image" bash -e -o pipefail -c '
    source "/opt/ros/$ROS_DISTRO/setup.bash"
    if [[ "$ROS_DISTRO" == humble ]]; then
      export ROS_LOCALHOST_ONLY=1
    else
      export ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST
    fi
    export ROS_DOMAIN_ID=65 PYTHONDONTWRITEBYTECODE=1
    export PYTHONPATH="/python:/repo/packages/lens-core/src:/repo/packages/lens-agent:/repo/packages/lens-server/src${PYTHONPATH:+:$PYTHONPATH}"
    if [[ "$ROSLENS_RULE_SUITE" == runtime-diff && "$ROS_DISTRO" == jazzy ]]; then
      workspace=$(mktemp -d)
      (
        cd "$workspace"
        CMAKE_BUILD_PARALLEL_LEVEL=2 timeout --kill-after=10s 150s \
          colcon build --executor sequential --base-paths \
          /repo/fixtures/ws_concurrency/healthy_cpp /repo/fixtures/ws_launch_cmake \
          /repo/fixtures/ws_launch_params --cmake-args -DCMAKE_BUILD_TYPE=Release
      )
      source "$workspace/install/local_setup.bash"
    fi
    for rmw in "$@"; do
      if [[ "$ROSLENS_RULE_SUITE" == timing ]]; then
        RMW_IMPLEMENTATION="$rmw" python3 /repo/packages/lens-agent/tests/verify_service_cache.py
        RMW_IMPLEMENTATION="$rmw" python3 /repo/fixtures/ws_m1_rules/verify_timing.py
      elif [[ "$ROSLENS_RULE_SUITE" == tf-evidence ]]; then
        RMW_IMPLEMENTATION="$rmw" python3 /repo/fixtures/ws_m1_rules/verify_tf_evidence.py
      elif [[ "$ROSLENS_RULE_SUITE" == node-exit ]]; then
        RMW_IMPLEMENTATION="$rmw" python3 /repo/fixtures/ws_m1_rules/verify_node_exit.py
      elif [[ "$ROSLENS_RULE_SUITE" == graph-cpu ]]; then
        RMW_IMPLEMENTATION="$rmw" python3 /repo/fixtures/ws_m1_rules/bench_graph_capture.py
      elif [[ "$ROSLENS_RULE_SUITE" == graph-cpu-native ]]; then
        RMW_IMPLEMENTATION="$rmw" python3 /repo/fixtures/ws_m1_rules/bench_graph_capture.py --compare-native
      elif [[ "$ROSLENS_RULE_SUITE" == clock-jump ]]; then
        RMW_IMPLEMENTATION="$rmw" python3 /repo/fixtures/ws_m1_rules/verify_clock_jump.py
      elif [[ "$ROSLENS_RULE_SUITE" == clock-throughput ]]; then
        RMW_IMPLEMENTATION="$rmw" python3 /repo/fixtures/ws_m1_rules/bench_clock.py
      elif [[ "$ROSLENS_RULE_SUITE" == cpu-node ]]; then
        RMW_IMPLEMENTATION="$rmw" python3 /repo/fixtures/ws_m1_rules/verify_node_cpu.py
      elif [[ "$ROSLENS_RULE_SUITE" == host-resources ]]; then
        RMW_IMPLEMENTATION="$rmw" python3 /repo/fixtures/ws_m1_rules/verify_host_resources.py
      elif [[ "$ROSLENS_RULE_SUITE" == host-throttle ]]; then
        RMW_IMPLEMENTATION="$rmw" python3 /repo/fixtures/ws_m1_rules/verify_host_resources.py --throttle
      elif [[ "$ROSLENS_RULE_SUITE" == diagnostics ]]; then
        RMW_IMPLEMENTATION="$rmw" python3 /repo/fixtures/ws_m1_rules/verify_diagnostics.py
      elif [[ "$ROSLENS_RULE_SUITE" == graph-profiles ]]; then
        RMW_IMPLEMENTATION="$rmw" python3 /repo/fixtures/ws_m1_rules/verify_graph_profiles.py
      elif [[ "$ROSLENS_RULE_SUITE" == runtime-diff ]]; then
        RMW_IMPLEMENTATION="$rmw" PYTHONPATH="/repo/packages/lens-workspace/src:$PYTHONPATH" \
          python3 /repo/fixtures/ws_runtime_diff/verify.py
        RMW_IMPLEMENTATION="$rmw" PYTHONPATH="/repo/packages/lens-workspace/src:$PYTHONPATH" \
          python3 /repo/fixtures/ws_runtime_diff/verify_applications.py
        if [[ "$ROS_DISTRO" == jazzy ]]; then
          RMW_IMPLEMENTATION="$rmw" PYTHONPATH="/repo/packages/lens-workspace/src:$PYTHONPATH" \
            python3 /repo/fixtures/ws_runtime_diff/verify_remaining.py
        fi
      else
        RMW_IMPLEMENTATION="$rmw" python3 /repo/fixtures/ws_m1_rules/verify.py --suite "$ROSLENS_RULE_SUITE"
      fi
    done
  ' -- "$@"
