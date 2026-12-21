FROM ros:jazzy-ros-base@sha256:5147d3ae250ce754afd399f6bfec15b33dd4e473ca357e30432a3182031bfad6

RUN apt-get -o APT::Update::Error-Mode=any update \
 && apt-get install -y --no-install-recommends \
      lttng-tools python3-bt2 ros-jazzy-demo-nodes-cpp \
 && rm -rf /var/lib/apt/lists/*
