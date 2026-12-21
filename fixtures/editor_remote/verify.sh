#!/usr/bin/env bash
# Exercise official VS Code remote extensions on disposable Linux hosts.
set -euo pipefail

mode=${1:?choose ssh, container or container-generated}
stage=${2:?supply the private editor candidate directory}
checkout=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
profile="$stage/$mode"
fixture_name="roslens-$mode-workspace"
visible_name="$fixture_name"
workspace="$profile/$fixture_name"
mkdir -m 0700 -p "$profile/user/User" "$profile/extensions" "$workspace"
printf 'print("RosLens remote probe")\n' > "$workspace/probe.py"
printf 'cmake_minimum_required(VERSION 3.16)\n' > "$workspace/CMakeLists.txt"
cp -- "$stage/roslens.vsix" "$workspace/roslens.vsix"
code_args=(--disable-telemetry --disable-gpu --skip-welcome --skip-release-notes
           --user-data-dir "$profile/user" --extensions-dir "$profile/extensions")
case "$mode" in
  ssh)
    extension=ms-vscode-remote.remote-ssh
    remote=ssh-remote+roslens-probe
    port=39228
    debug_port=39229
    ssh-keygen -q -t ed25519 -N '' -f "$profile/host-key"
    ssh-keygen -q -t ed25519 -N '' -f "$profile/key"
    printf '[127.0.0.1]:%s %s\n' "$port" "$(cut -d' ' -f1-2 "$profile/host-key.pub")" > "$profile/known_hosts"
    cat > "$profile/ssh_config" <<CONFIG
Host roslens-probe
  HostName 127.0.0.1
  Port $port
  User $(id -un)
  IdentityFile $profile/key
  IdentitiesOnly yes
  BatchMode yes
  StrictHostKeyChecking yes
  UserKnownHostsFile $profile/known_hosts
CONFIG
    cat > "$profile/sshd_config" <<CONFIG
Port $port
ListenAddress 127.0.0.1
HostKey $profile/host-key
AuthorizedKeysFile $profile/key.pub
PidFile $profile/sshd.pid
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin no
PubkeyAuthentication yes
AuthenticationMethods publickey
UsePAM yes
StrictModes yes
AllowUsers $(id -un)
CONFIG
    sudo install -d -m 0755 /run/sshd
    sudo /usr/sbin/sshd -f "$profile/sshd_config" -E "$profile/sshd.log"
    trap 'sudo kill "$(cat "$profile/sshd.pid")"' EXIT
    if ! ssh -F "$profile/ssh_config" roslens-probe true; then
      sudo tail -20 "$profile/sshd.log" >&2
      exit 1
    fi
    jq -n --arg config "$profile/ssh_config" --arg server "$profile/server" \
      '{"remote.SSH.configFile":$config,"remote.SSH.serverInstallPath":{"roslens-probe":$server},
        "remote.SSH.remotePlatform":{"roslens-probe":"linux"}}' \
      > "$profile/user/User/settings.json"
    remote_workspace="$workspace"
    read_remote() {
      local server folder
      printf -v server '%q' "$profile/server"
      printf -v folder '%q' "$remote_workspace"
      ssh -F "$profile/ssh_config" roslens-probe \
        "export ROSLENS_SERVER_HOME=$server ROSLENS_REMOTE_WORKSPACE=$folder; $1"
    }
    ;;
  container|container-generated)
    extension=ms-vscode-remote.remote-containers
    debug_port=39230
    local_hex=$(printf '%s' "$workspace" | od -A n -t x1 -v | tr -d ' \n')
    remote="dev-container+$local_hex"
    if [[ "$mode" == container-generated ]]; then
      uv run --project "$checkout" --locked python - "$workspace" <<'PY'
import sys
from pathlib import Path

from lens_workspace.authoring import apply_preview, preview_changes
from lens_workspace.authoring_scaffold import ScaffoldSpec, render_scaffold

workspace = Path(sys.argv[1])
files = render_scaffold(ScaffoldSpec("devcontainer", "roslens_remote_probe", distro="jazzy"))
preview = preview_changes(workspace, files)
apply_preview(preview, expected_digest=preview.digest)
PY
      remote_workspace=$(jq -er '.workspaceFolder' "$workspace/.devcontainer/devcontainer.json")
      # Before the remote resolves, the isolated window shows the remote folder.
      visible_name=$(basename -- "$remote_workspace")
    else
      remote_workspace="$workspace"
      mkdir -- "$workspace/.devcontainer"
      image=$(awk 'NR == 1 && $1 == "FROM" {print $2}' "$checkout/docker/release.Dockerfile")
      jq -n --arg image "$image" --arg destination "$remote_workspace" \
        '{name:"RosLens remote probe",image:$image,workspaceFolder:$destination,
          workspaceMount:("source=${localWorkspaceFolder},target="+$destination+",type=bind")}' \
        > "$workspace/.devcontainer/devcontainer.json"
    fi
    read_remote() {
      local container
      container=$(docker ps --filter "label=devcontainer.local_folder=$workspace" --format '{{.ID}}')
      [[ -n "$container" && "$container" != *$'\n'* ]] || return 1
      docker exec -e "ROSLENS_REMOTE_WORKSPACE=$remote_workspace" "$container" \
        sh -c "export ROSLENS_SERVER_HOME=\$HOME/.vscode-server ROSLENS_SERVER_MOUNT=/vscode/vscode-server; $1"
    }
    ;;
  *) echo 'Choose ssh, container or container-generated.' >&2; exit 2 ;;
