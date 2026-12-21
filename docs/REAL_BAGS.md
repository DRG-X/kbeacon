# Verification on recorded robot runs

The fixture uses two recorded drives from the upstream Racecar ROS 2 repository. Its README identifies the runs as vehicle data. They include odometry, PWM commands, LaserScan and TF. The recordings were read in an isolated network namespace. The recording files remain at their source. [Run provenance and source revision](https://github.com/qiaodingbo/racecar-ros2/tree/eacc4f399112eb1bef0966390d5701b40860cad3)

| Recording | Format | Messages | Topics |
| --- | --- | ---: | ---: |
| `20261111_224849_drive_z9xw43ms` | Original rosbag2 SQLite | 319 | 7 |
| `20261111_221504_drive_v0hbmi84` | Original rosbag2 SQLite | 265 | 7 |
| First drive, converted locally | MCAP | 319 | 7 |

The first drive passed summary, 20-bin scan timeline, decimated odometry series, a two-run comparison, Doctor replay, Parquet slice and offline HTML report generation. Both representations returned BAG-009 and BAG-004. The odometry count question returned 23 messages with exact evidence from `1794408532272876200` to `1794408534474014340` ns. An independent read-only SQLite query and DuckDB read of the Parquet export confirmed both bounds and count. Rosbags read all 319 messages from each representation with identical topic names, nanosecond timestamps and byte-level CDR hashes.

## Reproduce

Use a disposable output directory. Keep the two upstream SQLite recordings in that directory. The conversion needs the first recording's original directory name, file name and metadata.

```sh
stage=$(mktemp -d)
revision=eacc4f399112eb1bef0966390d5701b40860cad3
first=20261111_224849_drive_z9xw43ms
mkdir "$stage/$first"
gh api repos/qiaodingbo/racecar-ros2/git/blobs/1c7af1a3246155aa9cc5e63518cccc0f608c3a12 \
  --jq .content | base64 -d > "$stage/$first/${first}_0.db3"
gh api repos/qiaodingbo/racecar-ros2/git/blobs/288aac4c3f638fb8949c170df21de3ed68705d09 \
  --jq .content | base64 -d > "$stage/second-drive.db3"
gh api "repos/qiaodingbo/racecar-ros2/contents/rosbags/$first/metadata.yaml?ref=$revision" \
  --jq .content | base64 -d > "$stage/$first/metadata.yaml"
sha256sum "$stage/$first/${first}_0.db3" "$stage/second-drive.db3"
```

The expected SHA-256 values in order are `f75126076ecff4cc8daf8abdafe0aee9fe991dd6692aff786326f2943631e652` and `daf95988ddd19f14c4f2c707593edeb1f1b024665fe4f6021e2da1ec103a85f6`.

After downloading, use an isolated network namespace with the dependencies already installed.

```sh
unshare --user --map-current-user --net -- bash -s -- "$stage" "$first" <<'SH'
set -euo pipefail
stage=$1
first=$2
drive=$stage/$first/${first}_0.db3
cache=$stage/cache
lens=.venv/bin/lens
.venv/bin/rosbags-convert --src "$stage/$first" --dst "$stage/converted" \
  --dst-storage mcap --src-typestore ros2_jazzy
"$lens" bag summary "$drive" --cache "$cache"
"$lens" bag analyze "$stage/converted/converted.mcap" --cache "$cache"
"$lens" bag timeline "$drive" /scan --bins 20 --cache "$cache"
"$lens" bag series "$drive" /replay/odom:pose.pose.position.x --points 32 --cache "$cache"
"$lens" bag ask "$drive" 'How many messages were recorded on /replay/odom?' --cache "$cache"
"$lens" bag replay "$drive" --use-log-time-as-clock --cache "$cache"
"$lens" bag diff "$drive" "$stage/second-drive.db3" \
  --fields /replay/odom:pose.pose.position.x --cache "$cache"
"$lens" bag slice "$drive" "$stage/odometry.parquet" \
  --fields /replay/odom:pose.pose.position.x --format parquet --cache "$cache"
"$lens" bag report "$drive" --format html --cache "$cache" > "$stage/report.html"
SH
```
