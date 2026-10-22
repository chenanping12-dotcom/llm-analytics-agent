import hashlib
import json
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    runner = unittest.TextTestRunner(verbosity=1)
    suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"))
    tests = runner.run(suite)
    if not tests.wasSuccessful():
        raise SystemExit(1)
    url = "http://127.0.0.1:8093"
    with urllib.request.urlopen(url + "/health") as response:
        health = json.load(response)
    responses = []
    for _ in range(2):
        body = json.dumps({"question":"2026年9月饮品类别已完成订单营收是多少元？"}, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(url + "/api/ask", body, {"Content-Type":"application/json"})
        with urllib.request.urlopen(request, timeout=120) as response:
            result = json.load(response)
        assert result["status"] == "completed", result
        evidence = next(item for item in reversed(result["trace"]) if item["ok"] and "rows" in item)
        assert str(evidence["rows"][0]["value"]).rstrip("0").rstrip(".") in result["answer"], result
        responses.append(result)
    assert responses[-1]["db_executions"] == 0
    report = {"test_count":tests.testsRun, "tests_passed":tests.wasSuccessful(),
              "health":health, "http_requests":responses,
              "source_sha256":{path.name:hashlib.sha256(path.read_bytes()).hexdigest() for path in (ROOT/"agent_app").glob("*.py")}}
    (ROOT / "reports/delivery_verification.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"tests":tests.testsRun,"passed":tests.wasSuccessful(),
                      "first_answer":responses[0]["answer"], "cached_db_executions":responses[-1]["db_executions"]}, ensure_ascii=False))

if __name__ == "__main__":
    main()