esac

stop_editor() {
  kill "$editor_pid" "$trust_pid" 2>/dev/null || true
  if [[ "$mode" == ssh ]]; then
    sudo kill "$(cat "$profile/sshd.pid")"
  elif [[ "$mode" == container-generated ]]; then
    local container
    container=$(docker ps -aq --filter "label=devcontainer.local_folder=$workspace")
    if [[ -n "$container" && "$container" != *$'\n'* ]]; then
      docker rm -f "$container" >/dev/null
    fi
  fi
}

report_window() {
  local frame="$profile/remote-window.png"
  if import -window root "$frame" 2>/dev/null; then
    tesseract "$frame" stdout 2>/dev/null | sed -n '1,35p'
  fi
}

timeout 90s code "${code_args[@]}" --install-extension "$extension"
code "${code_args[@]}" --list-extensions --show-versions | grep -F "$extension@"
/usr/share/code/code "${code_args[@]}" --new-window --locale en-US \
  --remote-debugging-address=127.0.0.1 --remote-debugging-port="$debug_port" \
  --folder-uri "vscode-remote://$remote$remote_workspace" > "$profile/editor.log" 2>&1 &
editor_pid=$!
node "$checkout/fixtures/editor_remote/trust-workspace.cjs" "$debug_port" "$visible_name" \
  > "$profile/trust.log" 2>&1 &
trust_pid=$!
trap stop_editor EXIT
deadline=$((SECONDS + 180))
until read_remote 'find "$ROSLENS_SERVER_HOME" -name remoteexthost.log -print -quit 2>/dev/null; true' |
  grep -q 'remoteexthost.log'; do
  if ((SECONDS >= deadline)); then
    find "$profile/user/logs" -type f \( -name 'remoteContainers-*.log' -o -iname '*ssh*.log' \) \
      -exec tail -n 35 {} \; >&2
    if [[ "$mode" == container* ]]; then
      docker ps --format '{{.Names}} {{.Label "devcontainer.local_folder"}}' >&2
    fi
    tail -n 20 "$profile/editor.log" "$profile/trust.log" >&2
    report_window >&2
    echo "No workspace extension host attached for $mode." >&2
    exit 1
  fi
  sleep 2
done
printf 'VS Code %s created a remote extension host.\n' "$mode"
if [[ "$mode" == container-generated ]]; then
  read_remote '
    set -eu
    test "$(id -un)" = ros
    test "$(id -u)" != 0
    test "$ROS_DISTRO" = jazzy
    test "$ROSLENS_REMOTE_WORKSPACE" = /workspace
    probe=$(mktemp -p "$ROSLENS_REMOTE_WORKSPACE" .roslens-mount-probe.XXXXXX)
    rm -- "$probe"
    printf "The generated Jazzy host runs as ros and can write its workspace mount.\n"
  '
fi
# Install with the running workspace host's distribution. The desktop CLI's
# install mode manages local extensions, even when given --remote.
read_remote '
  set -eu
  log=$(find "$ROSLENS_SERVER_HOME" -name remoteexthost.log -print -quit)
  server_data=${log%/data/logs/*}
  if [ "$server_data" = "$log" ]; then
    printf "Could not locate the running extension host data directory.\n" >&2
    exit 1
  fi
  server=$(find -L "$server_data" -path "*/bin/code-server" -type f -print -quit)
  if [ -z "$server" ] && [ -d "${ROSLENS_SERVER_MOUNT:-}" ]; then
    server=$(find -L "$ROSLENS_SERVER_MOUNT" -path "*/bin/code-server" -type f -print -quit)
  fi
  if [ ! -x "$server" ]; then
    printf "No executable VS Code Server was found at %s or %s.\n" "$server_data" "${ROSLENS_SERVER_MOUNT:-the server data directory}" >&2
    exit 1
  fi
  timeout 90s "$server" --server-data-dir "$server_data" --install-extension "$ROSLENS_REMOTE_WORKSPACE/roslens.vsix"
'
read_remote 'find "$ROSLENS_SERVER_HOME" -path "*/extensions/roslens-private.roslens-vscode-*/package.json" -print -quit' |
  grep -F 'roslens-private.roslens-vscode-'
timeout --kill-after=5s 45s node "$checkout/fixtures/editor_remote/trust-workspace.cjs" "$debug_port" "$visible_name" reload
deadline=$((SECONDS + 90))
until read_remote 'find "$ROSLENS_SERVER_HOME" -name remoteexthost.log -exec grep -ih "ExtensionService#_doActivateExtension roslens-private.roslens-vscode" {} + 2>/dev/null; true' |
  grep -i 'ExtensionService#_doActivateExtension roslens-private.roslens-vscode'; do
  if ((SECONDS >= deadline)); then
    tail -n 20 "$profile/editor.log" "$profile/trust.log" >&2
    report_window >&2
    echo "The $mode workspace host did not record RosLens activation." >&2
    exit 1
  fi
  sleep 2
done
grep -F "Trusted only the generated folder $visible_name." "$profile/trust.log"
if read_remote 'find "$ROSLENS_SERVER_HOME" -name remoteexthost.log -exec grep -iEh "Activating extension .?roslens-private[.]roslens-vscode.? failed" {} + 2>/dev/null; true' |
  grep -i 'Activating extension'; then
  exit 1
fi
printf 'VS Code %s workspace host recorded RosLens activation.\n' "$mode"
