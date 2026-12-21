# CMake launch executable fixture

This `ament_cmake` package installs the `available` target and `smoke` script to its ROS package executable directory. It also declares a `missing` target without a package-local install rule. The checker reports only the `missing` launch reference. The negative control adds that target to the existing install declaration.

```sh
uv run --locked lens workspace diagnose fixtures/ws_launch_cmake
uv run --locked pytest -q packages/lens-workspace/tests/test_launch_executables.py
```

In the local Jazzy image `sha256:c27ebd24dc59b2f0e46a66d5479e68fff32d8340e733dc560d39e8be97080db3`, the package built with C++ warnings treated as errors. `ros2 pkg executables cmake_launch_fixture` listed `available` and `smoke`. The `missing` binary existed in the build tree, and `ros2 launch cmake_launch_fixture build.launch.py` reported the expected libexec lookup error. The test ran in a network-disabled container.
