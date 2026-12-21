# RosLens

Diagnose ROS 2 graph, QoS and timing issues from live observations or recorded evidence.

## Development quickstart

Install Python 3.12, [uv](https://docs.astral.sh/uv/), Node.js 24 and Make. From the root of this checkout, run the following commands.

```sh
make setup
make test
npm run build --prefix packages/web
uv run --locked lens server --snapshot fixtures/snapshots/jazzy-fastrtps-qos_001.json --open
```

Inspect QOS-001 in Findings. Compare the publisher's offered reliability with the subscriber's request. The captured graph works offline without ROS or API credentials.

[Quickstart](docs/QUICKSTART.md) · [Known limits](docs/KNOWN_LIMITS.md) · [Privacy](docs/PRIVACY.md) · [Contributing](CONTRIBUTING.md) · [License](LICENSE) · [Trademarks](TRADEMARKS.md)

RosLens is a development and diagnostics tool. It is not a safety-critical monitor and never actuates the robot.

Not affiliated with or endorsed by Open Robotics.
