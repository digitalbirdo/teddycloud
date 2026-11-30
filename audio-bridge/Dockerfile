# bookworm: its shairport-sync (3.3.8) is the version the Avahi stub and the mDNS record are written for
FROM python:3.12-slim-bookworm AS shim
RUN apt-get update && apt-get install -y --no-install-recommends gcc libc6-dev && rm -rf /var/lib/apt/lists/*
COPY shim/avahi_stub.c /src/
RUN gcc -shared -fPIC -O2 -o /src/libavahi_stub.so /src/avahi_stub.c

FROM python:3.12-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends shairport-sync && rm -rf /var/lib/apt/lists/*
COPY --from=shim /src/libavahi_stub.so /usr/local/lib/libavahi_stub.so

WORKDIR /app
COPY pyproject.toml ./
COPY teddy_audio_bridge ./teddy_audio_bridge
RUN pip install --no-cache-dir . && useradd --system --uid 1000 bridge

USER bridge
EXPOSE 8800
ENTRYPOINT ["python", "-m", "teddy_audio_bridge"]
CMD ["run", "-c", "/config/config.yaml"]
