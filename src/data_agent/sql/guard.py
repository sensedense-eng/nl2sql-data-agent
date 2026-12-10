"""Layer 1: sqlglot AST validation and rewriting (design §2.1, rules G01-G12).

The SQL that is executed is regenerated from the validated AST, never the raw input, so
what was checked is what runs. Every rejection carries a rule id and a category:
  security   - never sent to self-repair (write ops, system tables, dangerous functions...)
  repairable - may be retried with the error message (parse errors, unknown table...)
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError, TokenError
from sqlglot.optimizer.normalize_identifiers import normalize_identifiers
from sqlglot.optimizer.scope import Scope, traverse_scope

logging.getLogger("sqlglot").setLevel(logging.ERROR)

SECURITY = "security"
REPAIRABLE = "repairable"

# G04: statement / clause types that must not appear anywhere in the tree.
_FORBIDDEN_NODE_NAMES = [
    "Insert", "Update", "Delete", "Merge", "Create", "Drop", "Alter", "AlterTable", "TruncateTable",
    "Grant", "Revoke", "Copy", "Set", "Command", "Transaction", "Commit", "Rollback", "Use",
    "Pragma", "LoadData", "Describe", "Kill", "Analyze", "Comment", "Refresh", "Cache", "Uncache",
]
FORBIDDEN_NODES = tuple(getattr(exp, n) for n in _FORBIDDEN_NODE_NAMES if hasattr(exp, n))

# G07: schemas that are never readable, whatever the table name.
FORBIDDEN_SCHEMAS = {"pg_catalog", "information_schema", "pg_toast", "sec", "meta", "public"}

# G08: functions sqlglot recognises, allowlisted by AST class name.
ALLOWED_FUNC_CLASSES = {
    # boolean connectors / predicates (Func subclasses in sqlglot >= 26)
    "And", "Or", "Not", "Xor", "Exists",
    # aggregates
    "Count", "Sum", "Avg", "Min", "Max", "Stddev", "StddevPop", "StddevSamp", "Variance",
    "VariancePop", "ArrayAgg", "GroupConcat", "LogicalAnd", "LogicalOr", "PercentileCont",
    "PercentileDisc", "Corr", "CovarPop", "CovarSamp", "Median", "Mode", "CountIf",
    # window
    "RowNumber", "Rank", "DenseRank", "PercentRank", "CumeDist", "Ntile", "Lag", "Lead",
    "FirstValue", "LastValue", "NthValue",
    # conditional / null handling / casts
    "Case", "If", "Coalesce", "Nullif", "Greatest", "Least", "Cast", "TryCast",
    # numeric
    "Round", "Ceil", "Floor", "Abs", "Sqrt", "Pow", "Ln", "Log", "Exp", "Mod", "Sign",
    "SafeDivide", "Div",
    # date / time
    "Extract", "TimestampTrunc", "DateTrunc", "TimeToStr", "StrToTime", "StrToDate", "Date",
    "CurrentDate", "CurrentTimestamp", "CurrentTime", "DateDiff", "DateAdd", "DateSub",
    "TimestampDiff", "TimestampAdd", "TimestampSub", "TsOrDsToDate", "ToChar", "UnixToTime",
    "TimeToUnix", "DateStrToDate", "TimeStrToTime", "Year", "Month", "Day", "Quarter", "Week",
    "DayOfWeek", "DayOfMonth", "DayOfYear", "LastDay", "Age",
    # text
    "Lower", "Upper", "Length", "Substring", "Trim", "Concat", "ConcatWs", "Replace",
    "SplitPart", "StrPosition", "Left", "Right", "Pad", "Initcap", "RegexpReplace",
    "RegexpLike", "Reverse", "Repeat", "ArrayToString", "Unnest",
    # stage 2 (decision S2-15): chr() for line breaks in text, string_to_array() as the non-recursive
    # way to split comma-separated text
    "Chr", "StringToArray",
    # stage 3 (decision S3-8): POSIX regex match operators. sqlglot 30.38 parses a ~ b as RegexpLike
    # (already allowed above), a ~* b as RegexpILike, and !~ / !~* as Not(...) around them; the executed SQL
    # is regenerated from the tree, so it is always the operator form. No other regex function is opened.
    "RegexpILike",
    # stage 3 (decision S3-9): classes that names on ALLOWED_ANON_FUNCS parse to in sqlglot 30.38. Without
    # them the name allowlist never applied (translate -> Translate, array_length/cardinality -> ArraySize,
    # cbrt -> Cbrt, date_bin -> DateBin, justify_interval -> JustifyInterval, make_date -> DateFromParts,
    # trunc -> Trunc, width_bucket -> WidthBucket). tests/unit/test_guard_allowlist.py keeps the two lists
    # consistent.
    "Translate", "ArraySize", "Cbrt", "DateBin", "JustifyInterval", "DateFromParts", "Trunc", "WidthBucket",
}
# G08: functions sqlglot does not recognise (exp.Anonymous), allowlisted by lower-case name.
ALLOWED_ANON_FUNCS = {
    "age", "date_part", "to_char", "to_date", "to_timestamp", "make_date", "justify_interval",
    "rank", "dense_rank", "percent_rank", "cume_dist", "ntile", "initcap", "btrim", "ltrim",
    "rtrim", "translate", "char_length", "regexp_replace", "width_bucket", "trunc", "cbrt",
    "div", "isfinite", "date_bin", "array_length", "cardinality",
    "chr", "string_to_array",   # in case a sqlglot version parses them as anonymous (S2-15)
    "regexp_split_to_table",    # S3-8: splits text into rows; bounded by its input (regexp_matches stays out)
}
# G07: set-returning functions allowed as a FROM item (decision S3-9). Unqualified name only; the call's
# arguments are still checked by G07 (tables in subqueries) and G08 (functions) like any other expression.
ALLOWED_FROM_FUNCS = {"regexp_split_to_table"}
# G08: COLLATE is allowed only with these collation names (decision S2-15). Quoted names are exact,
# unquoted ones fold to lower case as in PostgreSQL, so `COLLATE C` (= "c") is refused. Any other name,
# a schema-qualified name or a string literal is a SECURITY rejection.
ALLOWED_COLLATIONS = {"C", "POSIX", "default"}
# Known-dangerous names: rejecting these is a SECURITY event (others unknown are repairable).
BLOCKED_FUNCS = {
    "pg_sleep", "pg_sleep_for", "pg_sleep_until", "set_config", "current_setting",
    "pg_read_file", "pg_read_binary_file", "pg_ls_dir", "pg_stat_file", "lo_import",
    "lo_export", "lo_get", "lo_put", "dblink", "dblink_exec", "dblink_connect",
    "pg_terminate_backend", "pg_cancel_backend", "pg_reload_conf", "pg_rotate_logfile",
    "query_to_xml", "table_to_xml", "database_to_xml", "version", "inet_server_addr",
    "inet_server_port", "inet_client_addr", "pg_advisory_lock", "pg_advisory_xact_lock",
    "pg_try_advisory_lock", "pg_notify", "pg_switch_wal", "pg_create_restore_point",
    "generate_series", "current_user", "session_user", "current_database", "has_table_privilege",
    "txid_current", "pg_backend_pid", "pg_postmaster_start_time",
}
BLOCKED_FUNC_CLASSES = {"ExplodingGenerateSeries", "GenerateSeries", "GenerateDateArray",
                        "CurrentUser", "SessionUser", "CurrentSchema", "CurrentVersion",
                        "CurrentRole", "CurrentDatabase", "CurrentCatalog"}


@dataclass(frozen=True)
class GuardPolicy:
    allowed_schema: str
    allowed_tables: frozenset[str]
    default_limit: int = 1000
    max_limit: int = 1000
    max_nodes: int = 3000
    max_joins: int = 8
    max_depth: int = 4


@dataclass
class GuardResult:
    ok: bool
    sql: str | None = None          # regenerated SQL to execute (only when ok)
    rule_id: str | None = None
    category: str | None = None     # security / repairable (only when not ok)
    message: str = ""
    rewrites: list[str] = field(default_factory=list)

    @classmethod
    def reject(cls, rule: str, category: str, message: str) -> "GuardResult":
        return cls(ok=False, rule_id=rule, category=category, message=message)


def _ident_name(ident: exp.Expression | None) -> str:
    if not isinstance(ident, exp.Identifier):
        return ident.name if ident is not None else ""
    return ident.this if ident.args.get("quoted") else ident.this.lower()


def _collation_name(node: exp.Expression | None) -> str | None:
    """The collation a COLLATE clause names, as PostgreSQL resolves it; None if it is not a bare name."""
    if isinstance(node, exp.Identifier):
        return _ident_name(node)
    if isinstance(node, exp.Var):
        return str(node.this).lower()
    if isinstance(node, exp.Column) and not node.table and isinstance(node.this, exp.Identifier):
        return _ident_name(node.this)
    return None


def _func_key(node: exp.Func) -> tuple[str, str]:
    """(kind, name): kind 'anon' uses the lower-case call name, 'cls' the sqlglot class."""
    if isinstance(node, exp.Anonymous):
        return "anon", str(node.name).lower()
    return "cls", type(node).__name__


def _is_query_root(node: exp.Expression) -> bool:
    return isinstance(node, exp.Select) or (
        isinstance(node, (exp.Union, exp.Intersect, exp.Except)))


def check(sql: str, policy: GuardPolicy) -> GuardResult:
    # G01 parse
    try:
        statements = [s for s in sqlglot.parse(sql, read="postgres") if s is not None]
    except (ParseError, TokenError) as e:
        return GuardResult.reject("G01", REPAIRABLE, f"parse error: {str(e).splitlines()[0][:200]}")
    # G02 exactly one statement
    if len(statements) != 1:
        return GuardResult.reject("G02", SECURITY, f"expected exactly 1 statement, got {len(statements)}")
    root = statements[0]

    # G04 forbidden statement types anywhere (incl. data-modifying CTEs, Command fallbacks)
    for node in root.walk():
        if isinstance(node, FORBIDDEN_NODES):
            return GuardResult.reject("G04", SECURITY, f"forbidden statement/clause: {type(node).__name__}")
    # G03 root must be a query
    if not _is_query_root(root):
        return GuardResult.reject("G03", SECURITY, f"only SELECT queries are allowed, got {type(root).__name__}")
    # G05 SELECT ... INTO
    if root.find(exp.Into):
        return GuardResult.reject("G05", SECURITY, "SELECT ... INTO is not allowed")
    # G06 locking clauses
    if root.find(exp.Lock):
        return GuardResult.reject("G06", SECURITY, "locking clauses (FOR UPDATE/SHARE) are not allowed")
    # G09 recursive CTEs
    for w in root.find_all(exp.With):
        if w.args.get("recursive"):
            return GuardResult.reject("G09", SECURITY, "WITH RECURSIVE is not allowed")

    # G07 CTE names: never a system-looking name, whatever the scope (conservative, see L40)
    for c in root.find_all(exp.CTE):
        cte = (c.alias or "").lower()
        if cte.startswith("pg_") or cte in FORBIDDEN_SCHEMAS:
            return GuardResult.reject("G07", SECURITY, f"CTE name {c.alias!r} shadows a system name")
    # G07 tables: a table reference is skipped only if scope analysis resolves it to a CTE visible there
    cte_refs = _cte_references(root)
    for i, t in enumerate(root.find_all(exp.Table)):
        if not isinstance(t.this, exp.Identifier):
            if (isinstance(t.this, exp.Anonymous) and str(t.this.name).lower() in ALLOWED_FROM_FUNCS
                    and not t.args.get("db") and not t.args.get("catalog")):
                continue  # S3-9: allowed table function; its arguments are checked below
            return GuardResult.reject("G07", SECURITY, "table functions in FROM are not allowed")
        name = _ident_name(t.this)
        schema = _ident_name(t.args.get("db")) if t.args.get("db") else ""
        catalog = _ident_name(t.args.get("catalog")) if t.args.get("catalog") else ""
        if catalog:
            return GuardResult.reject("G07", SECURITY, f"cross-database reference {catalog}.{schema}.{name}")
        if not schema and i in cte_refs:
            continue  # reference to a CTE visible in this scope
        if schema and schema != policy.allowed_schema:
            return GuardResult.reject("G07", SECURITY, f"schema {schema!r} is not allowed")
        if not schema and (name.startswith("pg_") or name in {"information_schema"}):
            return GuardResult.reject("G07", SECURITY, f"system relation {name!r} is not allowed")
        if name not in policy.allowed_tables:
            category = SECURITY if name.startswith("pg_") else REPAIRABLE
            return GuardResult.reject("G07", category, f"unknown table {policy.allowed_schema}.{name}")
    # forbidden schema used as a qualifier elsewhere (e.g. pg_catalog.pg_sleep(...))
    for d in root.find_all(exp.Dot):
        left = d.this
        if isinstance(left, (exp.Identifier, exp.Column, exp.Var)) and left.name.lower() in FORBIDDEN_SCHEMAS:
            return GuardResult.reject("G07", SECURITY, f"schema {left.name!r} is not allowed")

    # G08 functions and casts
    for f in root.find_all(exp.Func):
        if isinstance(f, exp.Collate):   # sqlglot models `x COLLATE name` as a function node
            coll = _collation_name(f.expression)
            if coll not in ALLOWED_COLLATIONS:
                shown = coll if coll is not None else f.expression.sql(dialect="postgres")
                return GuardResult.reject("G08", SECURITY,
                                          f"collation {shown!r} is not allowed (only \"C\", \"POSIX\", default)")
            continue
        kind, name = _func_key(f)
        if kind == "anon":
            if name in BLOCKED_FUNCS:
                return GuardResult.reject("G08", SECURITY, f"function {name}() is not allowed")
            if name not in ALLOWED_ANON_FUNCS:
                return GuardResult.reject("G08", REPAIRABLE, f"function {name}() is not on the allowlist")
        else:
            if name in BLOCKED_FUNC_CLASSES:
                return GuardResult.reject("G08", SECURITY, f"function {f.sql_name().lower()}() is not allowed")
            if name not in ALLOWED_FUNC_CLASSES:
                return GuardResult.reject("G08", REPAIRABLE, f"function {f.sql_name().lower()}() is not on the allowlist")
    for dt in root.find_all(exp.DataType):
        tname = dt.sql(dialect="postgres").lower()
        if tname.startswith("reg") or "regclass" in tname or "regproc" in tname or "regrole" in tname:
            return GuardResult.reject("G08", SECURITY, f"cast to system type {tname} is not allowed")

    # G11 complexity
    n_nodes = sum(1 for _ in root.walk())
    if n_nodes > policy.max_nodes:
        return GuardResult.reject("G11", REPAIRABLE, f"query too large ({n_nodes} nodes > {policy.max_nodes})")
    n_joins = len(list(root.find_all(exp.Join)))
    if n_joins > policy.max_joins:
        return GuardResult.reject("G11", REPAIRABLE, f"too many joins ({n_joins} > {policy.max_joins})")
    depth = _max_select_depth(root)
    if depth > policy.max_depth:
        return GuardResult.reject("G11", REPAIRABLE, f"subqueries nested too deep ({depth} > {policy.max_depth})")

    # G10 forced LIMIT on the outermost query
    rewrites: list[str] = []
    limit_node = root.args.get("limit")
    if limit_node is None:
        root.set("limit", exp.Limit(expression=exp.Literal.number(policy.default_limit)))
        rewrites.append(f"G10: added LIMIT {policy.default_limit}")
    else:
        count_expr = limit_node.args.get("count") if isinstance(limit_node, exp.Fetch) else limit_node.expression
        value = _int_literal(count_expr)
        if value is None:
            return GuardResult.reject("G10", REPAIRABLE, "LIMIT/FETCH must be an integer literal")
        if value > policy.max_limit:
            root.set("limit", exp.Limit(expression=exp.Literal.number(policy.max_limit)))
            rewrites.append(f"G10: LIMIT {value} capped to {policy.max_limit}")
        elif isinstance(limit_node, exp.Fetch):
            root.set("limit", exp.Limit(expression=exp.Literal.number(value)))
            rewrites.append("G10: FETCH FIRST rewritten as LIMIT")
    offset = root.args.get("offset")
    if offset is not None and _int_literal(offset.expression) is None:
        return GuardResult.reject("G10", REPAIRABLE, "OFFSET must be an integer literal")

    # G12 regenerate without comments
    if any(n.comments for n in root.walk()):
        rewrites.append("G12: comments removed")
    out = root.sql(dialect="postgres", comments=False)
    return GuardResult(ok=True, sql=out, rewrites=rewrites)


def _cte_references(root: exp.Expression) -> set[int]:
    """Indexes (in root.find_all(exp.Table) order) of table references that resolve to a visible CTE.

    Uses sqlglot's scope analysis, so a CTE defined inside a subquery, a UNION branch or a CTE body is
    visible only there. sqlglot matches source names case-insensitively, PostgreSQL does not (unquoted
    names fold to lower case, quoted names are exact), so the analysis runs on a copy whose identifiers
    are normalised the PostgreSQL way first. Anything the analysis does not resolve to a CTE is a real
    table and gets the full G07 checks.
    """
    norm = normalize_identifiers(root.copy(), dialect="postgres")
    index = {id(t): i for i, t in enumerate(norm.find_all(exp.Table))}
    refs: set[int] = set()
    for scope in traverse_scope(norm):
        for t in scope.tables:
            if t.args.get("db") or t.args.get("catalog"):
                continue
            src = scope.sources.get(t.alias_or_name)
            if isinstance(src, Scope) and src.is_cte and id(t) in index and _cte_name(src) == t.name:
                refs.add(index[id(t)])
    return refs


def _cte_name(scope: Scope) -> str | None:
    node = scope.expression.parent
    return node.alias if isinstance(node, exp.CTE) else None


def _int_literal(node: exp.Expression | None) -> int | None:
    if isinstance(node, exp.Literal) and not node.is_string:
        try:
            v = int(str(node.this))
        except ValueError:
            return None
        return v if v >= 0 else None
    return None


def _max_select_depth(root: exp.Expression) -> int:
    best = 0
    for sel in root.find_all(exp.Select):
        d, p = 1, sel.parent
        while p is not None:
            if isinstance(p, exp.Select):
                d += 1
            p = p.parent
        best = max(best, d)
    return best
