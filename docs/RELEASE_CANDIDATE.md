# Release candidate

[candidate `f0144d7`](https://github.com/DRG-X/roslens/actions/runs/50504766342/job/155835741242) verified the ZIP for 599 packages, 574 installed notices and 25 supplements. Doctor scored 100 and offline Cosign verification passed. Upload was skipped. [Notice archive](IMAGE_NOTICES.md#candidate-notice-archive)

The release workflow assembles artifacts on `main` using standard Linux compute. Use `[roslens candidate]` for a rehearsal that assembles, exercises and signs the candidate within the runner. Review source delivery and attribution before any distribution. [Workflow](../.github/workflows/release-candidate.yml)

| Channel | Artifact and check |
| --- | --- |
| Python package index | Seven first-party wheels with the dashboard in the CLI wheel, plus the locked runtime requirements. Use the fresh pipx fixture to verify installation and uninstall on Jazzy. [install](QUICKSTART.md#wheels-and-live-ros) |
| ROS package | A revision-pinned `lens_agent` ament source archive. Use `colcon build --packages-select lens_agent` in a compatible sourced overlay with the matching `lens-core` wheel. ROS build-farm registration and release metadata require separate release authorization. [Observer](../packages/lens-agent/) |
| Docker | A local Jazzy image with locked offline wheels. The pipeline runs the packaged Doctor against a known snapshot with no network and saves an image archive. [Dockerfile](../docker/release.Dockerfile) |
| SBOM | CycloneDX records for the resolved Python environment, dashboard dependency graph and installed Ubuntu/ROS packages. The Docker job queries the built image's package database with no network and includes the OS record in the signed artifacts. [Dependency inventory](THIRD_PARTY.md) |
| OS notices | [ZIP](IMAGE_NOTICES.md#candidate-notice-archive) with installed documents, versioned source identities, shared licenses and hash-verified supplements. Attribution and source obligations require final review. |
| Signatures | A SHA-256 manifest signed and verified with the checksum-pinned Cosign binary in a network-isolated process. The temporary candidate key demonstrates integrity. Production trust keys and release statements require separate release authorization. [Offline signing script](../tools/release/sign.sh) |
| VS Code | A VSIX with bundled webview and notices. The candidate installed and activated in native VS Code and on actual Remote-SSH and Dev Container workspace hosts. [Hosted native remotes](https://github.com/DRG-X/roslens/actions/runs/49238223805/job/151478146741) [Editor acceptance](../packages/lens-vscode/README.md#editor-host-verification) |
| GitHub Action listing | A candidate archive with the action descriptor and consumer guidance. The sample PR demonstrated report creation, exact comment content and failure propagation. Listing metadata and public visibility require separate release authorization. [Action](../packages/lens-ci/action.yml) · [Sample run](https://github.com/DRG-X/roslens/actions/runs/48776816825) |

Build the local artifacts from a clean committed checkout with Node dependencies and uv installed. The Jazzy staging step verifies the pip bootstrap against its pinned SHA-256 and downloads dependencies against the lock hashes before the network-isolated image build.

```sh
uv sync --locked --no-dev --python 3.12
artifacts=$(mktemp -d)
tools/release/prepare.sh "$artifacts/candidate"
tools/release/wheelhouse.sh "$artifacts/candidate" "$artifacts/wheelhouse"
```

At `ced88fd`, seven first-party wheels and 58 locked runtime wheels installed from the staged wheelhouse into the Ubuntu 24.04 Jazzy filesystem in a loopback-only Linux namespace. The dependency check found no broken requirements. The ROS entrypoint ran the installed Doctor as UID 65532 on the healthy capture and returned score 100 with zero findings. The hosted rehearsal at `57e3538` also built and exported the Docker image, returned Doctor score 100, assembled the VSIX and all three CycloneDX inventories, and verified the offline Cosign manifest. The workflow skipped artifact upload. [Hosted rehearsal](https://github.com/DRG-X/roslens/actions/runs/49146509976/job/151183333104)

The `ci/editor-remote` job builds the VSIX, installs the official remotes, scopes Workspace Trust to each disposable folder and verifies activation from the workspace host's extension directory. The hosted check passed both modes on native VS Code 1.149.0. The separate product evidence covers live CodeLens, source navigation and Copilot behavior. To qualify a specific deployment host, run these flows against its scoped Lens server and record the editor and server versions. [Hosted native remotes](https://github.com/DRG-X/roslens/actions/runs/49238223805/job/151478146741)

Package promotion, a public source repository, registry uploads, package listings and stable signing identity are separate release operations.

The hosted rehearsal at `1125316` verified the current asset manifest offline. The Docker image returned Doctor score 100 under the network-isolated smoke. [Hosted rehearsal](https://github.com/DRG-X/roslens/actions/runs/49239750845/job/151483137349)

## Beta rehearsal and release controls

Use the [candidate workflow](../.github/workflows/release-candidate.yml) on main. Manual dispatch always rehearses without artifact upload or publication. The v* tag trigger also defaults to rehearsal. The install matrix builds the pinned Humble (Ubuntu 22.04), Jazzy (24.04) and Lyrical images, plus native Jazzy ARM64. Each lane exercises an isolated pipx install and a Docker build against its distro, checks the packaged dashboard with the two recorded QoS endpoints within 120 seconds and live talker/listener nodes within 60 seconds, then verifies pipx removal. These timers measure command startup only. Human onboarding remains a separate trial.

The two native candidate jobs run the test suite and build independently. Each exports seven wheels, an installer, beta notes extracted from CHANGELOG.md, an extension, ROS and Action archives, a Jazzy image, three inventories and notices. The jobs sign the checksum manifest with an ephemeral key and verify offline. ARM64 must independently satisfy the image notices check. Any difference from the existing amd64 evidence blocks progress and needs a reviewed inventory.

Leave RELEASE_SHA and IMAGE_SOURCE_REVIEW_SHA unset during development. Keep tag creation restricted. Before setting either repository variable, verify the exact revision, reserve every Python name, confirm the extension publisher and namespace, review the [source mirror](IMAGE_NOTICES.md) for both architectures and confirm recipients can retrieve it. Both values must match the full approved commit. Only a push of v0.1.0 can then stage artifacts for one day. Remove both values after release or cancellation. Configure mandatory reviewers, no self-approval and tag-only deployment rules on both environments before authorizing a tag.

The testpypi environment uses Trusted Publishing for the seven wheels. Confirm TestPyPI installation in isolation before approving production. Production needs distinct Trusted Publishing registrations, VSCE_PAT and OVSX_PAT scoped to the approved extension, GHCR write permission, and GitHub release permission. The production job checks the offline signatures and revisions, signs each manifest with keyless Cosign, publishes the Python wheels, signs image digests and attaches CycloneDX and build records, then submits the VSIX and creates the prerelease. The GitHub bundles omit the Docker archive served via GHCR. Rehearsal signatures alone do not establish production identity. Stop on a partial release and reconcile registry versions and digests before retrying. ROS buildfarm and apt distribution remain separate follow-up work.
