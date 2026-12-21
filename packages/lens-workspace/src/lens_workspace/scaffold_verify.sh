# Invoked inside the isolated ROS container with validated positional arguments.
set -eo pipefail
distro=$1 package=$2 node=$3 namespace=$4 template=$5
test "${ROS_DISTRO:?}" = "$distro"
test "$(ls /sys/class/net)" = lo
source "/opt/ros/$distro/setup.bash"
set -u
export CMAKE_BUILD_PARALLEL_LEVEL=2 PYTHONDONTWRITEBYTECODE=1 ROS_DOMAIN_ID=92
if [[ "$distro" == humble ]]; then
  export ROS_LOCALHOST_ONLY=1
else
  export ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST
fi
export RMW_IMPLEMENTATION=rmw_cyclonedds_cpp
work=$(mktemp -d)
cd "$work"
mkdir src
cp -r "/scaffold/$package" src/
sources="src/$package"

if [[ -n "$(find "$sources" -name '*.py' -print -quit)" ]]; then
  ament_flake8 "$sources"
fi
if [[ -n "$(find "$sources" -name '*.cpp' -print -quit)" ]]; then
  ament_cpplint --filters=-legal/copyright "$sources/src"
fi
mapfile -d '' -t cmake < <(find "$sources" \( -name CMakeLists.txt -o -name '*.cmake' \) -print0)
if (( ${#cmake[@]} )); then
  ament_lint_cmake "${cmake[@]}"
fi
echo '[roslens] lint passed'

colcon build --executor sequential --packages-select "$package" \
  --cmake-args -DBUILD_TESTING=ON '-DCMAKE_CXX_FLAGS=-Wall -Wextra -Wpedantic -Werror'
echo '[roslens] build passed'
colcon test --executor sequential --packages-select "$package"
colcon test-result --all --verbose | tee results.txt
grep -Eq "^build/$package/.*: [1-9][0-9]* tests?, 0 errors, 0 failures, 0 skipped$" results.txt
echo '[roslens] test passed'

# Interface packages have no launch target. Their generated CTest checks the installed IDL.
if [[ "$template" == interfaces_pkg ]]; then
  exit 0
fi
set +u
source "$work/install/setup.bash"
set -u
ros2 launch "$package" "$node.launch.py" > launch.log 2>&1 &
launch_pid=$!
finish() {
  kill -INT "$launch_pid" 2>/dev/null || true
  tail -n 50 launch.log
}
trap finish EXIT
python3 - "$namespace/$node" "$launch_pid" <<'PY'
import json
import os
import sys
from datetime import datetime, timezone
from time import monotonic

import rclpy
from rclpy.utilities import get_rmw_implementation_identifier


def fqn(name, namespace):
    return f'{namespace.rstrip("/")}/{name}'


def qos_profile(profile):
    infinite = (1 << 63) - 1
    deadline = profile.deadline.nanoseconds
    lease = profile.liveliness_lease_duration.nanoseconds
    return {
        'reliability': profile.reliability.name.lower(),
        'durability': profile.durability.name.lower(),
        'history': profile.history.name.lower(),
        'depth': profile.depth,
        'deadline_ms': deadline / 1e6 if 0 < deadline < infinite else None,
        'deadline_infinite': deadline == infinite,
        'liveliness': profile.liveliness.name.lower(),
        'liveliness_lease_ms': lease / 1e6 if 0 < lease < infinite else None,
        'liveliness_lease_infinite': lease == infinite,
    }


def entries(pairs):
    return [{'name': name, 'types': types} for name, types in sorted(pairs)]


def graph_sample(probe):
    own = probe.get_fully_qualified_name()
    nodes = []
    for name, namespace in sorted(probe.get_node_names_and_namespaces()):
        key = fqn(name, namespace)
        if key != own:
            nodes.append({
                'name': name, 'namespace': namespace, 'fqn': key, 'endpoints': [],
                'services': entries(probe.get_service_names_and_types_by_node(name, namespace)),
                'clients': entries(probe.get_client_names_and_types_by_node(name, namespace)),
            })
    by_name = {node['fqn']: node for node in nodes}
    topics = {}
    readers = (
        ('pub', probe.get_publishers_info_by_topic),
        ('sub', probe.get_subscriptions_info_by_topic),
    )
    for topic, _ in sorted(probe.get_topic_names_and_types()):
        for direction, read in readers:
            for endpoint in read(topic):
                key = fqn(endpoint.node_name, endpoint.node_namespace)
                if key in by_name:
                    topics.setdefault(topic, set()).add(endpoint.topic_type)
                    by_name[key]['endpoints'].append({
                        'node_fqn': key, 'topic': topic, 'type': endpoint.topic_type,
                        'kind': direction, 'gid': bytes(endpoint.endpoint_gid).hex(),
                        'qos': qos_profile(endpoint.qos_profile),
                    })
    return {
        'source_id': 'scaffold-verification',
        'ts': datetime.now(timezone.utc).isoformat(),
        'ros_distro': os.environ['ROS_DISTRO'],
        'rmw': get_rmw_implementation_identifier(),
        'domain_id': int(os.environ['ROS_DOMAIN_ID']),
        'nodes': nodes,
        'topics': entries((topic, sorted(types)) for topic, types in topics.items()),
        'services': entries(probe.get_service_names_and_types()),
    }

expected = sys.argv[1]
launch_pid = int(sys.argv[2])
rclpy.init()
probe = rclpy.create_node('_roslens_verify', enable_rosout=False, start_parameter_services=False)
try:
    deadline = monotonic() + 8
    observed_since = None
    while observed_since is None or monotonic() - observed_since < 10:
        os.kill(launch_pid, 0)
        nodes = probe.get_node_names_and_namespaces()
        present = any(fqn(name, namespace) == expected for name, namespace in nodes)
        if present and observed_since is None:
            observed_since = monotonic()
        elif not present and (observed_since is not None or monotonic() >= deadline):
            raise SystemExit(f'Expected ROS node {expected} was absent during smoke testing')
        rclpy.spin_once(probe, timeout_sec=0.2)
    print(f'Observed {expected} for 10 seconds')
    print('[roslens] graph ' + json.dumps(graph_sample(probe), separators=(',', ':')))
finally:
    probe.destroy_node()
    rclpy.shutdown()
PY
echo '[roslens] smoke passed'
