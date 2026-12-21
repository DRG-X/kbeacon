# Launch executable fixture

This local `ament_python` package declares one console script. The checker should report the missing reference and leave the installed, external, and substituted references alone.

```sh
uv run --locked lens workspace diagnose fixtures/ws_launch_executables
uv run --locked pytest -q packages/lens-workspace/tests/test_launch_executables.py
```

The `frontends/` cases exercise the same package through direct XML and YAML launch files. Place copies in a disposable workspace to reproduce the source anchors.

```sh
fixture="$PWD/fixtures/ws_launch_executables"
scratch=$(mktemp -d)
cp -R "$fixture/launch_executable_fixture" "$scratch/"
cp "$fixture"/frontends/* "$scratch/launch_executable_fixture/launch/"
uv run --locked lens workspace diagnose "$scratch"
```

In a sourced Jazzy shell, build the original package into a temporary overlay and run the frontend files by path. The available cases exit successfully. The missing cases fail with `executable 'missing_entry' not found`.

```sh
colcon --log-base "$scratch/log" build --base-paths "$fixture/launch_executable_fixture" \
  --build-base "$scratch/build" --install-base "$scratch/install"
source "$scratch/install/setup.bash"
ros2 launch "$fixture/frontends/available.launch.xml"
ros2 launch "$fixture/frontends/missing.launch.xml"
ros2 launch "$fixture/frontends/available.launch.yaml"
ros2 launch "$fixture/frontends/missing.launch.yaml"
```

The Jazzy integration job also builds a separate overlay with the same entry point moved from `setup.py` into `[options.entry_points]` in `setup.cfg`. The verification checks the generated ROS libexec path, then launches both XML and YAML controls and checks the missing-executable diagnostic. In a sourced, network-isolated Jazzy environment, run `bash fixtures/ws_launch_executables/verify_declarative.sh`.

The same verification builds a second overlay after removing `data_files`. Both workspaces contain `launch/available.launch.py` in source. Only the overlay with the declared share install contains it after `colcon build`. The ROS-free tests check the omitted declaration and leave custom `setup.cfg` data-file installs unresolved.

The disposable Jazzy setup also installs
`glob(os.path.join("defaults", "*.yaml")) + glob("defaults/[tu]*.yml")`
into the package config directory. It compares the bytes of `available.yaml`
and `tuning.yml`, and checks that `excluded.yml`, `not_selected.yml` and
the absent `missing.yaml` were left out. The ROS-free controls check the exact quoted
launch location and abstain on unresolved patterns.

### Combined Python console scripts

The [source-anchor control](../../packages/lens-workspace/tests/test_launch_executables.py)
replaces the fixture's single list with these expressions in a temporary copy.

```python
scripts = [f"installed = {package_name}.command:main"]
# In setup(...)
entry_points = {
    "console_scripts": scripts + ["second = " + package_name + ".command:main"],
}
```

Setuptools 84.2.1 built a local wheel from this variant. Its
`*.dist-info/entry_points.txt` contained exactly `installed` and `second`,
both resolving to `launch_executable_fixture.command:main`.
The scanner resolved the second entry's source file and diagnosed only
`missing_entry`. Scanning never loads or executes the setup module.
