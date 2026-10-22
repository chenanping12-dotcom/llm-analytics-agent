"""Compare executed results, not strings or self-reported model grades."""
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import importlib.metadata
import json
import platform
import sqlite3
import statistics
import time
from pathlib import Path
from uuid import uuid4

from .tools import ToolRegistry
from .workflow import AnalyticsAgent
from .model import SYSTEM_PROMPT


def same_values(actual, expected):
    if len(actual) != len(expected):
        return False
    for left, right in zip(actual, expected):
        left = list(left.values())
        if len(left) != len(right):
            return False
        for a, b in zip(left, right):
            if isinstance(a, (float, int)) and isinstance(b, (float, int)):
                if abs(a - b) > 0.001:
                    return False
            elif a != b:
                return False
    return True


def evaluate(database, checkpoint, questions, model, output):
    question_bytes = Path(questions).read_bytes()
    cases = json.loads(question_bytes)
    results = []
    with AnalyticsAgent(database, checkpoint, model) as agent:
        for case in cases:
            start = time.perf_counter()
            result = agent.run(case["question"], "eval-" + case["id"] + "-" + str(uuid4()))
            with closing(sqlite3.connect(database)) as conn:
                expected = [list(row) for row in conn.execute(case["reference_sql"]).fetchall()]
            successful = [event for event in result["trace"] if event["tool"] in ("sql_query", "metric_query") and event["ok"]]
            actual = successful[-1]["rows"] if successful else []
            passed = result["status"] == "completed" and bool(successful) and same_values(actual, expected)
            item = {**case, "passed": passed, "expected_values": expected, "actual_rows": actual,
                    "elapsed_seconds": round(time.perf_counter()-start, 3), "run": result}
            results.append(item)
            print(f"{case['id']}: {'PASS' if passed else 'FAIL'} {item['elapsed_seconds']}s", flush=True)
    report = {"generated_at": datetime.now(timezone.utc).isoformat(), "model": model.name,
              "python": platform.python_version(), "platform": platform.platform(),
              "packages": {p: importlib.metadata.version(p) for p in ['langgraph','langgraph-checkpoint-sqlite']},
              "seed": 20261014, "dataset_sha256": hashlib.sha256(question_bytes).hexdigest(),
              "database_sha256": hashlib.sha256(Path(database).read_bytes()).hexdigest(),
              "evaluation_type": "real_llm_execution_result_match", "synthetic_orders": 360,
              "system_prompt": getattr(model, "prompt", SYSTEM_PROMPT),
              "source_sha256": {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in Path(__file__).parent.glob('*.py')},
              "model_revision": "Qwen/Qwen2.5-1.5B-Instruct-GGUF@91cad51170dc346986eccefdc2dd33a9da36ead9, Q4_K_M, llama.cpp b11429",
              "questions": len(cases), "passed": sum(case['passed'] for case in results),
              "execution_result_match_rate": sum(case['passed'] for case in results)/len(cases),
              "median_latency_seconds": statistics.median(case['elapsed_seconds'] for case in results),
              "dataset": str(questions),
              "note": "Authored small synthetic corpus. Checks SQL result values/order, not unrestricted natural-language accuracy or production performance. Development and holdout results must be reported separately.",
              "cases": results}
    Path(output).parent.mkdir(parents=True, exist_ok=True)
    Path(output).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return {key: value for key, value in report.items() if key != "cases"}


def benchmark_cache(database, repeats=100):
    sql = {"sql": "SELECT shop,SUM(total_cents)/100.0 AS revenue FROM orders WHERE status='completed' GROUP BY shop ORDER BY revenue DESC"}
    metrics = {}
    for enabled in [False, True]:
        tools = ToolRegistry(database, cache=enabled)
        started = time.perf_counter()
        results = [tools.execute("sql_query", sql) for _ in range(repeats)]
        metrics["cached" if enabled else "baseline"] = {
            "requests": repeats, "db_executions": tools.db_executions,
            "elapsed_ms": round((time.perf_counter()-started)*1000, 3),
            "result_identical": all(result['rows'] == results[0]['rows'] for result in results),
        }
    metrics["db_execution_reduction"] = 1-metrics['cached']['db_executions']/metrics['baseline']['db_executions']
    metrics["scope"] = "Same SQL repeated on unchanged synthetic database. Tool-only benchmark; no LLM token savings claim."
    return metrics
