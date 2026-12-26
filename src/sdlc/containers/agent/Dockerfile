# The agent's sandbox image (design decision 5): Claude Code, with the .NET SDK, the Go
# toolchain the subject builds with, and python3; verification runs in it too. Every base is
# pinned by digest, Claude Code by version and the SHA-512 of its npm package, and every
# package the apt layer adds by exact version from a snapshot, so this file names everything
# the image adds.
# The system tags the image with a hash of this directory (src/sdlc/sandbox.py).

# The Go toolchain: the release of native.py's golang:1.27-alpine, built for glibc.
FROM docker.io/library/golang:1.27.4-trixie@sha256:0265811751813d84b20ece57dc7af6c2f9832595c5e8dc3d138f05aca9f9bf28 AS go

# Claude Code's native binary for linux-x64, from its npm package. The hash is the package's
# npm integrity value (sha512-FRGBI9JU...), written as hex.
FROM mcr.microsoft.com/dotnet/sdk:10.0@sha256:8c6edfb26c85153f236d26efebd9ad349aec403583f343f201ee67838b23658d AS claude
RUN curl -fsSL -o /tmp/claude-code.tgz \
        https://registry.npmjs.org/@anthropic-ai/claude-code-linux-x64/-/claude-code-linux-x64-2.1.336.tgz \
    && echo "15118123d2547d7468120039105928fce902fe5df30d1c04411d37dafd136527b52aef9eb2d59734175b6cefefeee6602daf30fe348b422c49e781f061d9358b  /tmp/claude-code.tgz" \
        | sha512sum -c - \
    && tar -xzf /tmp/claude-code.tgz -C /tmp package/claude \
    && install -m 0755 /tmp/package/claude /usr/local/bin/claude

# The .NET SDK image of native.py, which also brings git and curl. Its base is Ubuntu 24.04.
FROM mcr.microsoft.com/dotnet/sdk:10.0@sha256:8c6edfb26c85153f236d26efebd9ad349aec403583f343f201ee67838b23658d

# python3 for the subject's declared checks, such as scripts/ci/check-go-toolchain.py: the
# distribution's packages, from a fixed snapshot of Ubuntu's archive (snapshot.ubuntu.com,
# signed by the same keys), so the versions stay installable and nothing else moves. Every
# package the layer adds or upgrades is named at its exact version; sandbox.PYTHON3_PACKAGES
# and a container test hold the same list.
ARG UBUNTU_SNAPSHOT=20261214T000000Z
RUN apt-get update --snapshot "$UBUNTU_SNAPSHOT" \
    && apt-get install --snapshot "$UBUNTU_SNAPSHOT" --yes --no-install-recommends \
        python3=3.12.3-0ubuntu2.1 \
        python3-minimal=3.12.3-0ubuntu2.1 \
        libpython3-stdlib=3.12.3-0ubuntu2.1 \
        python3.12=3.12.3-1ubuntu0.18 \
        python3.12-minimal=3.12.3-1ubuntu0.18 \
        libpython3.12-minimal=3.12.3-1ubuntu0.18 \
        libpython3.12-stdlib=3.12.3-1ubuntu0.18 \
        libexpat1=2.6.1-2ubuntu0.9 \
        libreadline8t64=8.2-4build1 \
        libsqlite3-0=3.45.1-1ubuntu2.12 \
        media-types=10.1.0 \
        netbase=6.4 \
        readline-common=8.2-4build1 \
    && rm -rf /var/lib/apt/lists/*

COPY --from=go /usr/local/go /usr/local/go
COPY --from=claude /usr/local/bin/claude /usr/local/bin/claude

# The home directory takes every cache and Claude Code's own state. The sandbox runs the image
# as the calling user, with a read-only root and a volume here, so anyone may write to it. Its
# go/bin comes last on PATH, so nothing a build writes there stands in for a tool of the
# image, such as python3.
RUN mkdir -m 1777 /home/agent /work

# The two Aspire settings: building an AppHost on Aspire 17 runs the Aspire CLI, which would send
# usage data and look for a newer version of itself. The proxy refuses both, which holds the unit.
ENV HOME=/home/agent \
    PATH=/usr/local/go/bin:$PATH:/home/agent/go/bin \
    GOPATH=/home/agent/go \
    GOTOOLCHAIN=local \
    DOTNET_CLI_TELEMETRY_OPTOUT=1 \
    ASPIRE_CLI_TELEMETRY_OPTOUT=true \
    features__updateNotificationsEnabled=false \
    DOTNET_NOLOGO=1 \
    DOTNET_SKIP_FIRST_TIME_EXPERIENCE=1 \
    DOTNET_GENERATE_ASPNET_CERTIFICATE=false \
    NUGET_CERT_REVOCATION_MODE=offline \
    DISABLE_AUTOUPDATER=1 \
    DISABLE_TELEMETRY=1 \
    DISABLE_ERROR_REPORTING=1 \
    CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1

# The SDK image's non-root user; the sandbox overrides it with the calling user's id.
USER app
WORKDIR /work
