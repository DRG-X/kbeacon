ARG BASE=ros:jazzy-ros-base@sha256:5147d3ae250ce754afd399f6bfec15b33dd4e473ca357e30432a3182031bfad6
FROM ${BASE}
ARG ROSLENS_REVISION
LABEL org.opencontainers.image.revision="$ROSLENS_REVISION"

RUN --mount=type=bind,source=wheelhouse,target=/wheelhouse,readonly \
    python3 -m venv --without-pip --system-site-packages /opt/roslens/venv \
    && export PYTHONPATH="$(echo /wheelhouse/pip-*.whl)" \
    && /opt/roslens/venv/bin/python -m pip install --no-index \
       --find-links /wheelhouse 'roslens[bag,workspace,ci,migrate,tui]' \
    && /opt/roslens/venv/bin/python -m pip check

USER 65532:65532
ENV HOME=/tmp
ENV PATH=/opt/roslens/venv/bin:$PATH
ENTRYPOINT ["/ros_entrypoint.sh", "/opt/roslens/venv/bin/roslens"]
CMD ["--help"]
