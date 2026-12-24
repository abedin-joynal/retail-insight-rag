from insight.llm import ModelError

from .conftest import data_plan

KEY = {"X-API-Key": "demo-dhaka"}


def test_requires_a_valid_key(client):
    c = client()
    assert c.post("/v1/ask", json={"question": "sales?"}).status_code == 401
    bad = {"X-API-Key": "nope"}
    assert c.post("/v1/ask", json={"question": "sales?"}, headers=bad).status_code == 401


def test_tenant_comes_from_the_key_not_the_body(client):
    c = client([data_plan("SELECT DISTINCT tenant_id FROM products")])
    r = c.post("/v1/ask", json={"question": "which shop?", "tenant_id": 2}, headers=KEY)
    assert r.status_code == 200 and r.json()["rows"] == [[1]]


def test_rejects_bad_questions(client):
    for question in ("", "x" * 501):
        assert client().post("/v1/ask", json={"question": question}, headers=KEY).status_code == 422


def test_model_failure_is_a_clean_502(client, monkeypatch):
    c = client()

    def fail(*args, **kwargs):
        raise ModelError("The language model request failed.")

    monkeypatch.setattr(c.app.state.service._assistant, "plan", fail)
    r = c.post("/v1/ask", json={"question": "sales?"}, headers=KEY)
    assert r.status_code == 502 and r.json()["detail"] == "The language model request failed."


def test_health_and_home(client):
    c = client()
    assert c.get("/health").json() == {"status": "ok"}
    assert "Ask about your shop" in c.get("/").text
