# Offline scaffold request evaluation

The [30 labelled prompts](cases.json) cover ordinary, lifecycle and composable nodes, service and action clients and servers, and interface packages. Service and action cases use both languages and exercise the Python default when the user omits a language. Each prompt names a distinct buildable package. The expected fields describe the template, language, package name, namespace and period independently of the parser output.

The offline parser resolves a single request with a supported scaffold description and a literal package name. Natural-language descriptions use **named** or **called** before the name. The canonical template identifier also works directly before the name. Attach an absolute ROS namespace and a millisecond period where the selected template exposes them. Examples include “Create a C++ lifecycle node named camera_health under /bench” and “Scaffold node_py route_status with a 250 ms heartbeat period.”

```sh
uv run --locked pytest -q packages/lens-workspace/tests/test_scaffold_intent.py
```

The static test matches every expected field, renders via the normal scaffold renderer, and checks that preview leaves the workspace untouched. It applies the preview with its exact digest in a disposable workspace and checks the package scanner, code graph and DEP and CONC diagnostics. Separate controls exercise launch and parameter fragments, requests for custom logic, ambiguous instructions, and the renderer's path and target validation. The build denominator contains only the 30 packages.

Run `uv run --locked python fixtures/eval_generation/verify_naming.py` with the Jazzy test image installed to verify inferred source names. The hosted Jazzy run built `stateProbe.py` and `StateProbe.cpp` via the normal CLI verifier. Both passed lint, build, tests, smoke and Doctor, and the workspace files matched their initial contents. [Hosted check](https://github.com/DRG-X/roslens/actions/runs/48839284009)

Run the build evaluation with an already installed local image.

```sh
bash fixtures/eval_generation/run_build.sh jazzy
```

On Jazzy image `sha256:c27ebd24dc59b2f0e46a66d5479e68fff32d8340e733dc560d39e8be97080db3`, 30 of 30 packages passed configured Ruff and ROS linters, compiled, and passed their colcon tests in the final run. Each case used a fresh overlay inside a network-disabled, read-only container. The initial run passed 29 of 30 and exposed a line-length failure in the generated Python setup file for `progress_observer`. The final run used the corrected template. The corpus covers deterministic scaffolds. General custom logic and external provider validation remain pending.

Verify an individual generated package in the CLI or an explicitly enabled loopback dashboard. The verifier runs static checks, ROS lint, build and tests, then observes a launched node for ten seconds. Interface packages use their installed-structure tests. [Quickstart](../../docs/QUICKSTART.md#offline-tools)

Doctor evaluates the nodes, topic endpoints, QoS policies and services observed at the end of the smoke test. A generated Python node on Humble, Python service server on Jazzy and C++ node on Lyrical each completed the five stages with zero Doctor findings. A recorded QOS-001 fixture fails the final gate. CLI tests verify that failed checks leave the workspace untouched. Time-series and TF checks require a longer observation with the live observer. [Doctor tests](../../packages/lens-workspace/tests/test_scaffold_doctor.py)

Sandboxed Chromium displayed the Jazzy Doctor result beside the exact patch digest. The same dashboard run verified workspace-based language selection and explicit template overrides. [Browser tests](../../packages/web/tests/dashboard.spec.mjs)

Run the bounded correction fixture through the real Jazzy verifier with a zero-cost local adapter.

```sh
docker build --file docker/m0.Dockerfile --tag roslens-m0-jazzy:test docker
uv run --locked python fixtures/eval_generation/verify_provider.py
```

On Jazzy image `sha256:6504a17294078061e3e8474e0d441a695ac6b67360d4e5a2595b5da5a97f8de3`, the valid 64-character heartbeat text rendered a 109-column Python line. Static checks accepted the source and the isolated Jazzy container rejected it with `E501` against the 99-column limit. The second proposal passed lint, build, colcon tests, a ten-second Cyclone DDS launch observation and Doctor. The loopback API preview left the workspace empty. Approval wrote the exact nine reviewed files, and undo removed them. The adapter received the original prompt, the `failed_verification` correction code and an empty list of completed checks.

The reviewed adapter now includes the normalized `E501` code when the Python lint summary reports a long generated line. The Messages wire test verifies that the provider receives this code on its repair turn and that the private sandbox log stays local. The private Jazzy rehearsal at `b2aac73` verified the actual lint failure, the corrected build and smoke checks, and exact apply and undo of the nine files. [Hosted rehearsal](https://github.com/DRG-X/roslens/actions/runs/50365999118/job/155381043486)

The short corrected proposal can add a cyclic heartbeat to the `TODO(lens)` payload region. The provider selects a bounded tick count. The trusted template supplies the counter, wraps it to one and keeps the publisher call outside that region. In the staged Jazzy filesystem, zero-cost proposals for plain Python and C++ nodes both passed lint, build, tests, the ten-second launch check and Doctor. On a separate loopback run with a 200 ms timer, each of Fast DDS and Cyclone DDS delivered eight consecutive messages per node with the expected `ready:1`, `ready:2`, `ready:3` cycle. Run `ros2 topic echo /lab/provider_probe/status` while the corrected fixture package is running to see the equivalent Python cycle.

A separate mock sandbox control completed three consecutive failed attempts and returned the local log with no apply token. [API tests](../../packages/lens-server/tests/test_scaffold_verify.py)
