# Source dependency diagnostics

The workspace has one local message package and two source twins. The healthy twin declares the packages required by its literal ROS imports and includes. The fault twin omits those declarations and puts an installed launch file's dependency under `test_depend`.

```sh
uv run --locked lens workspace diagnose fixtures/ws_dep_sources
uv run --locked pytest -q packages/lens-workspace/tests/test_source_dependencies.py
```

The expected report has five DEP-001 source anchors and one DEP-003 warning in the fault package. It omits the standard-library, unknown vendor and conditional references. The healthy package and local message package have no findings. These fixtures exercise the static reader and require no ROS installation.
