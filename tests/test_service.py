from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from insight.documents_index import split_sections
from insight.llm import Plan

from .conftest import data_plan, doc_answer, docs_plan


def test_data_answer_comes_from_the_database(service):
    answer = service([data_plan("SELECT COUNT(*) AS n FROM products")]).ask(1, "How many?")
    assert (answer.kind, answer.columns, answer.rows) == ("data", ["n"], [[18]])
    assert not answer.metrics.repaired


def test_unsafe_sql_gets_one_repair_with_the_reason(service):
    s = service([data_plan("SELECT * FROM api_keys"), data_plan("SELECT 7 AS n")])
    answer = s.ask(1, "q?")
    assert answer.rows == [[7]] and answer.metrics.repaired
    assert "Table api_keys is not allowed" in s._assistant.failures[1]


def test_database_error_is_also_repaired(service):
    s = service([data_plan("SELECT nope FROM products"), data_plan("SELECT 7 AS n")])
    assert s.ask(1, "q?").rows == [[7]]


def test_gives_up_after_one_repair(service):
    s = service([data_plan("DROP TABLE sales"), data_plan("DROP TABLE sales")])
    answer = s.ask(1, "q?")
    assert answer.kind == "no_answer" and answer.sql is None


def test_rows_are_capped_and_marked(service):
    answer = service([data_plan("SELECT id FROM sales")], max_rows=5).ask(1, "q?")
    assert len(answer.rows) == 5 and answer.truncated


def test_document_answer_has_its_source(service):
    s = service([docs_plan()], doc_answer("7 days", "returns.md#return-window"))
    answer = s.ask(1, "How many days is the return window for unopened items?")
    assert answer.kind == "documents"
    assert "within 7 days" in answer.sources[0].text


def test_documents_are_separate_per_tenant(service):
    s = service([docs_plan()], doc_answer("3 days", "policies.md#return-window"))
    s.ask(2, "How many days is the return window for unopened items?")
    assert {x.id.split("#")[0] for x in s._assistant.sections} == {"policies.md"}


def test_invented_citation_is_not_an_answer(service):
    s = service([docs_plan()], doc_answer("30 days", "made-up.md#x"))
    assert s.ask(1, "return window?").kind == "no_answer"


def test_unsupported_question_replies_in_its_language(service):
    plan = Plan(reasoning="", route="unsupported", title="", sql="")
    assert service([plan]).ask(1, "Who is my best employee?").text.startswith("I couldn't")
    assert "দোকানের" in service([plan]).ask(1, "আমার সেরা কর্মচারী কে?").text


def test_cost_is_reported_only_when_prices_are_set(service):
    plan = data_plan("SELECT 1 AS n")
    assert service([plan]).ask(1, "q?").metrics.cost_usd is None
    priced = service([plan], input_price_per_million=2, output_price_per_million=10)
    assert priced.ask(1, "q?").metrics.cost_usd == 0.0003


def test_sections_have_stable_ids():
    (first, second) = split_sections("a.md", "# T\n\n## One two\nx\n\n## Three\ny\n")
    assert (first.id, first.text, second.id) == ("a.md#one-two", "x", "a.md#three")


def test_model_gets_only_this_shops_product_names(service):
    s = service([data_plan("SELECT 1 AS n")])
    s.ask(1, "q?")
    assert len(s._assistant.products) == 18
    assert "Sugar 1kg = চিনি ১ কেজি" in s._assistant.products


def test_stock_cover_matches_a_direct_calculation(service):
    direct = """SELECT p.name FROM products p JOIN stock k ON k.product_id = p.id
        WHERE k.on_hand * 30 < 7 * (SELECT SUM(quantity) FROM sales
            WHERE product_id = p.id AND sold_on > CURRENT_DATE - 30) ORDER BY 1"""
    view = """SELECT p.name FROM products p JOIN stock_cover c ON c.product_id = p.id
        WHERE c.days_left < 7 ORDER BY 1"""
    answers = [service([data_plan(q)]).ask(1, "q?").rows for q in (direct, view)]
    assert answers[0] and answers[0] == answers[1]


def test_unknown_product_name_is_repaired_instead_of_returning_nothing(service):
    query = "SELECT unit_price FROM products WHERE name = '{}'"
    s = service([data_plan(query.format("Sugar")), data_plan(query.format("Sugar 1kg"))])
    answer = s.ask(1, "Price of sugar?")
    assert answer.rows == [[130.0]] and answer.metrics.repaired
    assert "No product is named 'Sugar'" in s._assistant.failures[1]


def test_bangla_dates_are_worked_out_before_the_model_is_asked(service):
    plan = data_plan("SELECT 1 AS n")
    yesterday = datetime.now(ZoneInfo("Asia/Dhaka")).date() - timedelta(days=1)
    s = service([plan])
    s.ask(1, "গতকাল কত টাকার বিক্রি হয়েছে?")
    assert s._assistant.dates == [
        f"গতকাল = sold_on BETWEEN DATE '{yesterday}' AND DATE '{yesterday}'"
    ]
    assert s._assistant.today == yesterday + timedelta(days=1)
    off = service([plan], bangla_date_hints=False)
    off.ask(1, "গতকাল কত টাকার বিক্রি হয়েছে?")
    assert off._assistant.dates == []
