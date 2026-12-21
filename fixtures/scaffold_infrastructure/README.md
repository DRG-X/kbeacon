# ROS workspace infrastructure scaffolds

| Template | Files relative to the selected directory |
| --- | --- |
| `dockerfile` | `Dockerfile` |
| `devcontainer` | `.devcontainer/Dockerfile`, `.devcontainer/devcontainer.json` |
| `github_ci` | `.github/workflows/ros2-build.yml` |

The selected directory defaults to the workspace root. The scaffold name labels the generated project. Choose Humble, Jazzy or Lyrical, with Jazzy as the default. Each template selects the corresponding reviewed Docker Official Image by immutable OCI index digest. The Dockerfile creates a nonroot `ros` user and uses the installed colcon and ROS tools. The Dev Container configuration maps the local workspace to `/workspace` and permits the editor to match the local Linux UID and GID for that bind mount. [ROS base images](https://hub.docker.com/_/ros) · [Pinned Dev Container properties](https://github.com/devcontainers/spec/blob/c95ffeed1d059abfe9ffbe79762dc2fa4e7c2421/docs/specs/devcontainerjson-reference.md)

The workflow draft supports manual dispatch after the included Actions allowance and overage settings are verified and `ROS2_CI_ALLOW_RUN` is set to `yes`. At the repository root it builds and tests the packages under `src/`. Checkout discards its credentials. The build mounts only `src/` read-only and executes the copy in a bounded, network-disabled container. Start with dependencies available in the selected ROS base image. [Pinned checkout](https://github.com/actions/checkout/tree/d23441a48e516b6c34aea4fa41551a30e30af803) · [Actions budget guard](../../docs/CI.md)

```sh
uv run --locked pytest -q packages/lens-workspace/tests/test_infrastructure_scaffold.py
uv run --locked python fixtures/scaffold_infrastructure/verify.py jazzy
uv run --locked python fixtures/scaffold_infrastructure/verify.py jazzy \
  --devcontainer-cli /path/to/devcontainer
```

The local verifier expects the exact pinned image in Docker. It stages generated files in a temporary workspace, builds the Dev Container Dockerfile, checks the resulting image runs as the expected ROS user, then runs the generated workflow's build-and-test shell command locally against the scaffolded `smoke_sensor` package. Run the verifier after selecting the workspace's supported Docker builder.

Sixteen tests check root and explicit directory paths, reviewed output, digest-approved application and undo, distribution selection, and input rejection. The Jazzy workflow passed actionlint 1.7.12. The generated Dockerfile built on every pinned image, and the generated workflow build command ran one package test on each with zero errors, failures or skips. The Dev Container configuration passed the pinned project schema. [Actionlint release](https://github.com/rhysd/actionlint/releases/tag/v1.7.12) · [Dev Container schema](https://github.com/devcontainers/spec/blob/c95ffeed1d059abfe9ffbe79762dc2fa4e7c2421/schemas/devContainer.base.schema.json)

Dev Container CLI 0.91.0 started the generated Humble, Jazzy and Lyrical workspaces. Each container ran as `ros` with UID and GID 1000, read the owner-only package manifest and created and removed a test file on the bind mount. Colcon built `smoke_sensor` and passed one package test on each distro with zero errors, failures or skips. The generated image reuses Ubuntu's existing UID 1000 account where present and clears its supplementary groups. The CLI can remap `ros` on Linux when the host UID differs. At `a8266db`, native VS Code attached to the generated Jazzy Dev Container. The remote user `ros` could write to `/workspace`, and the workspace extension host recorded VSIX activation after folder-level trust. [Generated workspace job](https://github.com/DRG-X/roslens/actions/runs/50369236647/job/155391450547) Hosted dispatch of the generated workflow remains pending. [Dev Container CLI 0.91.0](https://www.npmjs.com/package/@devcontainers/cli/v/0.91.0)

On `main`, `[roslens generated editor]` tests native VS Code attachment to the generated Jazzy Dev Container. The fixture renders the original Dockerfile and configuration, opens the generated `/workspace` mount, checks its nonroot user and write access, and verifies VSIX installation and activation. [Native fixture](../editor_remote/verify.sh)
