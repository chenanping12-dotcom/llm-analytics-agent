import json
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

from agent_app.database import seed_database
from agent_app.model import ScriptedModel
from agent_app.server import make_server


class HTTPBehaviorTests(unittest.TestCase):
    def test_real_http_boundary_and_invalid_input(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            seed_database(path / "orders.db")
            model = ScriptedModel([{"tool":"metric_query", "arguments":{"metric":"order_count"}}, {"final":"360笔"}])
            server = make_server(path / "orders.db", path / "checkpoints.db", 0, model)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            url = f"http://127.0.0.1:{server.server_address[1]}"
            try:
                with urllib.request.urlopen(url+"/health") as response:
                    self.assertEqual(json.load(response)["status"], "ok")
                body = json.dumps({"question":"订单数"}).encode()
                req = urllib.request.Request(url+"/api/ask", body, {"Content-Type":"application/json"})
                with urllib.request.urlopen(req) as response:
                    data = json.load(response)
                self.assertEqual(data["status"], "completed")
                self.assertEqual(data["trace"][0]["rows"], [{"value":360}])
                req = urllib.request.Request(url+"/api/ask", b"[]", {"Content-Type":"application/json"})
                with self.assertRaises(urllib.error.HTTPError) as error:
                    urllib.request.urlopen(req)
                self.assertEqual(error.exception.code, 400)
            finally:
                server.shutdown()
                thread.join()
                server.server_close()

if __name__ == "__main__":
    unittest.main()
