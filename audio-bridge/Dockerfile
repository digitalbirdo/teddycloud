# bookworm: its shairport-sync (3.3.8) is the version the Avahi stub and the mDNS record are written for
FROM python:3.12-slim-bookworm AS shim
RUN apt-get update && apt-get install -y --no-install-recommends gcc libc6-dev && rm -rf /var/lib/apt/lists/*
COPY shim/avahi_stub.c /src/
RUN gcc -shared -fPIC -O2 -o /src/libavahi_stub.so /src/avahi_stub.c

# go-librespot (Spotify Connect), pinned by checksum
FROM python:3.12-slim-bookworm AS librespot
ARG LIBRESPOT_VERSION=v0.10.7
ARG LIBRESPOT_SHA256=0712061edc269e935492c109c215c83d2998a240775789cb77d2a803f05fd816
ADD https://github.com/devgianlu/go-librespot/releases/download/${LIBRESPOT_VERSION}/go-librespot_linux_x86_64.tar.gz /tmp/librespot.tar.gz
RUN echo "${LIBRESPOT_SHA256}  /tmp/librespot.tar.gz" | sha256sum -c - && tar xzf /tmp/librespot.tar.gz -C /tmp go-librespot

FROM python:3.12-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends shairport-sync && rm -rf /var/lib/apt/lists/*
COPY --from=shim /src/libavahi_stub.so /usr/local/lib/libavahi_stub.so
COPY --from=librespot /tmp/go-librespot /usr/local/bin/go-librespot

WORKDIR /app
COPY pyproject.toml ./
COPY teddy_audio_bridge ./teddy_audio_bridge
RUN pip install --no-cache-dir '.[sendspin]' && useradd --system --uid 1000 bridge

USER bridge
EXPOSE 8800
ENTRYPOINT ["python", "-m", "teddy_audio_bridge"]
# config: TAB_* variables, optionally /config/config.yaml (see DOCKER.md)
CMD ["run"]
