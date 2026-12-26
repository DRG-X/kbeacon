FROM ros:jazzy-ros-base@sha256:72ddfbf080e5aa3f12270626523dbfd8f38a2becb494ef19d40850196bf33adb

RUN apt-get -o APT::Update::Error-Mode=any update \
 && apt-get install -y --no-install-recommends \
      ros-jazzy-navigation2 \
      ros-jazzy-nav2-bringup \
      ros-jazzy-nav2-minimal-tb3-sim \
      ros-jazzy-rmw-cyclonedds-cpp \
      ros-jazzy-twist-mux \
 && rm -rf /var/lib/apt/lists/*
