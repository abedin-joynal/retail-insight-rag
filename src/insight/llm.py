"""All model calls. Everything returned here is untrusted until checked by the service."""

from dataclasses import dataclass
from datetime import date
from typing import Any, Literal, Protocol

from langchain.chat_models import init_chat_model
from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel, Field

from insight.config import Settings
from insight.documents_index import Section


def is_bangla(text: str) -> bool:
    return any("\u0980" <= c <= "\u09ff" for c in text)


class ModelError(RuntimeError):
    pass


class Plan(BaseModel):
    """How to answer a shop owner's question."""

    # First on purpose: small models route badly if they must commit before reasoning.
    reasoning: str = Field(
        description="One sentence: what is asked, and which tables or shop documents could hold it"
    )
    route: Literal["data", "documents", "unsupported"]
    title: str = Field(description="Short label for the result, in the question's language")
    sql: str = Field(description="One PostgreSQL SELECT for the data route, otherwise empty")


class DocumentAnswer(BaseModel):
    """An answer supported by the supplied sections."""

    answerable: bool = Field(description="False if the sections do not contain the answer")
    answer: str = Field(description="Short answer in the question's language, or empty")
    source_ids: list[str] = Field(description="Ids of the sections that support the answer")


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0


class Assistant(Protocol):
    def plan(
        self,
        question: str,
        products: list[str],
        usage: Usage,
        *,
        today: date,
        dates: list[str],
        failure: str | None = None,
    ) -> Plan: ...

    def answer(self, question: str, sections: list[Section], usage: Usage) -> DocumentAnswer: ...


PLAN_PROMPT = """You plan answers for a Bangladeshi shop owner who writes in English or Bangla.

Choose a route:
- data: the answer is in the tables below (prices, stock, sales, suppliers). Write SQL.
- documents: the question is about a shop rule or procedure, such as returns, refunds, opening
  hours, delivery, storage, damaged goods, cash closing or loyalty. The documents are searched
  in the next step, so choose this even though you cannot see them. Leave sql empty.
- unsupported: a request to change data, a topic unrelated to this shop, or facts the tables do
  not hold (customers, employees, profit, purchase cost). Leave sql empty.

PostgreSQL tables (they already contain only this owner's shop):
products(id, sku, name, name_bn, category, supplier, unit_price, reorder_level, lead_time_days)
  category is one of: Grocery, Dairy, Beverage, Snacks, Household
  name is English, e.g. 'Soybean Oil 1L'; name_bn is Bangla
stock(product_id, on_hand)
stock_cover(product_id, avg_daily_units, days_left)
  days_left is how many days the stock will last. Use it for "will run out within N days".
sales(id, product_id, sold_on date, quantity, unit_price, payment_method)
  payment_method is one of: cash, bkash, card

SQL rules:
- One SELECT. Use only these tables. Join on product_id = products.id.
- Revenue is SUM(quantity * unit_price) from sales. Units sold is SUM(quantity).
- Today is CURRENT_DATE. "Last N days" includes today: sold_on > CURRENT_DATE - N.
- "This month" starts at date_trunc('month', CURRENT_DATE).
- Low stock means on_hand <= reorder_level.
- When listing products, select name.
- For a specific product, copy its exact name from the product list: name = '...'.
- Put parentheses around OR conditions when combining them with AND.
- Select only the columns the question asks for.
"""

ANSWER_PROMPT = """Answer the shop owner's question using only the sections given.
Keep every number exactly as written.
If the sections do not answer the question, set answerable to false."""


class LangChainAssistant:
    def __init__(self, model: BaseChatModel) -> None:
        self._model = model

    def _ask[T: BaseModel](self, schema: type[T], system: str, user: str, usage: Usage) -> T:
        # json_schema avoids forced tool calls, which some current models reject.
        runnable = self._model.with_structured_output(
            schema, method="json_schema", include_raw=True
        )
        try:
            result: Any = runnable.invoke([("system", system), ("human", user)])
        except Exception as e:  # each provider raises its own error types
            raise ModelError("The language model request failed.") from e
        spent = getattr(result["raw"], "usage_metadata", None) or {}
        usage.input_tokens += spent.get("input_tokens", 0)
        usage.output_tokens += spent.get("output_tokens", 0)
        if not isinstance(result["parsed"], schema):
            raise ModelError("The language model did not return a valid answer.")
        return result["parsed"]

    def plan(
        self,
        question: str,
        products: list[str],
        usage: Usage,
        *,
        today: date,
        dates: list[str],
        failure: str | None = None,
    ) -> Plan:
        user = "Product list:\n" + "\n".join(products) + f"\n\nQuestion: {question}"
        user += f"\nToday is {today:%A} {today}."
        if dates:
            user += "\n\nDates in the question, already worked out. Use exactly these:\n"
            user += "\n".join(dates)
        if failure:
            user += f"\n\nYour previous attempt failed. Fix it.\n{failure}"
        return self._ask(Plan, PLAN_PROMPT, user, usage)

    def answer(self, question: str, sections: list[Section], usage: Usage) -> DocumentAnswer:
        context = "\n\n".join(f"[{s.id}]\n{s.text}" for s in sections)
        language = "Bangla" if is_bangla(question) else "English"
        user = f"Sections:\n{context}\n\nQuestion: {question}\n\nReply in {language}."
        return self._ask(DocumentAnswer, ANSWER_PROMPT, user, usage)


def build_assistant(settings: Settings) -> Assistant:
    provider, _, name = settings.llm_model.partition(":")
    options: dict[str, Any] = {}
    if provider == "ollama":
        options = {
            "base_url": settings.ollama_base_url,
            "temperature": 0,
            "reasoning": False,
            "num_ctx": 4096,
            "client_kwargs": {"timeout": settings.llm_timeout_seconds},
        }
    else:
        options = {"timeout": settings.llm_timeout_seconds}
    return LangChainAssistant(init_chat_model(name, model_provider=provider, **options))
