# One image for both services: the platform (default command) and the civilization.
FROM ghcr.io/prefix-dev/pixi:0.87.0 AS build
WORKDIR /app
COPY pixi.toml pixi.lock ./
RUN pixi install --locked

FROM debian:bookworm-slim
RUN useradd --system --uid 10001 --no-create-home rciv
WORKDIR /app
# The environment contains absolute paths, so it must stay in /app.
COPY --from=build /app/.pixi/envs/default /app/.pixi/envs/default
COPY backend ./backend
COPY civilization ./civilization
COPY ingest ./ingest
COPY scripts ./scripts
ENV PATH=/app/.pixi/envs/default/bin:$PATH \
    PYTHONPATH=/app \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HOME=/tmp
USER rciv
EXPOSE 8000
CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000", "--timeout-graceful-shutdown", "20"]
