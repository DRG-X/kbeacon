# Explicit rclpy numeric parameter types

Run `uv run --locked lens workspace diagnose fixtures/ws_param_explicit`.
The node declares `ticks` as an integer and `gain` as a double. Neither
declaration provides a default. The diagnostic points to the two conflicting
values and the misspelled key. The healthy file must have no findings.

On sourced ROS 2, run `python3 fixtures/ws_param_explicit/verify.py` in an
isolated domain. The healthy file must set both parameters. A typo must
leave `ticks` declared without creating `tics`. The numeric faults must
each raise InvalidParameterTypeException for the expected key. The empty
batch namespace makes the test independent of Humble's override order.
