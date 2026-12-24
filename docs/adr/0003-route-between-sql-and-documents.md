# 3. Route between SQL and document search

**Status:** accepted

## Context
Embedding sales rows for retrieval cannot answer "total revenue in the last 7 days", because a few retrieved rows cannot be summed into a correct total. Policies, on the other hand, are plain text.

## Decision
One model call picks a route: SQL for numbers, document search for policies, or no answer. The schema asks for reasoning before the route. Without that, `qwen3:8b` sent all three document questions in the development set to "unsupported".

Document answers must cite a section that was actually retrieved, otherwise the service returns no answer. Each shop has its own Chroma collection.

## Consequences
- Questions that need both sources at once are not supported yet.
