# retail-insight-rag

Ask questions about a shop's sales, stock and policies in **English or Bangla**. Answers come with the SQL or the document section behind them.

| Question | How it is answered |
|---|---|
| Which products will run out within 7 days? | SQL over sales and stock |
| গত ৭ দিনে মোট বিক্রি কত টাকা? | SQL over sales |
| How many days do customers have to return an item? | Shop policy, with its source |
| Which employee sold the most? | Says it can't answer; the data isn't there |

![Products that will run out within 7 days, with days left for each](docs/screenshot.jpg)

All data is synthetic: two demo shops, 18 products each, 120 days of sales.

## How it works

```mermaid
flowchart LR
    Q[Question + API key] --> P[LLM picks a route]
    P -->|data| G[SQL allow-list]
    G --> DB[(PostgreSQL<br/>read-only, row-level security)]
    DB --> A[Rows + SQL]
    G -.->|error, one retry| P
    P -->|documents| S[(Chroma<br/>one collection per shop)]
    S --> C[LLM answers with citation]
    C --> A2[Answer + source]
    P -->|unsupported| N[No answer]
```

- **Tenant isolation is enforced by PostgreSQL**, not by the prompt or the SQL parser. Tests attack the database with the parser bypassed. [Why](docs/adr/0001-postgres-enforces-tenants.md)
- **The model never restates a number.** Rows go straight from the database to the caller, and sales rows are never sent to the model. [Why](docs/adr/0002-model-never-restates-numbers.md)
- **Bangla dates are worked out in code.** [bangla-timex](https://github.com/abedin-joynal/bangla-timex) turns "গত মাসে" into exact dates before the model writes SQL. [Why, with measurements](docs/adr/0004-resolve-bangla-dates-in-code.md)
- **Numbers use SQL and policies use retrieval**, because retrieved rows can't be added up reliably. [Why](docs/adr/0003-route-between-sql-and-documents.md)

## Measured results

`qwen3:8b` (4-bit) through Ollama on an Apple silicon Mac with 16 GB of memory, 24 December 2026:

| 44 questions | First run | After date handling was added |
|---|---|---|
| Data (SQL) | 25 / 27 | 27 / 27 |
| Documents | 5 / 9 | 6 / 9 |
| Should decline to answer | 8 / 8 | 8 / 8 |
| **Overall** | **38 / 44 (86%)** | **41 / 44 (93%)** |
| English | 30 / 34 | 32 / 34 |
| Bangla | 8 / 10 | 9 / 10 |
| Median time per answer | 16.3 s | 28.1 s |

**The first run is the fairer number.** Those questions had never been used when it was made. The second run came after their failures had been seen, so treat it as a regression check. The timings come from a laptop that was doing other work, so they are only a rough guide.

All three remaining misses are policy questions that the model declined to answer.

A separate set of 28 new Bangla questions measured the date handling: correct answers to the 22 date questions rose from 13 to 20. The [design record](docs/adr/0004-resolve-bangla-dates-in-code.md) shows how much came from each change.

The same author wrote the code and the questions, so this is not an independent benchmark. A data answer passes when its rows match a hand-written reference query. Details are in [`evals/`](evals/).

## Run it

You need Docker and [Ollama](https://ollama.com).

```bash
ollama pull qwen3:8b
cp .env.example .env
docker compose up --build
```

Open <http://localhost:8000>. The first start downloads a multilingual embedding model of roughly 240 MB. On Linux, Ollama must listen on an address that containers can reach (`OLLAMA_HOST`).

```bash
curl localhost:8000/v1/ask -H 'X-API-Key: demo-dhaka' \
  -H 'Content-Type: application/json' \
  -d '{"question": "Which products are low on stock?"}'
```

The demo keys are `demo-dhaka` and `demo-chittagong`. They are public, so replace them before using real data. Demo sales end on the day you seed; refresh them with `docker compose run --rm seed insight-seed --reset`.

To use a hosted OpenAI model, set `LLM_MODEL` and `OPENAI_API_KEY` in `.env`. Its package is in the image, but only Ollama has been tested. Hosted models receive the question, product names and matching policy sections.

## Develop

Tests need an empty PostgreSQL 15+ database and a superuser. They create two roles, `insight_reader` and `insight_auth`, so use a disposable server. No model is needed.

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
export TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5432/insight_test
pytest
```

To score a model, seed a database with `insight-seed`, set the URLs from `src/insight/config.py`, then run `python evals/run.py --split dev`.

## Known limits

- A wrong query gives a wrong answer. That is why the SQL is shown.
- Document questions are the weak spot with this small model.
- Questions that need both sales data and a policy are not supported.
- No rate limiting, key rotation or conversation memory.
