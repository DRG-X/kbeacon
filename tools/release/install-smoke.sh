#!/usr/bin/env bash
# test-m0.sh creates a distro-pinned image with the two live graph controls.
set -euo pipefail
distro=${1:?ROS distro}
case "$distro" in
  humble) python=3.10 ;;
  jazzy) python=3.12 ;;
  lyrical) python=3.14 ;;
  *) exit 2 ;;
esac
base=roslens-m0-$distro:test
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
npm run build --prefix packages/web
for package in lens-core lens-server roslens lens-migrate lens-bags lens-ci lens-workspace; do
  uv build --package "$package" --wheel --out-dir "$stage/wheels"
done
uv export --locked --all-extras --no-dev --no-emit-workspace \
  --output-file "$stage/runtime.txt" >/dev/null
uv venv --python "$python" "$stage/venv"
mkdir "$stage/context"
ROSLENS_WHEELHOUSE_PYTHON="$stage/venv/bin/python" tools/release/wheelhouse.sh "$stage" "$stage/context/wheelhouse"
chmod 755 "$stage/context/wheelhouse"
chmod a+r "$stage/context/wheelhouse/"*.whl
docker build -f docker/install.Dockerfile --build-arg BASE="$base" -t roslens-pipx:test docker
docker build --network none -f docker/release.Dockerfile --build-arg BASE="$base" \
  --build-arg "ROSLENS_REVISION=$(git rev-parse HEAD)" -t roslens-image:test "$stage/context"
opts=(--rm --network none -e ROS_DOMAIN_ID=73 -e ROS_LOCALHOST_ONLY=1
  --mount "type=bind,src=$PWD/tools/release/smoke.py,dst=/smoke.py,readonly")
docker run "${opts[@]}" --mount "type=bind,src=$stage/context/wheelhouse,dst=/wheelhouse,readonly" roslens-pipx:test
docker run "${opts[@]}" --entrypoint /ros_entrypoint.sh roslens-image:test python3 /smoke.py
