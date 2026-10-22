import argparse
import json
from pathlib import Path

from .database import seed_database
from .evaluation import evaluate, benchmark_cache
from .model import ChatModel, BASELINE_PROMPT, SYSTEM_PROMPT
from .workflow import AnalyticsAgent


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", default="storage/orders.db")
    parser.add_argument("--checkpoint", default="storage/checkpoints.db")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("seed")
    ask = sub.add_parser("ask")
    ask.add_argument("question")
    ask.add_argument("--pause", action="store_true")
    ask.add_argument("--out")
    resume = sub.add_parser("resume")
    resume.add_argument("thread")
    test = sub.add_parser("evaluate")
    test.add_argument("--out", default="reports/model_evaluation.json")
    test.add_argument("--questions", default="data/eval_questions.json")
    test.add_argument("--baseline", action="store_true")
    sub.add_parser("benchmark")
    serve = sub.add_parser("serve")
    serve.add_argument("--port", type=int, default=8093)
    args = parser.parse_args()
    if args.command == "seed":
        result = seed_database(Path(args.database))
    elif args.command == "benchmark":
        result = benchmark_cache(args.database)
        Path("reports").mkdir(exist_ok=True)
        Path("reports/cache_benchmark.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    elif args.command == "evaluate":
        result = evaluate(args.database, args.checkpoint, args.questions,
                          ChatModel(prompt=BASELINE_PROMPT if args.baseline else SYSTEM_PROMPT), args.out)
    elif args.command == "serve":
        from .server import serve
        serve(args.database, args.checkpoint, args.port)
        return
    else:
        with AnalyticsAgent(args.database, args.checkpoint, ChatModel()) as agent:
            result = agent.resume(args.thread) if args.command == "resume" else agent.run(args.question, pause_after_tool=args.pause)
        if args.command == "ask" and args.out:
            Path(args.out).parent.mkdir(parents=True, exist_ok=True)
            Path(args.out).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))

if __name__ == "__main__":
    main()
