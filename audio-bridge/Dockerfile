FROM python:3.12-slim

WORKDIR /app
COPY pyproject.toml ./
COPY teddy_audio_bridge ./teddy_audio_bridge
RUN pip install --no-cache-dir . && useradd --system --uid 1000 bridge

USER bridge
EXPOSE 8800
ENTRYPOINT ["python", "-m", "teddy_audio_bridge"]
CMD ["run", "-c", "/config/config.yaml"]
