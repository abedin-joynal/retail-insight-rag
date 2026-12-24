import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib.resources import files
from typing import Annotated

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.security import APIKeyHeader
from psycopg_pool import ConnectionPool, PoolTimeout
from pydantic import BaseModel, Field

from insight.config import Settings
from insight.database import tenant_for_key
from insight.documents_index import DocumentIndex, build_embeddings
from insight.llm import ModelError, build_assistant
from insight.service import Answer, InsightService

logging.basicConfig(level=logging.WARNING, format="%(message)s")
logging.getLogger("insight").setLevel(logging.INFO)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = Settings()  # type: ignore[call-arg]
    reader = ConnectionPool(settings.reader_database_url.get_secret_value(), min_size=1, open=True)
    auth = ConnectionPool(settings.auth_database_url.get_secret_value(), min_size=1, open=True)
    index = DocumentIndex(settings.chroma_dir, build_embeddings(settings))
    app.state.auth = auth
    app.state.service = InsightService(settings, reader, index, build_assistant(settings))
    try:
        yield
    finally:
        reader.close()
        auth.close()


app = FastAPI(title="retail-insight-rag", lifespan=lifespan)
api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


class Question(BaseModel):
    question: str = Field(min_length=2, max_length=500)


def current_tenant(
    request: Request, api_key: Annotated[str | None, Depends(api_key_header)]
) -> int:
    tenant_id = tenant_for_key(request.app.state.auth, api_key) if api_key else None
    if tenant_id is None:
        raise HTTPException(401, "Missing or invalid API key.")
    return tenant_id


@app.post("/v1/ask")
def ask(
    body: Question, request: Request, tenant: Annotated[int, Depends(current_tenant)]
) -> Answer:
    service: InsightService = request.app.state.service
    try:
        return service.ask(tenant, body.question)
    except ModelError as e:
        logging.getLogger("insight").error("Model error: %r", e.__cause__ or e)
        raise HTTPException(502, str(e)) from e


@app.get("/health")
def health(request: Request) -> dict[str, str]:
    try:
        with request.app.state.auth.connection(timeout=2) as conn:
            conn.execute("SELECT 1")
    except (psycopg.Error, PoolTimeout) as e:
        raise HTTPException(503, "Database unavailable.") from e
    return {"status": "ok"}


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def home() -> str:
    return files("insight").joinpath("static/index.html").read_text(encoding="utf-8")
