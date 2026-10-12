FROM kalilinux/kali-last-release:latest

ENV DEBIAN_FRONTEND=noninteractive

# Pre-install the recon/HTTP tooling at build time. At runtime the container is
# attached only to an internal Podman network, so it has no internet and cannot
# apt/pip install anything new. This bounds what the LLM can do to the target.
RUN apt-get update && apt-get install -y --no-install-recommends \
      curl \
      wget \
      jq \
      iproute2 \
      iputils-ping \
      dnsutils \
      netcat-traditional \
      python3 \
      python3-pip \
      python3-requests \
      ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

ENTRYPOINT ["sleep", "infinity"]
