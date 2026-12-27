# Jazzy image notice and corresponding-source review

The pinned amd64 Ubuntu 24.04 Jazzy base has 599 installed packages. It carries 574 files at the conventional `/usr/share/doc/<package>/copyright` locations. The 25 absent paths belong to 23 colcon packages, `python3-rospkg-modules` and `python3-vcstool`. None of those 25 paths resolve through a shared-document symlink. This check covers the Ubuntu and ROS package layer. [Pinned image](../docker/release.Dockerfile) · [Python and dashboard dependency inventory](THIRD_PARTY.md)

## Notice evidence for the 25 packages

The [review manifest](image-notice-evidence.json) identifies each binary version, SHA-256 and source archive. The 30 November 2026 ROS Noble `InRelease` signature verified with the ROS keyring carried in the pinned image. Both the amd64 Packages index and the Sources index matched the signed SHA-256 entries. All 25 exact-version binary archives and 75 source files matched the corresponding index digests. Each binary contains its Debian changelog at the conventional documentation path and lacks the corresponding copyright file.

| Evidence in the exact source or upstream release | Packages | Review material |
| --- | ---: | --- |
| A `LICENSE` file in the original source tar | 17 | Preserve the named member and inspect project files and headers for attribution. |
| A `LICENSE` file at the matching upstream tag | 7 | Retrieve the manifest's immutable commit. Across these seven projects, 83 Python and shell files common to the original tar and tagged commit matched byte for byte. |
| License and copyright terms in source headers | 1 | The signed `rospkg` source includes the three-clause BSD terms and Willow Garage copyright years in nine module headers. Preserve each distinct copyright statement and notice text. |

## Ubuntu corresponding-source sample

The official Noble, Noble Updates and Noble Security **main** source indexes verified against the Ubuntu archive key in the pinned image. The manifest finds these exact versions and records the archive paths, sizes and hashes. The five downloaded source control files matched their signed-index hashes. The full image requires a separate source-coverage check.

| Installed package | Source package | Exact version |
| --- | --- | --- |
| Bash | `bash` | `5.2.21-2ubuntu4` |
| Coreutils | `coreutils` | `9.4-3ubuntu6.3` |
| GNU grep | `grep` | `3.11-4build1` |
| GNU Readline | `readline` | `8.2-4build1` |
| `libgcc-s1` and `libstdc++6` | `gcc-14` | `14.2.0-4ubuntu2~24.04.1` |

## Reproduce and review

Run the audit against the pinned amd64 base. Before distribution, rerun it against the exact candidate image to capture any changes in OS packages and their docs. The release pipeline records a separate CycloneDX inventory of the built candidate. [Release candidate](RELEASE_CANDIDATE.md)

```sh
image=ros:jazzy-ros-base@sha256:5147d3ae250ce754afd399f6bfec15b33dd4e473ca357e30432a3182031bfad6
docker run --rm --pull never --network none --platform linux/amd64 \
  --entrypoint /bin/sh "$image" -ec '
    tab=$(printf "\t")
    dpkg-query -W -f='"'"'${Package}\t${Version}\t${Architecture}\t${db:Status-Status}\t${source:Package}\t${source:Version}\n'"'"' |
    while IFS="$tab" read -r package version arch status source source_version; do
      [ "$status" = installed ] || continue
      area="/usr/share/doc/$package/copyright"
      digest=missing
      if [ -f "$area" ]; then
        digest=$(sha256sum "$area")
        digest=${digest%% *}
      fi
      printf "%s\t%s\t%s\t%s\t%s\t%s\n" \
        "$package" "$version" "$arch" "$source" "$source_version" "$digest"
    done
  ' > jazzy-image-notices.tsv
awk -F '\t' '{ count[$6 == "missing" ? "missing" : "present"]++ }
             END { print "present", count["present"]; print "missing", count["missing"] }' \
  jazzy-image-notices.tsv
```

Use the manifest's published HTTPS addresses and SHA-256 values to verify archive bytes before inspecting their contents. Keep the signed package indexes alongside any corresponding-source archive prepared for review. Copy notice text from the applicable member or immutable upstream commit with its attribution, including any package-specific headers. Preserve the existing installed notices and evidence of their package associations.

The distribution decision remains open. Review the assembled notices and licenses across all layers. Match all components with reciprocal source obligations, including package patches and build inputs where applicable, to complete exact-version source material. Confirm how recipients will obtain it for the intended release channel before authorizing distribution. Distribution stays blocked until this review passes.

## Candidate notice archive

The earlier candidate `f0144d7` verified the ZIP for 599 packages, 574 installed notices and 25 supplements. Doctor scored 100 and offline Cosign verification passed. Upload was skipped. The archive SHA-256 was `86465ac2e9c9ac67b2167e4da80f0c7069b69a7e8d3e48336b57f6110989c7bd`. That notice archive alone does not supply corresponding source.

The [candidate workflow](../.github/workflows/release-candidate.yml) runs this step after generating the dpkg CycloneDX file. Set `output` to the freshly assembled candidate directory. Capture runs in the read-only image without networking. The host fetches two license texts and nine modules from immutable upstream commits. All eleven files must match the reviewed SHA-256 values. The 17 original archive license members have exactly the same digest as the shared upstream Apache text. No unpacking or execution of upstream code is needed.

