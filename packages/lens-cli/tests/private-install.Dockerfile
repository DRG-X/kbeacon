FROM roslens-m0-jazzy:test

RUN apt-get -o APT::Update::Error-Mode=any update \
 && apt-get install -y --no-install-recommends openssh-server pipx python3-pexpect \
 && rm -rf /var/lib/apt/lists/*
