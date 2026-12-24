# 2. The model never restates numbers

**Status:** accepted

## Context
The usual design sends query results back to the model to be written up. That adds a second model call, sends sales figures to the provider, and lets the model change a number.

## Decision
For data questions the model writes SQL and a short title before any result exists. The rows go from PostgreSQL straight to the caller, along with the SQL.

## Consequences
- Displayed numbers are exactly what the query returned, and sales rows are never sent to the model provider.
- Answers are tables, not prose.
- A wrong query still gives a wrong answer. The SQL is shown and the evaluation measures how often this happens.
