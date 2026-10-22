import tempfile
import unittest
from pathlib import Path

from agent_app.database import seed_database
from agent_app.tools import ToolRegistry, validate_query_intent
from agent_app.workflow import AnalyticsAgent, ground_answer
from agent_app.model import ScriptedModel


class AgentBehaviorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.db = self.root / "orders.db"
        seed_database(self.db)

    def tearDown(self):
        self.temp.cleanup()

    def test_read_only_policy_and_result_limit(self):
        tools = ToolRegistry(self.db, max_rows=3)
        for sql in ["DELETE FROM orders", "PRAGMA table_info(orders)",
                    "SELECT * FROM sqlite_master", "SELECT load_extension('abc')",
                    "WITH x AS (SELECT 1) DELETE FROM orders"]:
            self.assertFalse(tools.execute("sql_query", {"sql": sql})["ok"], sql)
        result = tools.execute("sql_query", {"sql": "SELECT * FROM orders"})
        self.assertEqual(len(result["rows"]), 3)
        self.assertTrue(result["truncated"])
        self.assertEqual(tools.execute("sql_query", {"sql": "SELECT COUNT(*) AS n FROM orders"})["rows"], [{"n": 360}])

    def test_error_feedback_and_tool_loop(self):
        model = ScriptedModel([
            {"tool": "sql_query", "arguments": {"sql": "SELECT SUM(bad_column) AS revenue FROM orders"}},
            {"tool": "sql_query", "arguments": {"sql": "SELECT SUM(total_cents) AS revenue FROM orders"}},
            {"final": "已根据查询结果完成统计。"},
        ])
        with AnalyticsAgent(self.db, self.root / "checkpoints.db", model) as agent:
            result = agent.run("统计金额", "repair-test")
        self.assertEqual(result["status"], "completed")
        self.assertEqual([t["ok"] for t in result["trace"]], [False, True])
        self.assertIn("bad_column", model.received[1][-1]["content"])

    def test_checkpoint_resume_does_not_replay_completed_tool(self):
        checkpoint = self.root / "checkpoint.db"
        query = {"tool": "sql_query", "arguments": {"sql": "SELECT COUNT(*) AS n FROM orders"}}
        with AnalyticsAgent(self.db, checkpoint, ScriptedModel([query])) as agent:
            paused = agent.run("订单数", "persist", pause_after_tool=True)
            self.assertEqual(paused["status"], "paused")
        with AnalyticsAgent(self.db, checkpoint, ScriptedModel([{"final": "共 360 笔。"}])) as agent:
            done = agent.resume("persist")
            self.assertEqual(agent.tools.db_executions, 0)
        self.assertEqual(done["status"], "completed")
        self.assertEqual(len(done["trace"]), 1)

    def test_cached_queries_avoid_db_execution(self):
        tools = ToolRegistry(self.db)
        query = {"sql": "SELECT COUNT(*) AS n FROM orders"}
        one = tools.execute("sql_query", query)
        two = tools.execute("sql_query", query)
        self.assertEqual(one["rows"], two["rows"])
        self.assertTrue(two["cache_hit"])
        self.assertEqual(tools.db_executions, 1)

    def test_step_budget_stops_repeated_tool_requests(self):
        action = {"tool": "list_tables", "arguments": {}}
        with AnalyticsAgent(self.db, self.root / "budget.db", ScriptedModel([action] * 10), max_calls=3) as agent:
            result = agent.run("反复查询", "budget")
        self.assertEqual(result["status"], "budget_exhausted")
        self.assertEqual(result["model_calls"], 3)

    def test_unknown_tool_and_invalid_arguments_are_observations(self):
        tools = ToolRegistry(self.db)
        self.assertFalse(tools.execute("execute_shell", {"cmd": "x"})["ok"])
        self.assertFalse(tools.execute("sql_query", {"sql": 123})["ok"])

    def test_semantic_guard_rejects_unrequested_scope_and_wrong_units(self):
        question = "所有已完成订单的总营收是多少元？"
        bad_queries = [
            "SELECT SUM(total_cents) AS revenue FROM orders WHERE status='completed'",
            "SELECT SUM(total_cents)/100.0 AS revenue FROM orders WHERE status='completed' AND order_date >= '2026-07-01'",
            "SELECT SUM(total_cents)/100.0 AS revenue FROM orders WHERE status='completed' AND shop='一食堂'",
        ]
        for sql in bad_queries:
            self.assertTrue(validate_query_intent(question, sql), sql)
        self.assertEqual(validate_query_intent(question,
            "SELECT SUM(total_cents)/100.0 AS revenue FROM orders WHERE status='completed'"), [])

    def test_semantic_guard_enforces_month_boundary(self):
        question = "2026年8月已完成订单的营收是多少元？"
        bad = "SELECT SUM(total_cents)/100.0 AS revenue FROM orders WHERE status='completed' AND order_date BETWEEN '2026-08-01' AND '2026-08-31'"
        good = "SELECT SUM(total_cents)/100.0 AS revenue FROM orders WHERE status='completed' AND order_date >= '2026-08-01' AND order_date < '2026-09-01'"
        self.assertTrue(validate_query_intent(question, bad))
        self.assertEqual(validate_query_intent(question, good), [])

    def test_semantic_guard_handles_average_in_yuan(self):
        question = "咖啡屋已完成订单的平均客单价是多少元？保留2位小数。"
        good = "SELECT ROUND(AVG(total_cents)/100.0,2) AS average FROM orders WHERE shop='咖啡屋' AND status='completed'"
        self.assertEqual(validate_query_intent(question, good), [])

    def test_metric_tool_generates_parameterized_sql_and_yuan(self):
        tools = ToolRegistry(self.db)
        query = {"metric":"revenue_yuan", "shop":"咖啡屋", "start_date":"2026-08-01", "end_date":"2026-09-01"}
        result = tools.execute("metric_query", query, "2026年8月咖啡屋营收")
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["unit"], "yuan")
        self.assertEqual(result["parameters"], ["completed", "咖啡屋", "2026-08-01", "2026-09-01"])
        self.assertNotIn("咖啡屋", result["sql"])
        corrected = tools.execute("metric_query", {"metric":"revenue_yuan", "shop":"一食堂"}, "总营收")
        self.assertEqual(corrected["parameters"], ["completed"])
        self.assertTrue(corrected["corrections"])
        self.assertFalse(tools.execute("metric_query", {"metric":"execute_shell"})["ok"])

    def test_scope_normalization_records_precision_filter_and_sort(self):
        tools = ToolRegistry(self.db)
        average = tools.execute("metric_query", {"metric":"average_yuan", "group_by":"shop"}, "二食堂已完成订单平均客单价，单位元，保留2位小数。")
        self.assertEqual(average["columns"], ["value"])
        self.assertEqual(average["normalized_arguments"]["decimals"], 2)
        self.assertEqual(average["parameters"], ["completed", "二食堂"])
        ranked = tools.execute("metric_query", {"metric":"order_count", "sort":"key_asc"}, "按商家分别统计全部订单数量，按数量从多到少排序。")
        self.assertEqual(ranked["rows"][0]["shop"], "二食堂")
        self.assertTrue(ranked["corrections"])

    def test_generic_or_invented_summary_falls_back_to_actual_rows(self):
        evidence = [{"ok":True, "rows":[{"value":360}], "unit":"orders"}]
        for draft in ["简短中文说明", "共有123456笔"]:
            answer, validation = ground_answer(draft, evidence)
            self.assertIn("360", answer)
            self.assertEqual(validation, "structured_result_fallback")
        self.assertEqual(ground_answer("共有360笔", evidence), ("共有360笔", "numeric_values_checked"))

if __name__ == "__main__":
    unittest.main()
