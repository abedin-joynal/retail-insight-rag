"""Question -> plan -> checked SQL or cited documents -> answer."""

import json
import logging
import time
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal
from zoneinfo import ZoneInfo

import psycopg
from bangla_timex import find_dates
from psycopg_pool import ConnectionPool
from pydantic import BaseModel

from insight.config import Settings
from insight.database import QueryResult, run_query
from insight.documents_index import DocumentIndex
from insight.guard import UnsafeSQL, check_product_names, check_sql
from insight.llm import Assistant, Plan, Usage, is_bangla

log = logging.getLogger("insight")


class Source(BaseModel):
    id: str
    title: str
    text: str


class Metrics(BaseModel):
    latency_ms: int
    input_tokens: int
    output_tokens: int
    cost_usd: float | None
    repaired: bool


class Answer(BaseModel):
    kind: Literal["data", "documents", "no_answer"]
    text: str
    columns: list[str] = []
    rows: list[list[Any]] = []
    truncated: bool = False
    sql: str | None = None
    sources: list[Source] = []
    metrics: Metrics


def _no_answer(question: str) -> str:
    if is_bangla(question):
        return "আপনার দোকানের তথ্য থেকে এই প্রশ্নের উত্তর দেওয়া সম্ভব হয়নি।"
    return "I couldn't answer that from your shop's data or documents."


def _json_value(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(round(value, 2))
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


class InsightService:
    def __init__(
        self,
        settings: Settings,
        reader: ConnectionPool,
        index: DocumentIndex,
        assistant: Assistant,
    ) -> None:
        self._settings = settings
        self._reader = reader
        self._index = index
        self._assistant = assistant

    def ask(self, tenant_id: int, question: str) -> Answer:
        started = time.perf_counter()
        usage = Usage()
        fields = self._answer_fields(tenant_id, question, usage)
        repaired = fields.pop("repaired", False)
        s = self._settings
        cost = None
        if s.input_price_per_million is not None and s.output_price_per_million is not None:
            cost = (
                usage.input_tokens * s.input_price_per_million
                + usage.output_tokens * s.output_price_per_million
            ) / 1_000_000
        metrics = Metrics(
            latency_ms=round((time.perf_counter() - started) * 1000),
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cost_usd=cost,
            repaired=repaired,
        )
        answer = Answer(**fields, metrics=metrics)
        # The question itself is left out: it may contain personal information.
        log.info(json.dumps({"tenant_id": tenant_id, "kind": answer.kind, **metrics.model_dump()}))
        return answer

    def _answer_fields(self, tenant_id: int, question: str, usage: Usage) -> dict[str, Any]:
        products = self._product_names(tenant_id)
        plan = self._assistant.plan(
            question, products, usage, today=self._today(), dates=self._date_hints(question)
        )
        if plan.route == "data":
            return self._from_data(tenant_id, question, products, plan, usage)
        if plan.route == "documents":
            return self._from_documents(tenant_id, question, usage)
        return {"kind": "no_answer", "text": _no_answer(question)}

    def _today(self) -> date:
        return datetime.now(ZoneInfo(self._settings.timezone)).date()

    def _date_hints(self, question: str) -> list[str]:
        """Bangla date phrases as SQL conditions, so the model does no date arithmetic."""
        if not self._settings.bangla_date_hints:
            return []
        return [
            f"{d.text} = sold_on BETWEEN DATE '{d.first}' AND DATE '{d.last}'"
            for d in find_dates(question, self._today())
        ]

    def _product_names(self, tenant_id: int) -> list[str]:
        """Real names for the prompt, so the model does not guess how a product is stored."""
        s = self._settings
        result = run_query(
            self._reader,
            tenant_id,
            "SELECT name || ' = ' || name_bn FROM products ORDER BY name",
            timezone=s.timezone,
            timeout_ms=s.statement_timeout_ms,
            max_rows=s.max_products_in_prompt,
        )
        return [row[0] for row in result.rows]

    def _run(self, tenant_id: int, query: str, products: list[str]) -> tuple[str, QueryResult]:
        safe = check_sql(query)
        s = self._settings
        if len(products) < s.max_products_in_prompt:  # a full list may have been cut short
            check_product_names(safe, {part for p in products for part in p.split(" = ")})
        return safe, run_query(
            self._reader,
            tenant_id,
            safe,
            timezone=s.timezone,
            timeout_ms=s.statement_timeout_ms,
            max_rows=s.max_rows,
        )

    def _from_data(
        self, tenant_id: int, question: str, products: list[str], plan: Plan, usage: Usage
    ) -> dict[str, Any]:
        repaired = False
        try:
            safe, result = self._run(tenant_id, plan.sql, products)
        except (UnsafeSQL, psycopg.errors.DatabaseError) as first:
            repaired = True
            reason = str(first).splitlines()[0] if str(first) else type(first).__name__
            plan = self._assistant.plan(
                question,
                products,
                usage,
                today=self._today(),
                dates=self._date_hints(question),
                failure=f"SQL: {plan.sql}\nError: {reason}",
            )
            try:
                if plan.route != "data":
                    raise UnsafeSQL("No query after repair.")
                safe, result = self._run(tenant_id, plan.sql, products)
            except (UnsafeSQL, psycopg.errors.DatabaseError):
                return {"kind": "no_answer", "text": _no_answer(question), "repaired": True}
        # Rows go straight to the caller, so the model never gets to restate a number.
        return {
            "kind": "data",
            "text": plan.title,
            "columns": result.columns,
            "rows": [[_json_value(v) for v in row] for row in result.rows],
            "truncated": result.truncated,
            "sql": safe,
            "repaired": repaired,
        }

    def _from_documents(self, tenant_id: int, question: str, usage: Usage) -> dict[str, Any]:
        sections = self._index.search(tenant_id, question)
        reply = self._assistant.answer(question, sections, usage) if sections else None
        cited = [s for s in sections if reply and s.id in reply.source_ids]
        if reply is None or not reply.answerable or not reply.answer or not cited:
            return {"kind": "no_answer", "text": _no_answer(question)}
        return {
            "kind": "documents",
            "text": reply.answer,
            "sources": [Source(id=s.id, title=s.title, text=s.text) for s in cited],
        }
