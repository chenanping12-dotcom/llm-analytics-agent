from copy import deepcopy
from contextlib import closing
import re
import sqlite3
import time
from pathlib import Path
from threading import RLock
from typing import Literal
from datetime import date

from pydantic import BaseModel, ConfigDict, Field, ValidationError


class MetricArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    metric: Literal["order_count", "revenue_yuan", "average_yuan", "cancelled_ratio"]
    group_by: Literal["shop", "category", "status"] | None = None
    shop: Literal["一食堂", "二食堂", "咖啡屋"] | None = None
    category: Literal["正餐", "饮品", "甜品"] | None = None
    start_date: date | None = None
    end_date: date | None = None
    decimals: int | None = Field(default=None, ge=0, le=6, strict=True)
    sort: Literal["key_asc", "value_desc"] = "key_asc"


def normalize_scope(request: MetricArguments, question: str):
    """Apply explicit business qualifiers; keep every correction in the trace."""
    original = request.model_dump(mode="json")
    values = dict(original)
    shops = [name for name in ("一食堂", "二食堂", "咖啡屋") if name in question]
    categories = [name for name in ("正餐", "饮品", "甜品") if name in question]
    shop_group = any(term in question for term in ("各商家", "各家", "每家", "按商家", "商家分别", "商家营收排名"))
    category_group = any(term in question for term in ("各商品类别", "各类别", "按类别", "按商品类别", "各品类"))
    status_group = any(term in question for term in ("各订单状态", "各状态", "按状态"))
    if len(shops) > 1 or len(categories) > 1:
        raise ValueError("多个指定商家/类别比较请使用 sql_query；指标工具支持单维度筛选。")
    values["shop"] = shops[0] if len(shops) == 1 else None
    values["category"] = categories[0] if len(categories) == 1 else None
    values["group_by"] = "shop" if shop_group else "category" if category_group else "status" if status_group else None
    month = re.search(r"(20\d{2})\s*年\s*(\d{1,2})\s*月", question)
    if month:
        year, number = map(int, month.groups())
        if not 1 <= number <= 12:
            raise ValueError("月份必须在1至12之间")
        values["start_date"] = f"{year:04d}-{number:02d}-01"
        values["end_date"] = f"{year + (number == 12):04d}-{number % 12 + 1:02d}-01"
    elif not any(term in question for term in ("日", "日期", "期间", "范围")):
        values["start_date"] = values["end_date"] = None
    rounding = re.search(r"保留\s*(\d+)\s*位小数", question)
    if rounding:
        values["decimals"] = int(rounding.group(1))
    elif "整数" in question:
        values["decimals"] = 0
    if any(term in question for term in ("从高到低", "从多到少", "降序", "排名")):
        values["sort"] = "value_desc"
    elif any(term in question for term in ("升序", "从低到高")):
        values["sort"] = "key_asc"
    corrected = MetricArguments.model_validate(values)
    changes = [{"field":key, "model_value":original[key], "executed_value":value,
                "reason":"用户问题中的明确业务限定"} for key, value in corrected.model_dump(mode="json").items() if original[key] != value]
    return corrected, changes

