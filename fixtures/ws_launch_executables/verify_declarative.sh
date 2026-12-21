#!/usr/bin/env bash
# Run in the network-isolated Jazzy fixture with ROS sourced.
set -euo pipefail
fixture=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
package=launch_executable_fixture
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
src="$stage/src/$package"
mkdir -p "$stage/src"
cp -R "$fixture/$package" "$src"
mkdir "$src/defaults"
printf '/**:\n  ros__parameters:\n    enabled: true\n' > "$src/defaults/available.yaml"
cp "$src/defaults/available.yaml" "$src/defaults/excluded.yml"
printf '/**:\n  ros__parameters:\n    extra: true\n' > "$src/defaults/tuning.yml"
cp "$src/defaults/tuning.yml" "$src/defaults/not_selected.yml"
sed -i '1i import os\nfrom glob import glob' "$src/setup.py"
sed -i '/^    data_files=\[/a\        (os.path.join("share", package_name, "config"), glob(os.path.join("defaults", "*.yaml")) + glob("defaults/[tu]*.yml")),' "$src/setup.py"
sed -i '/^    entry_points=/,$d' "$src/setup.py"
printf ')\n' >> "$src/setup.py"
printf '\n[options.entry_points]\nconsole_scripts =\n    installed = %s.command:main\n' \
  "$package" >> "$src/setup.cfg"

cd "$stage"
if ! colcon build --executor sequential > "$stage/build.log" 2>&1; then
  cat "$stage/build.log" >&2
  exit 1
fi

omitted="$stage/no-data-files"
mkdir -p "$omitted/src"
cp -R "$src" "$omitted/src/$package"
sed -i '/^    data_files=\[/,/^    \],/d' "$omitted/src/$package/setup.py"
(
  cd "$omitted"
  if ! colcon build --executor sequential > "$omitted/build.log" 2>&1; then
    cat "$omitted/build.log" >&2
    exit 1
  fi
  test -f "$omitted/src/$package/launch/available.launch.py"
  test ! -e "$omitted/install/$package/share/$package/launch/available.launch.py"
)
config="$stage/install/$package/share/$package/config"
cmp "$src/defaults/available.yaml" "$config/available.yaml"
cmp "$src/defaults/tuning.yml" "$config/tuning.yml"
test ! -e "$config/not_selected.yml"
test ! -e "$config/excluded.yml"
test ! -e "$config/missing.yaml"
printf 'Python config glob union installed available.yaml and tuning.yml and excluded the unmatched and missing files\n'
test -f "$stage/install/$package/share/$package/launch/available.launch.py"
printf 'Python data_files installed available.launch.py only in the declared overlay\n'

set +u
source "$stage/install/setup.bash"
set -u
test -x "$stage/install/$package/lib/$package/installed"

for format in xml yaml; do
  healthy="$fixture/frontends/available.launch.$format"
  fault="$fixture/frontends/missing.launch.$format"
  if ! timeout 15s ros2 launch "$healthy" > "$stage/healthy.log" 2>&1 ||
    ! grep -Fq 'process has finished cleanly' "$stage/healthy.log"; then
    cat "$stage/healthy.log" >&2
    exit 1
  fi
  if timeout 15s ros2 launch "$fault" > "$stage/fault.log" 2>&1 ||
    ! grep -Fq "executable 'missing_entry' not found" "$stage/fault.log"; then
    cat "$stage/fault.log" >&2
    exit 1
  fi
  printf 'setup.cfg %s launch found the installed executable and rejected missing_entry\n' "$format"
done
