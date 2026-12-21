# Saved colcon build diagnostics

ROS 2 workspace analysis reads standard colcon console output and reports package outcomes, summary counts and compiler or CMake messages. The report retains the original log line. It links a source location when its path matches one file in the scanned workspace. Compiler columns come from the transcript, and CMake messages generally supply only a line. An unfinished transcript retains the observed started packages and a missing summary.

```sh
scratch=$(mktemp -d)
bash fixtures/ws_build_log/capture.sh "$scratch"
uv run --locked lens workspace build-log fixtures/ws_build_log --log "$scratch/gcc.console.log"
```

The fixture requires a sourced ROS 2 environment with colcon. A real Jazzy run produced the GCC error at `src/build_probe/src/main.cpp:4:10` with exit 2, the CMake error at `src/build_probe/CMakeLists.txt:5` with exit 1, and one successful package with zero diagnostics in the healthy run. The reader was verified from the saved transcripts under the same source paths.

The parser was checked against the upstream Apache-2.0 colcon console handlers. It uses the documented console output as a reference and reads a bounded text file through the workspace file reader. [Start and end events](https://github.com/colcon/colcon-core/blob/6bfb100bd8a9979e2903210f7a97724d6b8cf2c6/colcon_core/event_handler/console_start_end.py) · [Package stderr groups](https://github.com/colcon/colcon-output/blob/7f44232dc5bc3a116f3347c5e49192a93ad64159/colcon_output/event_handler/console_stderr.py) · [Summary](https://github.com/colcon/colcon-output/blob/7f44232dc5bc3a116f3347c5e49192a93ad64159/colcon_output/event_handler/summary.py)
