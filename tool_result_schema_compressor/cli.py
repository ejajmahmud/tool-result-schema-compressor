"""CLI entrypoint for tool-result-schema-compressor."""
import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from .core import CompressionError, CompressionPolicy, compress_tool_result


def _demo_payload() -> Dict[str, Any]:
    trace = (
        "Traceback (most recent call last):\n"
        '  File "app/calc.py", line 12, in recurse\n'
        "    return recurse(n - 1)\n"
        '  File "app/calc.py", line 12, in recurse\n'
        "    return recurse(n - 1)\n"
        '  File "app/calc.py", line 12, in recurse\n'
        "    return recurse(n - 1)\n"
        '  File "app/calc.py", line 12, in recurse\n'
        "    return recurse(n - 1)\n"
        "RecursionError: maximum recursion depth exceeded"
    )
    rows = [
        {"user_id": f"u-{i}", "plan": "pro", "region": "us-east1", "error": None, "metadata": {}}
        for i in range(1, 7)
    ]
    return {"status": "partial", "records": rows, "last_traceback": trace, "warnings": []}


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="tool-result-schema-compressor",
        description="Compress bloated JSON tool results via columnar folding, null pruning, and traceback dedup.",
    )
    parser.add_argument("--demo", action="store_true", help="Run built-in tool result compression demo")
    parser.add_argument("--input", type=str, help="Path to JSON tool response file")
    parser.add_argument("--min-rows", type=int, default=3, help="Minimum array length to fold into table")
    args = parser.parse_args(argv)

    try:
        policy = CompressionPolicy(min_table_rows=args.min_rows)
        if args.demo:
            rep = compress_tool_result(_demo_payload(), policy=policy)
            print(json.dumps({"demo": True, "report": rep.to_dict()}, indent=2))
            return 0

        if not args.input:
            parser.error("Provide --input <tool_result.json> or --demo")

        payload = json.loads(Path(args.input).read_text(encoding="utf-8"))
        rep = compress_tool_result(payload, policy=policy)
    except (OSError, ValueError, json.JSONDecodeError, CompressionError) as exc:
        print(json.dumps({"error": str(exc)}, indent=2), file=sys.stderr)
        return 1

    print(json.dumps(rep.to_dict(), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
