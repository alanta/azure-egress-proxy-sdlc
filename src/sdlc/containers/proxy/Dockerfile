# The sandbox's forward proxy (design decision 5): tinyproxy with a default-deny allowlist.
# The base is pinned by digest and tinyproxy by its exact Alpine package version. The system
# tags the image with a hash of this directory (src/sdlc/sandbox.py).
FROM docker.io/library/alpine:3.25@sha256:69447917796609cfd4bc55d0e4989e311549510ca3c5ee4eb768e25dce5f78bc
RUN apk add --no-cache tinyproxy=1.11.3-r0
COPY tinyproxy.conf allowlist /etc/tinyproxy/
USER tinyproxy
EXPOSE 8888
ENTRYPOINT ["tinyproxy", "-d", "-c", "/etc/tinyproxy/tinyproxy.conf"]
