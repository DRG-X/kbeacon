# Python and C++ service scaffolds

The `service_server` template answers `std_srvs/srv/Trigger` requests for the relative service name `ready`. The reply reports the example server's availability. The `service_client` template checks discovery before issuing asynchronous requests, keeps one outstanding request, and discards expired requests on a later timer tick. Clients and servers in the same namespace resolve the same endpoint.

Python is the default for both templates. Choose C++ with `--language cpp` or the **Scaffold language** selector in Workspace.

```sh
uv run --locked lens scaffold service_server ready_server --namespace /demo --json
uv run --locked lens scaffold service_client ready_client --language cpp \
  --namespace /demo --json
```

Review the generated diff before applying its digest through the CLI. The client installs launch and parameter files. The server installs its launch file and executable.

## Verification

```sh
bash fixtures/scaffold_managed/run.sh jazzy services
```

The shared runner mounts generated source read-only, disables networking and uses the installed ROS test image. Before building, the fixture checks the service and client anchors and exact message types in the code graph. It runs the workspace's DEP and CONC rules. The focused authoring test verifies that removing the service dependency emits DEP-001 and replacing the async call with a synchronous call in the timer emits CONC-001.

Each supported local image passed the configured linters and all four package tests. The 10-second smoke test counts cross-language replies. Direct probes verified both servers returned the expected message. Doctor scored 100/100 on each captured graph.

| ROS distro | Local image ID | C++ client replies | Python client replies |
| --- | --- | ---: | ---: |
| Humble | `sha256:33401b33f2906c9f71e9dfdae3e6cc813c2fefe007c87222244b6b2c0e6eb206` | 10 | 10 |
| Jazzy | `sha256:c27ebd24dc59b2f0e46a66d5479e68fff32d8340e733dc560d39e8be97080db3` | 10 | 9 |
| Lyrical | `sha256:dfa082db079301064700a94b6bd7acb9071d137683e52040c33811a779195f56` | 10 | 9 |

The Chromium fixture chose a C++ service client through Workspace and checked the generated async call and Trigger include. The CLI preview left the workspace untouched. Applying its exact digest created the reviewed files, and Undo removed them again in the disposable workspace.
