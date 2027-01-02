"""Account for compact MCP payloads offline without changing the benchmark scorer.

Input JSONL is either local proxy traces or pairs {params, result|error}. Never
export traces. The report only contains tool names, field names and counts.
"""

from argparse import ArgumentParser
from collections import Counter, defaultdict
import json
from pathlib import Path

from .tokens import compact, encoded


def cost(value):
    return encoded(compact(value))


def fields(data, wrap, bucket):
    """Marginal tokens in original key order, including the surrounding escapes."""
    prefix = {}
    previous = cost(wrap(prefix))
    for key, value in data.items():
        prefix[key] = value
        current = cost(wrap(prefix))
        bucket[key] += current - previous
        previous = current


def account(rows):
    by_tool = defaultdict(Counter)
    parts = defaultdict(Counter)
    for row in rows:
        params = row.get("request", row)["params"]
        reply = row.get("response", row)
        tool = params.get("name", "(protocol)")
        result = reply.get("result", reply.get("error"))
        error = "error" in reply or result.get("isError")
        counts = by_tool[tool]
        counts["calls"] += 1
        counts["params"] += cost(params)
        counts["total"] += cost(params) + cost(result)
        if error:
            counts["error_calls"] += 1
            counts["errors"] += cost(result)
            continue
        counts["results"] += cost(result)
        content = result.get("content", [])
        structured = result.get("structuredContent", {})
        base = {k: v for k, v in result.items() if k not in {"content", "structuredContent"}}
        body = dict(base, content=content)
        counts["envelope"] += cost(base)
        counts["content"] += cost(body) - cost(base)
        counts["structured"] += cost(result) - cost(body)
        if isinstance(structured, dict):
            fields(
                structured,
                lambda d, result=result: dict(result, structuredContent=d),
                parts[tool + ".data"],
            )
        for index, block in enumerate(content):
            if block.get("type") != "text":
                continue
            try:
                short = json.loads(block["text"])
            except ValueError:
                continue
            if not isinstance(short, dict) or not isinstance(structured, dict):
                continue
            if compact(short) != block["text"]:
                continue

            def with_text(data, content=content, index=index, block=block, result=result):
                blocks = list(content)
                blocks[index] = dict(block, text=compact(data))
                return dict(result, content=blocks)

            fields(short, with_text, parts[tool + ".text"])
            rest = {k: v for k, v in short.items() if k not in structured or structured[k] != v}
            counts["shared_text_estimate"] += cost(result) - cost(with_text(rest))
    total = sum(by_tool.values(), Counter())
    assert total["params"] + total["results"] + total["errors"] == total["total"]
    assert total["envelope"] + total["content"] + total["structured"] == total["results"]
    return dict(total=total, tools=by_tool, marginal=parts)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("trace", type=Path)
    with parser.parse_args().trace.open(encoding="utf-8") as stream:
        print(json.dumps(account(json.loads(line) for line in stream), indent=2))
