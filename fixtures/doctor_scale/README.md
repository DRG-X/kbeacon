# One-shot Doctor timing

The Jazzy fixture advertises 100 synthetic ROS topics and publishes each at 2 Hz. Doctor samples the graph for ten seconds and independently measures the first and last fixture topics. The expected return code is 1 for the configured 5 Hz floor on `/scale/fixture_099`. An informational control confirms `/scale/fixture_000` was measured above 1 Hz. The complete CLI invocation must finish within 15 seconds.

After `make setup`, run with the pinned Jazzy ROS base image available locally.

```sh
bash fixtures/doctor_scale/run.sh
```

The runner builds wheels, stages hash-verified dependencies and executes in Docker with networking disabled. It prints the observed rate and total elapsed time. The verified Linux x86-64 Jazzy runs both measured 2.0 Hz and completed in 13.030 seconds on Fast DDS and 12.309 seconds on Cyclone DDS. To reproduce the second run, use an existing Jazzy fixture image with Cyclone DDS installed.

```sh
ROSLENS_DOCTOR_SCALE_IMAGE=roslens-m0-jazzy:test \
  bash fixtures/doctor_scale/run.sh rmw_cyclonedds_cpp
```