```bash
set -o pipefail
docker run --rm --read-only --network none --entrypoint /usr/bin/python3 \
  --mount "type=bind,src=$PWD/tools/release/image_notices.py,dst=/capture.py,readonly" \
  roslens-candidate:jazzy -IB /capture.py capture \
  | python3 tools/release/image_notices.py assemble --fetch \
      --sbom "$output/ubuntu.cdx.json" --out "$output/image-notices.zip"
python3 -m zipfile -t "$output/image-notices.zip"
```

The [assembler](../tools/release/image_notices.py) compares every installed identity with the separate image SBOM and rejects changes in the reviewed exceptions. The archive records notice totals from the candidate architecture. The 599-package amd64 reference does not define the ARM64 package count. Inside the ZIP, `index.json` links each binary to its source package and version and to content-addressed notice files. Installed documents retain their original bytes. The archive includes common license files and `evidence.json`. Only the initial comment through the liability disclaimer is collected from each verified rospkg module. The nine headers yield six distinct byte sequences including all five copyright years. Check the result against package-specific attribution and source obligations before distribution. The release rehearsal includes this ZIP in the offline signed checksums.

## Corresponding source mirror

**Distribution hold.** The delivery method is a source mirror adjacent to each image release. The release owner must offer access at no additional charge to everyone who can obtain the binary, with the location linked from its registry description and release notes. Use a separate immutable directory per image digest and architecture, retain it while the image is offered and for any additional period required by the applicable licenses, and test retrieval before allowing distribution. No mirror has been published.

The [mirror tool](../tools/release/image_sources.py) follows every installed dpkg source identity, including version epochs, to all files in its signed Sources entry. This includes the source control file, upstream archives and distribution patches. It keeps each original filename for offline reconstruction. GnuPG checks the InRelease signatures with the archive fingerprints in the [review manifest](image-notice-evidence.json). The mirror verifies each compressed index against its signed size and SHA-256 before using it. Downloads use the official Ubuntu and ROS HTTPS archives, reject redirects and never unpack or run source code.

### Rehearsal on 21 December 2026

The signed Noble, Noble Updates, Noble Security, 20 November Noble Updates snapshot and ROS Noble metadata verified against the pinned archive fingerprints. Their eight source indexes passed size and SHA-256 verification. All 91 files from the existing review sample matched their exact versions, sizes and SHA-256 digests in a second offline pass. That sample contains 75 files from the 25 ROS packages and 16 files from the five Ubuntu sources, totaling 116,271,227 bytes. The live Ubuntu archive returned HTTP 404 for the GCC 14 control file and Debian patches. The 14 December 2026 03:00 UTC snapshot supplied both. This rehearsal checks only the listed sample.

### Assemble and check locally

Start with the candidate notice ZIP and matching SBOM above. Use GnuPG and Python 3.10 or later on the host. Set `output` to the candidate directory and `image` to the exact local candidate image. Run from the repository root with a fresh destination.

```bash
set -euo pipefail
mirror="$output/corresponding-source"
keys="$output/archive-keys"
mkdir -p "$mirror/indexes" "$keys"
for repo in ubuntu ros; do
  name="$repo"
  if [ "$repo" = ros ]; then name=ros2; fi
  docker run --rm --pull never --read-only --network none \
    --entrypoint /bin/cat "$image" "/usr/share/keyrings/$name-archive-keyring.gpg" > "$keys/$repo.gpg"
done
for suite in noble noble-updates noble-security ros; do
  base="https://archive.ubuntu.com/ubuntu/dists/$suite"
  areas=(main universe)
  ext=xz
  if [ "$suite" = ros ]; then
    base=https://packages.ros.org/ros2/ubuntu/dists/noble
    areas=(main)
    ext=gz
  fi
  dest="$mirror/indexes/$suite"
  mkdir -p "$dest"
  curl --fail --silent --show-error "$base/InRelease" -o "$dest/InRelease"
  for area in "${areas[@]}"; do
    mkdir -p "$dest/$area/source"
    index="$area/source/Sources.$ext"
    curl --fail --silent --show-error "$base/$index" -o "$dest/$index"
  done
done
args=(--notices "$output/image-notices.zip" --keyrings "$keys" --mirror "$mirror")
python3 tools/release/image_sources.py plan "${args[@]}"
python3 tools/release/image_sources.py fetch "${args[@]}" --snapshot 20261120T000000Z
python3 tools/release/image_sources.py verify "${args[@]}"
```

`plan` writes a new `sources.json` linking the notice ZIP hash and each binary to its exact archives and SHA-256 digests. It exits unsuccessfully if any source version is missing. For superseded Ubuntu packages, add the relevant signed [Ubuntu snapshot](https://snapshot.ubuntu.com/) InRelease and corresponding indexes in another directory such as `indexes/noble-updates-20261120T000000Z/`. Create a fresh plan. For a missing Ubuntu file (HTTP 404), `--snapshot` retries the same path on the specified Ubuntu snapshot. If that archive also lacks the file, place the exact historical bytes at the relative path listed in the plan. Never substitute a newer version. `fetch` resumes from verified files. `verify` runs offline, reconstructs the plan from signed indexes and checks every listed file.

This gate covers dpkg only. Review the candidate's Python and JavaScript inventories, license texts, package-specific attribution, other embedded code, patches and scripts needed to build and install each covered work. Include the corresponding inputs for those layers and the exact Dockerfile with the mirror. Sign the notice ZIP, image, SBOMs and mirror inventory together. Require a distribution review for each architecture and a recipient-side download and rebuild check before publishing. The GitHub release asset index authenticates both `image-notices-linux-amd64.zip` and `image-notices-linux-arm64.zip`, with architecture-specific CycloneDX inventories.
