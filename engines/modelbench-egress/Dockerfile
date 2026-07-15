FROM python:3.12.13-slim-trixie@sha256:c3d81d25b3154142b0b42eb1e61300024426268edeb5b5a26dd7ddf64d9daf28

RUN useradd --create-home --uid 65532 --shell /usr/sbin/nologin modelbench
COPY --chown=root:root src/simreplay/modelbench_egress_proxy.py /opt/modelbench/egress_proxy.py
RUN chmod 0555 /opt/modelbench/egress_proxy.py

USER 65532:65532
EXPOSE 8080
ENTRYPOINT ["python", "/opt/modelbench/egress_proxy.py"]
