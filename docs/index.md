# Diagnose a ROS 2 connection

A publisher and a subscriber can agree on the topic and type and still exchange no data. Try that case locally with `roslens demo`, then compare the two reliability policies in [QOS-001](rules/QOS-001.md).

1. [Start with a recording or a live graph](QUICKSTART.md).
2. [Find the rule behind a diagnosis](rules/index.md).
3. [Check the limits of the measurement](KNOWN_LIMITS.md).
4. [Use KBeacon from your coding agent](MCP.md).

## Before connecting a robot

Review [local data and optional transfers](PRIVACY.md), [discovery](DISCOVERY.md) and the [threat model](THREAT_MODEL.md).

KBeacon is a development and diagnostics tool. It is not a safety-critical monitor and never actuates the robot.

- [Local key storage and provider access](KEYS.md)
