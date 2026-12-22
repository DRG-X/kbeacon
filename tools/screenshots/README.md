# Capture a local fixture run

From the repository root, after `make setup`, build the dashboard and start the isolated server.

```sh
npm run build --prefix packages/web
ROSLENS_CAPTURE=1 ROSLENS_DASHBOARD_TEST_PORT=38180 uv run --locked python packages/web/tests/fixture_server.py
```

In another terminal run the following command, then stop the server with Ctrl+C.

```sh
ROSLENS_CHROMIUM="$(command -v chromium)" node tools/screenshots/capture.cjs /tmp/roslens-captures
```

Use only this test server. It replays the QoS and healthy fixtures, loads the recorded Nav2 simulation and generates a sample bag in temporary storage. The server adjusts snapshot times for replay ordering. The graph follows the recorded command velocity topic. Doctor runs against the separate healthy source. The answer uses local evidence. No live robot or provider is involved.

The script blocks off-origin requests and checks visible text for common local paths, addresses and email. Review all twelve images at native resolution for identifiers before sharing. Keep evidence IDs collapsed. Expect platform font rendering and rasterization differences between Chromium versions.