TOOL_SCHEMAS = [
    {"type": "function", "function": {"name": "metric_query", "description": "受约束的订单指标查询，工具生成参数化 SQL", "parameters": MetricArguments.model_json_schema()}},
    {"type": "function", "function": {"name": "list_tables", "description": "列出允许查询的数据表", "parameters": {"type": "object", "properties": {}, "additionalProperties": False}}},
    {"type": "function", "function": {"name": "describe_table", "description": "查看 orders 表字段和类型", "parameters": {"type": "object", "properties": {"table": {"type": "string", "enum": ["orders"]}}, "required": ["table"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "sql_query", "description": "执行只读 SQLite SELECT。营收只计 completed，金额分转元除100.0。", "parameters": {"type": "object", "properties": {"sql": {"type": "string"}}, "required": ["sql"], "additionalProperties": False}}},
]


def validate_query_intent(question: str, sql: str) -> list[str]:
    """Reject common silent scope/unit mistakes before a read-only query runs."""
    q = question.lower()
    query = re.sub(r"\s+", " ", sql.lower()).strip()
    issues = []
    revenue = any(term in question for term in ("营收", "销售额", "销售金额", "总金额", "客单价"))
    ratio = any(term in question for term in ("比例", "占比", "百分比", "率"))
    asks_yuan = "元" in question
    month = re.search(r"(20\d{2})\s*年\s*(\d{1,2})\s*月", question)
    asks_shop = any(term in question for term in ("商家", "商户", "店铺", "食堂", "咖啡屋"))
    asks_category = any(term in question for term in ("商品类别", "品类", "类别"))
    asks_time = bool(month) or any(term in question for term in ("日期", "期间", "时间范围", "哪天", "每天", "每月", "年度"))
    aggregate = "avg" if "客单价" in question or "平均" in question else "sum"
    conversion = rf"{aggregate}\s*\(\s*total_cents\s*\)\s*/\s*100(?:\.0)?\b|{aggregate}\s*\(\s*total_cents\s*/\s*100(?:\.0)?\s*\)"
    if revenue and asks_yuan and not re.search(conversion, query):
        issues.append(f"金额字段单位为分；用户要求元时必须使用 {aggregate.upper()}(total_cents)/100.0。")
    rounding = re.search(r"保留\s*(\d+)\s*位小数", question)
    if rounding and not re.search(rf"round\s*\(.*?,\s*{rounding.group(1)}\s*\)", query):
        issues.append(f"用户要求保留 {rounding.group(1)} 位小数，使用 ROUND(表达式,{rounding.group(1)})。")
    if revenue and not re.search(r"status\s*=\s*'completed'", query):
        issues.append("营收口径仅统计 status='completed'。")
    for column, requested in (("order_date", asks_time), ("shop", asks_shop), ("category", asks_category)):
        if not requested and re.search(rf"\b{column}\b", query):
            issues.append(f"用户未要求该维度，禁止额外引用或过滤 {column}。")
    if month:
        year, number = map(int, month.groups())
        start = f"{year:04d}-{number:02d}-01"
        following = f"{year + (number == 12):04d}-{(number % 12) + 1:02d}-01"
        normalized = query.replace('"', "'")
        if not (re.search(rf"order_date\s*>=\s*'{start}'", normalized)
                and re.search(rf"order_date\s*<\s*'{following}'", normalized)):
            issues.append(f"月份筛选必须使用 order_date >= '{start}' AND order_date < '{following}'。")
    if ratio and any(term in question for term in ("0到1", "小数", "比例")):
        if re.search(r"(?:\*|\bmultiplied\s+by\s+)\s*100\b", query):
            issues.append("用户要求 0 到 1 的比例，不能乘以 100。")
    if "group by shop" in query and not asks_shop:
        issues.append("不得按用户未要求的商家分组。")
    if "group by category" in query and not asks_category:
        issues.append("不得按用户未要求的类别分组。")
    return issues


class ToolRegistry:
    def __init__(self, database: Path, max_rows: int = 100, cache: bool = True):
        self.database = Path(database).resolve()
        self.max_rows = max_rows
        self.use_cache = cache
        self.cache = {}
        self.db_executions = 0
        self.lock = RLock()
        self.version = None

    @staticmethod
    def _authorize(action, arg1, arg2, db, trigger):
        if action == sqlite3.SQLITE_SELECT:
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_READ and arg1 == "orders":
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_FUNCTION and (arg2 or "").lower() in {
            "abs", "avg", "sum", "count", "min", "max", "round", "coalesce", "strftime", "date", "substr", "ifnull", "nullif", "like"
        }:
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    def _query(self, sql, params=()):
        if not isinstance(sql, str) or not sql.strip() or len(sql) > 12000:
            raise ValueError("sql must be a non-empty string under 12000 chars")
        if not re.match(r"^\s*(SELECT|WITH)\b", sql, re.IGNORECASE):
            raise ValueError("Only a single SELECT query is allowed")
        with self.lock:
            stat = self.database.stat()
            version = (stat.st_mtime_ns, stat.st_size)
            if version != self.version:
                self.cache.clear()
                self.version = version
            key = (sql.strip(), tuple(params))
            if self.use_cache and key in self.cache:
                return {**deepcopy(self.cache[key]), "cache_hit": True}
            # Read-only URI + SQLite authorizer enforce policy at execution, including WITH.
            with closing(sqlite3.connect(self.database.as_uri() + "?mode=ro", uri=True)) as conn:
                conn.row_factory = sqlite3.Row
                conn.execute("PRAGMA query_only=ON")
                conn.set_authorizer(self._authorize)
                ticks = 0

                def progress():
                    nonlocal ticks
                    ticks += 1
                    return int(ticks > 100)

                conn.set_progress_handler(progress, 1000)
                self.db_executions += 1
                cursor = conn.execute(sql, params)
                columns = [col[0] for col in cursor.description]
                if len(set(columns)) != len(columns):
                    raise ValueError("Use unique aliases for result columns")
                rows = cursor.fetchmany(self.max_rows + 1)
                result = {"ok": True, "columns": columns, "rows": [dict(row) for row in rows[:self.max_rows]],
                          "truncated": len(rows) > self.max_rows, "sql": sql, "parameters": list(params), "cache_hit": False}
            if self.use_cache:
                self.cache[key] = deepcopy(result)
            return result

    def _metric(self, arguments, question):
        request = MetricArguments.model_validate(arguments)
        corrections = []
        if question:
            request, corrections = normalize_scope(request, question)
        if question:
            if request.shop and request.shop not in question:
                raise ValueError("商家筛选必须由用户明确指定")
            if request.category and request.category not in question:
                raise ValueError("类别筛选必须由用户明确指定")
            if request.start_date or request.end_date:
                if not any(word in question for word in ("月", "日", "日期", "期间", "范围")):
                    raise ValueError("用户未要求日期，不要附加日期参数")
        if bool(request.start_date) != bool(request.end_date):
            raise ValueError("日期范围必须同时提供 start_date 与 end_date（不含结束日期）")
        if request.start_date and request.start_date >= request.end_date:
            raise ValueError("start_date 必须小于 end_date")
        expressions = {
            "order_count": "COUNT(*)", "revenue_yuan": "COALESCE(SUM(total_cents),0)/100.0",
            "average_yuan": "AVG(total_cents)/100.0",
            "cancelled_ratio": "SUM(CASE WHEN status='cancelled' THEN 1.0 ELSE 0 END)/NULLIF(COUNT(*),0)",
        }
        expression = expressions[request.metric]
        if request.decimals is not None:
            expression = f"ROUND({expression},{request.decimals})"
        columns = (request.group_by + "," if request.group_by else "") + expression + " AS value"
        conditions, params = [], []
        if request.metric in ("revenue_yuan", "average_yuan"):
            conditions.append("status=?")
            params.append("completed")
        for field in ("shop", "category"):
            value = getattr(request, field)
            if value:
                conditions.append(field + "=?")
                params.append(value)
        if request.start_date:
            conditions.extend(["order_date>=?", "order_date<?"])
            params.extend([str(request.start_date), str(request.end_date)])
        sql = "SELECT " + columns + " FROM orders"
        if conditions:
            sql += " WHERE " + " AND ".join(conditions)
        if request.group_by:
            sql += " GROUP BY " + request.group_by
            sql += " ORDER BY value DESC" if request.sort == "value_desc" else " ORDER BY " + request.group_by
        return {**self._query(sql, params), "metric": request.metric,
                "unit": "yuan" if request.metric.endswith("yuan") else "ratio" if request.metric.endswith("ratio") else "orders",
                "normalized_arguments":request.model_dump(mode="json"), "corrections":corrections}

    def execute(self, name: str, arguments: dict, question: str | None = None) -> dict:
        started = time.perf_counter()
        try:
            if not isinstance(arguments, dict):
                raise ValueError("arguments must be an object")
            if name == "metric_query":
                result = self._metric(arguments, question)
            elif name == "list_tables" and arguments == {}:
                result = {"ok": True, "tables": ["orders"]}
            elif name == "describe_table" and arguments == {"table": "orders"}:
                with closing(sqlite3.connect(self.database.as_uri() + "?mode=ro", uri=True)) as conn:
                    fields = conn.execute("PRAGMA table_info(orders)").fetchall()
                result = {"ok": True, "columns": [{"name": row[1], "type": row[2]} for row in fields]}
            elif name == "sql_query" and set(arguments) == {"sql"}:
                if not isinstance(arguments["sql"], str):
                    raise ValueError("sql must be a string")
                if question is not None:
                    issues = validate_query_intent(question, arguments["sql"])
                    if issues:
                        raise ValueError("Query does not match user intent: " + " ".join(issues))
                result = self._query(arguments["sql"])
            else:
                raise ValueError(f"Unknown tool or invalid arguments: {name}")
        except (ValueError, ValidationError, sqlite3.Error, OSError) as exc:
            result = {"ok": False, "error": str(exc), "retry_hint": "核对真实字段、只读 SQL 和参数，修正后重试；不要编造结果。"}
        return {**result, "latency_ms": round((time.perf_counter() - started) * 1000, 3)}
