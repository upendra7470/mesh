FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.9 /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY src ./src
RUN uv sync --locked --no-dev --extra server \
    && useradd --system --uid 10001 mesh
USER mesh
ENV MESH_CLOUD_BIND=0.0.0.0
EXPOSE 8765
CMD ["/app/.venv/bin/mesh-cloud"]
