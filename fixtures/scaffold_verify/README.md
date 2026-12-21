# Isolated scaffold verification

Run the check from the repository root after workspace setup. It uses a local ROS image prepared by `make integration ROS_DISTRO=jazzy`, identifies the exact image before launch, and disables image pulls during verification.

```sh
bash fixtures/scaffold_verify/run.sh jazzy
```

The final fixture also passed with `humble` and `lyrical`. Each supported distro ran two passing package tests and four 10-second live heartbeat checks. The tuned parameter read back as `210` ms and Doctor reported `100/100` in all three runs.

The fixture previews and digest-applies `node_py`, `node_cpp`, `launch_py`, and `params_yaml` inside a temporary directory. It checks manifests, source parsing, and the implemented DEP checks before starting Docker. The mount contains the generated files, fixture scripts, RosLens observer, Ruff, and locked Python dependencies. Docker mounts it read-only and uses an isolated loopback network, an unprivileged user, a read-only root filesystem, and bounded CPU, memory, PID, and runtime limits.

Inside the container, Ruff, `ament_flake8`, `ament_cpplint`, and `ament_lint_cmake` check generated source and build files. The C++ linter omits only the copyright header check so each project author can supply their own attribution. Colcon builds the two packages with C++ warnings treated as errors and requires a passing test in each package. The generated tests check the Python node's declared heartbeat configuration and the C++ package's installed executable, launch file, and parameter file. The smoke check runs the two installed launch files, the standalone launch file, and a node using the standalone parameter YAML. It verifies repeated ROS heartbeats for 10 seconds, reads the configured parameter through ROS, and sends the captured graph to `lens doctor --fail-on error` on the host.

The remaining template catalogue, CONC rules, Generate UI integration, and iterative validation of 30 generation prompts have separate acceptance requirements.

The fixture invokes the existing colcon, ament lint, and ROS CLI tools from the test image. The Python template uses the `test` extra that colcon recognizes. [Colcon package selection](https://github.com/colcon/colcon-core/blob/6bfb100bd8a9979e2903210f7a97724d6b8cf2c6/colcon_core/package_selection/__init__.py) · [Colcon test extras](https://github.com/colcon/colcon-core/blob/6bfb100bd8a9979e2903210f7a97724d6b8cf2c6/colcon_core/package_augmentation/python.py) · [ROS 2 Python package template](https://github.com/ros2/ros2cli/blob/c56806252755245561a3d2f7bfad8eac266a5d2e/ros2pkg/ros2pkg/resource/ament_python/setup.py.em) · [Ament linters](https://github.com/ament/ament_lint/tree/9121ac787058642730206a52daba614f9c86b0fb)
