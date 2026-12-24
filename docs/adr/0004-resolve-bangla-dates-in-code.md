# 4. Work out Bangla dates in code

**Status:** accepted

## Context
`qwen3:8b` often turned Bangla date phrases into the wrong days. It read "গত মাসে" (last month) as the month ending today, and "গত পরশু" (two days ago) as yesterday. It also assumed the year was 2023, because the prompt never gave today's date.

## Decision
The prompt now states today's date. `bangla-timex` also finds Bangla date phrases and passes them to the model as ready-made SQL conditions.

## Evidence
28 new Bangla questions, written before the first run and not used for tuning:

| Setup | Date questions | Weeks | No date in question |
|---|---|---|---|
| Neither | 13 / 22 | 0 / 2 | 4 / 4 |
| `bangla-timex` only | 21 / 22 | 2 / 2 | 4 / 4 |
| Today's date only | 16 / 22 | 0 / 2 | 4 / 4 |
| **Both (adopted)** | **20 / 22** | **2 / 2** | **4 / 4** |

- Today's date alone fixes most calendar dates. The library adds "last month", "two days ago" and weeks.
- 20 against 21 is one question in a single run, which is too small a difference to choose between them. Today's date stays because English questions need it too.
- Both remaining failures used the right days. One reported units instead of taka, and the other also split the result by product.
- "Weeks" is separate because the answer depends on this project's rule that weeks start on Sunday, which the model was not told.
- The library recognised every date phrase in this set. The test shows what correct dates are worth, not how often real phrasing is recognised.

## Consequences
- English date phrases still depend on the model.
- `BANGLA_DATE_HINTS=false` turns the library off.
- Fixed dates in the question set assume 24 December 2026. To repeat the comparison, set the clock and the seed date to that day.
