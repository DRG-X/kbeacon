ARG BASE
FROM ${BASE} AS pipx
RUN apt-get -o APT::Update::Error-Mode=any update \
    && apt-get install -y --no-install-recommends pipx \
    && . /etc/os-release \
    && if [ "$VERSION_CODENAME" = jammy ]; then \
         apt-get install -y --no-install-recommends python3-wheel-whl; \
       fi \
    && rm -rf /var/lib/apt/lists/*
USER 65532:65532
ENV HOME=/tmp PATH=/tmp/bin:$PATH PIPX_HOME=/tmp/pipx PIPX_BIN_DIR=/tmp/bin PIPX_MAN_DIR=/tmp/man
ENV PIP_NO_INDEX=1 PIP_FIND_LINKS="/wheelhouse /usr/share/python-wheels"
WORKDIR /tmp
CMD ["bash","-ec","pipx install roslens --python /usr/bin/python3 --pip-args='--no-index --find-links=/wheelhouse'; python3 /smoke.py; pipx uninstall roslens; for exe in lens roslens; do test ! -e /tmp/bin/$exe && test ! -L /tmp/bin/$exe; done"]
