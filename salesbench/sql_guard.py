"""Restrict generated SQL to one read-only query over the selected catalog."""
import json
import re

from pglast.parser import ParseError

from pglast.parser import parse_sql_json

FUNCTIONS = frozenset("""
    abs age avg btrim ceil ceiling concat count date_part date_trunc dense_rank extract floor greatest
    least length lower ltrim max min nullif percentile_cont percentile_disc rank replace round row_number
    rtrim split_part substring sum to_char upper
""".split())
TYPES = frozenset("""
    bool boolean bpchar date decimal float4 float8 int2 int4 int8 integer interval
    numeric smallint text time timestamp timestamptz timetz varchar
""".split())
FORBIDDEN = frozenset({
    "IntoClause", "LockingClause", "RangeFunction", "RangeTableFunc", "TableFunc",
})


def parse_diagnostic(exc):
    """Bounded parser feedback; never rewrite the submitted SQL."""
    if not isinstance(exc, ParseError):
        return None
    message = str(exc.args[0]) if exc.args else "syntax error"
    message = " ".join(message.split())[:220]
    index = exc.args[1] if len(exc.args) > 1 else None
    result = "ParseError: " + message
    if type(index) is int and index >= 0:
        result += f" (parser index {index})"
    if re.search(r'at or near ["\']do["\']', message, re.IGNORECASE):
        result += ". Если do — псевдоним, переименуй его в ord_d в объявлении и во всех ссылках."
    return result


def validate(statement, schema, tables):
    if not isinstance(statement, str) or not statement.strip() or len(statement) > 16000:
        raise ValueError("SQL должен быть непустой строкой до 16000 символов")
    parsed = json.loads(parse_sql_json(statement))["stmts"]
    if len(parsed) != 1 or "SelectStmt" not in parsed[0]["stmt"]:
        raise ValueError("Разрешён один запрос SELECT")
    def walk(node, scope):
        if isinstance(node, dict):
            for name, value in node.items():
                if name == "SelectStmt":
                    visible = set(scope)
                    clause = value.get("withClause", {})
                    entries = [item["CommonTableExpr"] for item in clause.get("ctes", [])]
                    if clause.get("recursive"):
                        visible.update(entry["ctename"] for entry in entries)
                    for entry in entries:
                        walk(entry["ctequery"], visible)
                        visible.add(entry["ctename"])
                    walk({key: child for key, child in value.items() if key != "withClause"}, visible)
                else:
                    check(name, value, scope)
                    walk(value, scope)
        elif isinstance(node, list):
            for value in node:
                walk(value, scope)

    def check(name, value, scope):
        if name in FORBIDDEN or (name.endswith("Stmt") and name != "SelectStmt"):
            raise ValueError("Разрешён только SELECT без блокировок и записи")
        if name == "RangeVar":
            table = value["relname"]
            qualifier = value.get("schemaname")
            if value.get("catalogname") or qualifier not in (None, schema):
                raise ValueError("Схема отсутствует в каталоге")
            if table not in tables and (qualifier or table not in scope):
                raise ValueError("Таблица отсутствует в каталоге")
        if name == "FuncCall":
            parts = [part["String"]["sval"] for part in value["funcname"]]
            if parts[-1] not in FUNCTIONS or (len(parts) != 1 and parts[:-1] != ["pg_catalog"]):
                raise ValueError("SQL-функция отсутствует в разрешённом списке")
        if name in ("A_Expr", "SortBy"):
            operator = value.get("name", value.get("useOp", []))
            if len(operator) > 1:
                raise ValueError("Пользовательские операторы запрещены")
        if name == "TypeName":
            parts = [part["String"]["sval"] for part in value.get("names", [])]
            if not parts or parts[-1] not in TYPES or (len(parts) > 1 and parts[:-1] != ["pg_catalog"]):
                raise ValueError("SQL-тип отсутствует в разрешённом списке")

    walk(parsed, frozenset())
    return statement.strip().removesuffix(";")
