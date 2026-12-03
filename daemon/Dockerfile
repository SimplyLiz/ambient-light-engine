FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY ambientlightengine ./ambientlightengine
RUN pip install --no-cache-dir . && useradd -r -u 1000 ambientlightengine && mkdir -p /config/state && chown -R ambientlightengine /config
USER ambientlightengine
WORKDIR /config
# control 8130/tcp, ALP 8131/udp, Govee status replies 4002/udp; use --network host for UDP to the lamps
EXPOSE 8130/tcp 8131/udp 4002/udp
ENTRYPOINT ["python", "-m", "ambientlightengine", "--config", "/config/config.yaml"]
