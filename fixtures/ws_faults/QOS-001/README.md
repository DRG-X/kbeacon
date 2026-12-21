# QOS-001 fixture

The best-effort publisher `/fixture_qos_publisher` offers string messages on
`/fixture_qos`. The reliable subscription `/fixture_qos_subscriber` requests
a guarantee the publisher cannot offer. The recorder must capture both
endpoints and the QOS-001 harness must emit one error for the mismatch.
