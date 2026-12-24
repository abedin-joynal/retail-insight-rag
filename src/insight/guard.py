"""Allow-list check for model-written SQL.

This is the first of two layers. PostgreSQL privileges and row-level security are the
second, and they hold even if a query gets past this file.
"""

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.optimizer.scope import traverse_scope

TABLES = frozenset({"products", "stock", "sales", "stock_cover"})

# sqlglot parses functions it knows into typed nodes; anything else is exp.Anonymous.
FUNCTIONS = (
    exp.Sum, exp.Avg, exp.Count, exp.Min, exp.Max, exp.Round, exp.Coalesce, exp.Nullif,
    exp.Abs, exp.Ceil, exp.Floor, exp.Greatest, exp.Least, exp.Lower, exp.Upper, exp.Trim,
    exp.Cast, exp.Case, exp.If, exp.Extract, exp.TimestampTrunc, exp.DateTrunc, exp.CurrentDate,
    exp.CurrentTimestamp, exp.TimeToStr, exp.RowNumber, exp.Rank, exp.DenseRank, exp.Lag,
    exp.Lead, exp.Concat, exp.And, exp.Or, exp.Xor, exp.Exists, exp.Date,
)  # fmt: skip


class UnsafeSQL(ValueError):
    pass


def check_sql(query: str) -> str:
    """Return normalised SQL, or raise UnsafeSQL with a reason the model can act on."""
    try:
        statements = sqlglot.parse(query, read="postgres")
    except (SqlglotError, RecursionError) as e:
        raise UnsafeSQL("The SQL could not be parsed as PostgreSQL.") from e
    if len(statements) != 1 or statements[0] is None:
        raise UnsafeSQL("Exactly one statement is allowed.")
    tree = statements[0]
    if not isinstance(tree, (exp.Select, exp.SetOperation)):
        raise UnsafeSQL("Only SELECT statements are allowed.")

    for node in tree.walk():
        if isinstance(node, (exp.DML, exp.DDL, exp.Command)) and not isinstance(node, exp.Query):
            raise UnsafeSQL("Only SELECT statements are allowed.")
        if isinstance(node, (exp.Into, exp.Lock)):
            raise UnsafeSQL("SELECT INTO and row locks are not allowed.")
        if isinstance(node, exp.With) and node.recursive:
            raise UnsafeSQL("Recursive queries are not allowed.")
        if isinstance(node, exp.Func) and not isinstance(node, FUNCTIONS):
            name = node.name if isinstance(node, exp.Anonymous) else node.sql_name()
            raise UnsafeSQL(f"Function {name} is not allowed.")
        if isinstance(node, exp.Table) and (node.db or node.catalog):
            raise UnsafeSQL("Schema-qualified tables are not allowed.")

    # Scope analysis separates real tables from CTE names, even if a CTE shadows one.
    for scope in traverse_scope(tree):
        for source in scope.sources.values():
            if isinstance(source, exp.Table) and source.name.lower() not in TABLES:
                raise UnsafeSQL(f"Table {source.name or 'expression'} is not allowed.")
    return tree.sql(dialect="postgres")


def check_product_names(query: str, known: set[str]) -> None:
    """Reject name = 'X' for an unknown X, which would silently return an empty or NULL result."""
    for node in sqlglot.parse_one(query, read="postgres").find_all(exp.EQ, exp.In):
        if not isinstance(node.this, exp.Column) or node.this.name not in ("name", "name_bn"):
            continue
        values = node.expressions if isinstance(node, exp.In) else [node.expression]
        for value in values:
            if isinstance(value, exp.Literal) and value.this not in known:
                raise UnsafeSQL(
                    f"No product is named '{value.this}'. Use an exact name from the product list."
                )
