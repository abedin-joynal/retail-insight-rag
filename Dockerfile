FROM python:3.13-slim
WORKDIR /app
RUN useradd --create-home app && mkdir /data && chown app /data
COPY pyproject.toml README.md ./
COPY src ./src
# The OpenAI extra is included so LLM_MODEL can change without a rebuild.
RUN pip install --no-cache-dir ".[openai]"
USER app
ENV CHROMA_DIR=/data/chroma MODEL_CACHE_DIR=/data/models PYTHONUNBUFFERED=1
EXPOSE 8000
CMD ["uvicorn", "insight.api:app", "--host", "0.0.0.0", "--port", "8000"]
