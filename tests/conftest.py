import hashlib
import os
from datetime import datetime
from zoneinfo import ZoneInfo

import psycopg
import pytest
from fastapi.testclient import TestClient
from langchain_core.embeddings import Embeddings
from psycopg.conninfo import make_conninfo
from psycopg_pool import ConnectionPool

from insight.api import app
from insight.config import Settings
from insight.documents_index import DocumentIndex
from insight.llm import DocumentAnswer, Plan
from insight.seed import create_schema, seed_data
from insight.service import InsightService

OWNER_URL = os.environ.get("TEST_DATABASE_URL")


class WordEmbeddings(Embeddings):
    """Bag-of-words hashing: deterministic and needs no model download."""

    def embed_query(self, text):
        vector = [0.0] * 512
        for word in text.lower().split():
            digest = hashlib.sha256(word.strip(".,?").encode()).digest()
            vector[int.from_bytes(digest[:4], "big") % 512] += 1
        return vector

    def embed_documents(self, texts):
        return [self.embed_query(t) for t in texts]


class ScriptedAssistant:
    """Returns prepared model replies and records what the service sent."""

    def __init__(self, plans=(), reply=None):
        self.plans, self.reply = list(plans), reply
        self.failures, self.sections = [], []

    def plan(self, question, products, usage, *, today, dates, failure=None):
        self.products, self.dates, self.today = products, dates, today
        usage.input_tokens += 100
        usage.output_tokens += 10
        self.failures.append(failure)
        return self.plans.pop(0)

    def answer(self, question, sections, usage):
        self.sections = sections
        return self.reply


@pytest.fixture(scope="session")
def database():
    if not OWNER_URL:
        pytest.fail("Set TEST_DATABASE_URL to an empty PostgreSQL database owned by a superuser.")
    with psycopg.connect(OWNER_URL) as conn:
        create_schema(conn, "test", "test")
        seed_data(conn, datetime.now(ZoneInfo("Asia/Dhaka")).date())
    return OWNER_URL


def pool_for(url, role):
    return ConnectionPool(
        make_conninfo(url, user=role, password="test"),  # noqa: S106
        min_size=1,
        max_size=2,
        open=True,
    )


@pytest.fixture(scope="session")
def reader(database):
    with pool_for(database, "insight_reader") as pool:
        yield pool


@pytest.fixture(scope="session")
def auth(database):
    with pool_for(database, "insight_auth") as pool:
        yield pool


@pytest.fixture(scope="session")
def index(tmp_path_factory):
    index = DocumentIndex(str(tmp_path_factory.mktemp("chroma")), WordEmbeddings())
    index.rebuild([1, 2])
    return index


@pytest.fixture
def service(reader, index):
    def build(plans=(), reply=None, **overrides):
        settings = Settings(
            _env_file=None, reader_database_url="x", auth_database_url="x", **overrides
        )
        return InsightService(settings, reader, index, ScriptedAssistant(plans, reply))

    return build


@pytest.fixture
def client(auth, service):
    def build(*args, **kwargs):
        app.state.auth = auth
        app.state.service = service(*args, **kwargs)
        return TestClient(app)  # not entered as a context manager, so lifespan is skipped

    return build


def data_plan(sql, title="Result"):
    return Plan(reasoning="", route="data", title=title, sql=sql)


def docs_plan():
    return Plan(reasoning="", route="documents", title="", sql="")


def doc_answer(answer, *ids, answerable=True):
    return DocumentAnswer(answerable=answerable, answer=answer, source_ids=list(ids))
