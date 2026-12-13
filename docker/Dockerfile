FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PYTHONUTF8=1 \
    TOKEN_FILE=/run/secrets/discord_token CONFIG_FILE=/config/config.json \
    COMMANDS_FILE=/config/commands.json MODEL_ROOT=/models \
    STATE_DIR=/state
RUN apt-get update && apt-get install -y --no-install-recommends libopus0 libatomic1 ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 voicebot && useradd --uid 10001 --gid 10001 --no-create-home voicebot \
    && mkdir -p /app /state && chown voicebot:voicebot /state
WORKDIR /app
COPY vendor/py_cord-2.8.2.dev168+g673a315f9-py3-none-any.whl /app/vendor/
COPY docker/requirements.docker.txt /app/
RUN pip install --no-cache-dir -r requirements.docker.txt \
    && pip install --no-cache-dir --no-deps vosk==0.3.45 \
    && pip install --no-cache-dir --no-build-isolation --no-deps srt==3.5.3 \
    && pip install --no-cache-dir requests==2.32.5 tqdm==4.67.1
COPY voiceblocks/ /app/voiceblocks/
COPY tests/ /app/tests/
COPY config/commands.json config/matching.json /app/config/
USER voicebot
ENTRYPOINT ["python", "-u", "-m", "voiceblocks.run"]
