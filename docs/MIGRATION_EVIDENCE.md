# Migration checks on upstream workspaces

The CLI apply fixture used a disposable Git repository containing the Humble-to-Jazzy tf2 header case. Preparation produced a diff without writing files. The CLI rejected a mismatched or stale digest, applied the reviewed header change on a new branch at the original commit, and wrote `MIGRATION_REPORT.md` with the official release link. Undo restored the exact original file and removed the generated report. A wheel installation repeated the branch, apply and undo checks with only loopback available. Target builds for these samples are recorded below. [CLI fixture](../packages/lens-cli/tests/test_cli.py)

The checks scanned three pinned permissively licensed workspaces from separate, disposable Git worktrees. `lens migrate --json` scanned the complete checkouts. Colcon built selected packages on the target ROS version with tests disabled. Each build container had a read-only source mount, an unprivileged user, and no external network. The planner produced no automatic edits for these revisions.

A separate migration report accepted the saved Jazzy colcon transcript for the `build_probe` fixture. It retained the package exit code 2 and the exact diagnostic location `src/build_probe/src/main.cpp:4:10`. The fixture checks report parsing. Target build verification remains pending for the reviewed-edit example. [Colcon fixture](../fixtures/ws_build_log/)

The normal migration command applied the exact reviewed tf2 edit in a disposable Git repository. GCC 14.2.0 accepted the edited translation unit with `-std=c++17 -fsyntax-only` and emitted zero diagnostics. The include paths used unmodified ROS, Eigen and Orocos KDL headers from Jazzy test image `sha256:71d9f6d5068b539bf7bc5e74d87964fca8b7a6edf2a28d73af53e266ff66a324`. Undo restored the original bytes and removed the report. A complete target colcon build of this fixture remains pending. [Reviewed source fixture](../fixtures/ws_api_deprecation/)

| Sample and pair | Selected packages | Observed result |
| --- | --- | --- |
| ROS 2 demos, Apache-2.0, Humble → Jazzy | `demo_nodes_cpp`, `demo_nodes_py` | No matching catalogue entries or scan issues. Both selected packages built in 4 min 3 s on the repeat run. The first run reached compilation and hit the shorter harness timeout. [Pinned source](https://github.com/ros2/demos/tree/1fc7a62ee591e4c4a7f84e72aa4b33de11f6fbf3) |
| geometry2, BSD-3-Clause, Humble → Jazzy | `tf2_geometry_msgs`, `tf2_ros_py`, `examples_tf2_py` | All three selected packages built in 4.81 s. Three `HJ-TF2-PYTHON-FUTURES` sites need review for the changed asynchronous transform result. [Pinned source](https://github.com/ros2/geometry2/tree/404b7224d623d614f18fa9738dbf1716403d857e) |
| rclcpp, Apache-2.0, Jazzy → Lyrical | `rclcpp` | Build failed at the legacy logging generator's import of `rcutils.logging`. The generated incomplete header then failed compilation. The catalogue reported 24 additional review or manual sites for the C++20 transition and removed static executor. [Pinned source](https://github.com/ros2/rclcpp/tree/a40ddea4f38672f1e2c27cf8b497f2d80754f3dd) |

## Remaining issues

`geometry2` has transform-wait sites at `examples_tf2_py/examples_tf2_py/waits_for_transform.py:68` and `tf2_ros_py/tf2_ros/buffer.py:152` and `:196`. Verify callers that consume the future result now handle a transform. The selected build establishes compilation and packaging. [Jazzy release documentation](https://github.com/ros2/ros2_documentation/blob/aa1ff893b00b7c4b7ee46a89de9c7ae072d7afe4/source/Releases/Release-Jazzy-Jalisco.rst#L555-L559)

`rclcpp/resource/logging.hpp.em:48` imports `rcutils.logging` during the Jazzy package build. Lyrical's target environment returned `ModuleNotFoundError: No module named 'rcutils'`. The partial `logging.hpp` triggered `unterminated #ifndef` and missing `RCLCPP_WARN` errors. Port the generation step to the target branch's checked-in logging header before rebuilding. Then review the four C++ standard declarations and 20 removed static-executor references, including `rclcpp/include/rclcpp/executors.hpp:23` and `rclcpp/src/rclcpp/executors/static_single_threaded_executor.cpp:18`. [Lyrical logging header](https://github.com/ros2/rclcpp/blob/0087b0db057cdb35ff97c1fc994bae660921c8e1/rclcpp/include/rclcpp/logging.hpp) · [Release sources](../packages/lens-migrate/src/lens_migrate/kb/api_changes/jazzy__lyrical.yaml)

## Reproduce

Use the pinned revisions above in isolated worktrees. The image tags in the commands are local test images from `docker/m0.Dockerfile` or `docker/nav2.Dockerfile`. The planning command emits findings with source anchors, traceable release links and any proposed diffs.

```sh
uv run --locked lens migrate /path/to/worktree --from humble --to jazzy --json
uv run --locked lens migrate /path/to/worktree --from jazzy --to lyrical --json

docker run --rm --pull never --network none --read-only --init --cap-drop=ALL \
  --security-opt=no-new-privileges --cpus 2 --memory 2g --memory-swap 2g \
  --pids-limit 160 --user "$(id -u):$(id -g)" \
  --tmpfs /tmp:rw,exec,nodev,nosuid,size=1200m --workdir /tmp --env HOME=/tmp \
  --mount "type=bind,source=/path/to/worktree,target=/sample,readonly" \
  roslens-m0-jazzy:test bash -ec \
  'MAKEFLAGS=-j2 colcon build --base-paths /sample --packages-select "$@" \
  --executor sequential --cmake-args -DBUILD_TESTING=OFF' -- demo_nodes_cpp demo_nodes_py
```

For geometry2, use the `roslens-nav2-jazzy:test` dependency image and the three listed package names. For `rclcpp`, use `roslens-m0-lyrical:test` and select `rclcpp`. Runtime, lint, and full upstream package-matrix coverage remain outside these measured runs.
