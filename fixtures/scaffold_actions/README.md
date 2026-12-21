# Python and C++ action scaffolds

The `action_server` template computes a Fibonacci sequence for indices 0 through the requested order. It accepts orders from 0 through 20 and publishes the computed sequence as feedback before succeeding. The `action_client` template polls for discovery at the configured timer interval, sends a single asynchronous goal of order 8 and logs the result. It stops its timer after sending the goal. A server and client in the same namespace use the relative action name `fibonacci`.

Both templates default to Python. Choose C++ with `--language cpp` or the **Scaffold language** selector in Workspace.

```sh
uv run --locked lens scaffold action_server fibonacci_server --namespace /demo --json
uv run --locked lens scaffold action_client fibonacci_client --language cpp \
  --namespace /demo --json
```

Review the generated diff before applying its digest through the CLI. Both packages include a launch file. The client includes a parameter YAML file for its discovery interval.

## Verification

```sh
bash fixtures/scaffold_managed/run.sh jazzy actions
```

The fixture checks source anchors, the declared action type and the available DEP and CONC rules before starting Docker. The shared runner uses a local ROS image, read-only generated sources and an isolated network. The smoke test exercises both cross-language directions, rejects order 21, verifies the zero-order result and checks the live action registrations.

Each local image passed the configured linters, all four builds and all four colcon tests. In the smoke test each generated client received exactly one expected result from its opposite-language server. Doctor scored 100/100. The comparison matched all four generated nodes by exact name and identified the test probe as runtime-only.

| ROS distro | Local image ID |
| --- | --- |
| Humble | `sha256:33401b33f2906c9f71e9dfdae3e6cc813c2fefe007c87222244b6b2c0e6eb206` |
| Jazzy | `sha256:c27ebd24dc59b2f0e46a66d5479e68fff32d8340e733dc560d39e8be97080db3` |
| Lyrical | `sha256:dfa082db079301064700a94b6bd7acb9071d137683e52040c33811a779195f56` |

Chromium selected the C++ action client in Workspace and displayed its generated asynchronous goal and result calls. The CLI preview left an empty workspace untouched. Applying the reviewed digest wrote the generated package, and Undo removed the package again.
