# KBeacon

Trace a silent ROS 2 topic from a diagnostic finding to the publisher and subscriber policies behind it.

![Recorded KBeacon demo from QOS-001 through graph and endpoint evidence](docs/demo.gif)

## First run

Use the signed KBeacon Linux archive from the release page. The [quickstart](docs/QUICKSTART.md) covers installation, the recorded demo and the live handoff. The distribution is named `roslens` and installs the `roslens` and `lens` commands.

1. Run `roslens demo`. Follow the QOS-001 finding to the graph and inspect the reliability mismatch. Switch to the healthy capture to compare. No ROS installation, robot or API key is needed.
2. Stop the demo with Ctrl+C, source your ROS environment and run `roslens setup` to check the interpreter, port and dashboard.
3. Run `roslens up --open`. Confirm the dashboard shows your live nodes before interpreting findings. A recorded demo is separate from a live diagnosis.

## From source

Install Python 3.12, [uv](https://docs.astral.sh/uv/), Node.js 24 and Make. Run these commands from the checkout.

```sh
make setup
npm run build --prefix packages/web
uv run --locked roslens demo
```

For a command-line reproduction, try `uv run --locked roslens doctor --snapshot fixtures/snapshots/jazzy-fastrtps-qos_001.json`. Exit status 1 indicates the expected error finding.

## What to inspect

- Compare offered and requested QoS, transform relationships and observed timing.
- Check workspace dependencies and launch declarations against the available source.
- Inspect recording gaps and produce a local report. Use regression checks to compare scenarios.

The dashboard starts on loopback. Deterministic analysis works offline. Model calls require separate configuration and review. Measuring a topic requires receiving its messages. Short Nav2 measurements exceeded the CPU target and the continuous memory test is open.

[Quickstart](docs/QUICKSTART.md) · [Known limits](docs/KNOWN_LIMITS.md) · [Privacy](docs/PRIVACY.md) · [Contributing](CONTRIBUTING.md) · [License](LICENSE) · [Trademarks](TRADEMARKS.md)

To uninstall a pipx installation, run `pipx uninstall roslens`.

KBeacon is a development and diagnostics tool. It is not a safety-critical monitor and never actuates the robot.

Not affiliated with or endorsed by Open Robotics.
