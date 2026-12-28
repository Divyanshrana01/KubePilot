import datetime
import decimal
import json
import re
import uuid
from typing import Any

import psycopg2
from psycopg2.sql import SQL, Identifier

from app.config import settings
from app.services.llm_service import generate
from app.services.query_cache_service import query_cache

# psycopg2 returns driver-native types (datetime, Decimal, UUID, bytes, ...) that
# json.dumps can't handle directly, so each value is normalized to a JSON-safe type
# before a row is returned to callers.
def _serialize_value(value: Any) -> Any:
    if isinstance(value, datetime.datetime):
        return value.isoformat()
    if isinstance(value, datetime.date):
        return value.isoformat()
    if isinstance(value, datetime.time):
        return value.isoformat()
    if isinstance(value, datetime.timedelta):
        return str(value)
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


def _serialize_row(row: dict[str, Any]) -> dict[str, Any]:
    """Serialize all values in a row dict for JSON compatibility."""
    return {k: _serialize_value(v) for k, v in row.items()}


def is_select_only(sql: str) -> bool:
    """Return True if the SQL is a SELECT statement only."""
    # A first check with a clear error. The database login used to run the query is the real limit.
    cleaned = sql.strip().lower()
    if not cleaned.startswith("select"):
        return False
    forbidden = ["insert", "update", "delete", "drop", "alter", "create", "truncate", "grant", "revoke"]
    for kw in forbidden:
        # \b word boundaries prevent false positives on identifiers that merely
        # contain a forbidden keyword as a substring, e.g. a column named "updated_at".
        if re.search(rf"\b{kw}\b", cleaned):
            return False
    return True



# Generated SQL never runs with the app's own login. This one can only read the operations tables,
# so it also decides which tables the model is told about.
def _connect_read_only():
    return psycopg2.connect(settings.database_url, user="ops_reader", password=settings.ops_reader_password)


# Columns with more different values than this are described by their type only. Low enough to
# leave out the engineers' names, which the model doesn't need.
_MAX_LISTED_VALUES = 15


class SQLService:
    def __init__(self):
        self._schema_context: str | None = None

    def _build_schema_context(self) -> str:
        # Memoized per instance: the schema doesn't change within a process's
        # lifetime, so this avoids hitting information_schema on every SQL generation call.
        if self._schema_context is not None:
            return self._schema_context

        conn = _connect_read_only()
        cur = conn.cursor()
        cur.execute("""
            SELECT table_name, column_name, data_type
            FROM information_schema.columns
            WHERE table_schema = 'public'
            ORDER BY table_name, ordinal_position;
        """)
        rows = cur.fetchall()
        cur.execute("""
            SELECT conrelid::regclass::text, pg_get_constraintdef(oid)
            FROM pg_constraint
            WHERE contype = 'f' AND has_table_privilege(conrelid, 'SELECT')
            ORDER BY 1, 2;
        """)
        links = cur.fetchall()
        # The values themselves, where there are few: without them the model compares with
        # 'ready' when the column holds 'Ready', and the count is silently wrong.
        values = {}
        for table, col, dtype in rows:
            if dtype == "character varying":
                column = SQL("SELECT DISTINCT {} FROM {} ORDER BY 1 LIMIT %s").format(Identifier(col), Identifier(table))
                cur.execute(column, (_MAX_LISTED_VALUES + 1,))
                found = [repr(v) for (v,) in cur.fetchall() if v is not None]
                if len(found) <= _MAX_LISTED_VALUES:
                    values[table, col] = found
        cur.close()
        conn.close()


        tables: dict[str, list[str]] = {}
        for table, col, dtype in rows:
            listed = f": {', '.join(values[table, col])}" if (table, col) in values else ""
            tables.setdefault(table, []).append(f"{col} ({dtype}{listed})")

        lines = ["Database schema:"]
        for table, cols in tables.items():
            lines.append(f"  {table}: {', '.join(cols)}")
        lines.append("Links (many rows of the first table to one row of the second):")
        for table, link in links:
            lines.append(f"  {table}: {link}")

        self._schema_context = "\n".join(lines)
        return self._schema_context

    
    def generate_sql(self, question: str) -> dict:
        # Keyed on the natural-language question, separate from execute_sql's cache
        # (which keys on the generated SQL), so a repeated question skips the LLM
        # call even before any SQL text exists.
        cached = query_cache.get_sql_generation(question)
        if cached is not None:
            return {"sql": cached, "explanation": ""}

        schema = self._build_schema_context()
        system = (
            "You are a SQL expert. Given a database schema and a question, "
            "generate a valid PostgreSQL SELECT query. Return JSON with keys: sql, explanation.\n"
            "- Two things are related only if a chain of links leads from one to the other, each step going from "
            "many to one. Sharing a parent is not a relation: incidents and deployments both belong to a cluster, "
            "but nothing records which deployment an incident was about, so incidents can't be counted per deployment.\n"
            "- When joining would repeat the rows you are counting or averaging, count distinct ids or aggregate first.\n"
            "- Where a column lists its values, use them exactly as written.\n"
            f"- Today is {datetime.date.today()}. For relative dates such as last month, use CURRENT_DATE.\n"
            "- You see the columns, not the rows. A date, name or number you don't recognise is not a reason to refuse: "
            "write the query and let it return nothing.\n"
            "- If no column records what the question asks for, do not guess or use something similar. "
            "Return an empty sql, and in explanation say in one or two plain sentences what isn't recorded and "
            "what could be asked instead."
        )
        user = f"{schema}\n\nQuestion: {question}\n\nReturn only the JSON."
        result = generate(system, user, model=settings.vanna_model, temperature=settings.vanna_temperature)
        text = result["text"]

        # The model is asked for raw JSON but still sometimes wraps it in a markdown
        # code fence; strip the fence lines so json.loads doesn't choke on them.
        text = text.strip()
        if text.startswith("```"):
            text = "\n".join(text.splitlines()[1:-1]).strip()
        data = json.loads(text)
        payload = {
            "sql": data.get("sql", ""),
            "explanation": data.get("explanation", ""),
        }

        #only the sql is cached, so a refusal would lose its explanation
        if payload["sql"]:
            query_cache.set_sql_generation(question, payload["sql"])
        return payload

    
    def execute_sql(self, sql: str) -> list[dict]:
        # Re-validated here (not just trusted from generate_sql) since callers may
        # pass in arbitrary SQL, e.g. a user-edited query, not only model output.
        if not is_select_only(sql):
            raise ValueError("Only SELECT statements are allowed")

        # Keyed on the exact SQL text, so identical queries skip the DB round-trip.
        cached = query_cache.get_sql_result(sql)
        if cached is not None:
            return cached

        conn = _connect_read_only()
        cur = conn.cursor()
        cur.execute(sql)
        columns = [desc[0] for desc in cur.description] if cur.description else []
        rows = cur.fetchall()
        cur.close()
        conn.close()

        # strict=True turns a columns/row length mismatch into an explicit error
        # instead of silently truncating data.
        result = [_serialize_row(dict(zip(columns, row, strict=True))) for row in rows]
        query_cache.set_sql_result(sql, result)
        return result

