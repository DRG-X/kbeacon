# ROS interface package scaffold

The `interfaces_pkg` template creates one ament CMake package with a bounded status message, a status lookup service and a collection progress action. The ROS generators produce Python and C++ types from the same definitions.

```sh
uv run --locked lens scaffold interfaces_pkg robot_interfaces --json
bash fixtures/scaffold_interfaces/run.sh jazzy
```

The preview uses the standard digest-gated apply and undo path. The fixture checks the source and manifest before running colcon and the configured ROS linters in a network-isolated container.

Humble, Jazzy and Lyrical each passed the package test and configured linters. Every run showed all three installed definitions through the ROS CLI, round-tripped six generated Python message types and compiled a separate C++ consumer against the installed package. [Local test images](../scaffold_managed/)
