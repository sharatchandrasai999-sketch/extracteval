# ExtractEval — production image (Phase 1).
# The API is the runtime here; the CLI works the same inside the image.
FROM python:3.12-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

COPY pyproject.toml README.md ./
COPY src/ ./src/
RUN pip install --no-cache-dir -e ".[llm]" \
    && pip install --no-cache-dir fastapi pydantic pydantic-settings structlog uvicorn

EXPOSE 8000
CMD ["uvicorn", "extracteval.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
