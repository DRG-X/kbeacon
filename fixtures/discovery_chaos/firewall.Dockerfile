FROM roslens-m0-jazzy:test

RUN apt-get -o APT::Update::Error-Mode=any update \
 && apt-get install -y --no-install-recommends iptables=1.8.10-3ubuntu2 \
 && rm -rf /var/lib/apt/lists/*
