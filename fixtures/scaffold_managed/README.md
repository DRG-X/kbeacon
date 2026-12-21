# Lifecycle and component scaffolds

The scaffold catalogue includes `lifecycle_py`, `lifecycle_cpp` and `composable_cpp`. The two lifecycle nodes start unconfigured and publish the example heartbeat only while active. The component builds as a shared library, registers with the ament index and launches in ROS 2's component container.

The dashboard previews the generated files. The CLI can apply the same preview after explicit digest approval and undo the resulting change.

```sh
uv run --locked lens scaffold lifecycle_py robot_status --namespace /demo --json
uv run --locked lens scaffold composable_cpp robot_status --namespace /demo --json
```

## Verification

```sh
bash fixtures/scaffold_managed/run.sh jazzy
```

The runner selects an already installed test image by ID, disables pulls and network access, and uses a read-only container with bounded CPU, memory, PIDs and runtime. On the host it applies reviewed bytes to a disposable workspace, checks the generated code graph for all three private status publishers and runs the available dependency and concurrency diagnostics. The container runs Ruff, `ament_flake8`, `ament_cpplint` and `ament_lint_cmake`, builds with C++ warnings treated as errors, and runs each package's colcon tests. The C++ checks inspect the installed executable or registered and installed component, launch file and parameters.

The verified runs each passed all three package tests. Both lifecycle nodes stayed silent before activation and after deactivation. Doctor scored 100/100 on each captured graph.

| ROS distro | Local image ID | Python lifecycle heartbeats | C++ lifecycle heartbeats | Component heartbeats |
| --- | --- | ---: | ---: | ---: |
| Humble | `sha256:33401b33f2906c9f71e9dfdae3e6cc813c2fefe007c87222244b6b2c0e6eb206` | 83 | 84 | 84 |
| Jazzy | `sha256:c27ebd24dc59b2f0e46a66d5479e68fff32d8340e733dc560d39e8be97080db3` | 82 | 84 | 83 |
| Lyrical | `sha256:dfa082db079301064700a94b6bd7acb9071d137683e52040c33811a779195f56` | 84 | 84 | 83 |

Each heartbeat count covers ten seconds of real ROS traffic.

The Jazzy source-to-runtime check matched all three generated nodes by exact name and observed no code-only nodes or endpoint differences. The live component container and launch helpers appeared as runtime-only nodes. The service and action fixture lanes run the same comparison. [Verifier](verify_join.py)

Same-origin requests returned read-only previews for all three templates. The CLI applied those exact digests and restored each temporary workspace through Undo. ROS API references
