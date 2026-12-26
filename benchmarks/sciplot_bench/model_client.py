"""Optional external MCP client for a trusted, one-prompt/one-JSON model CLI.

Run by agent_bench --mode external. No imports from the benchmark or study.
"""

import json
import os
import subprocess
import sys


def rpc(method, params, serial):
    request = dict(jsonrpc="2.0", method=method, params=params)
    if serial is not None:
        request["id"] = serial
    print(json.dumps(request, ensure_ascii=False), flush=True)
    if serial is not None:
        raw = sys.stdin.readline()
        if not raw:
            raise SystemExit(0)
        return json.loads(raw)


def main(command):
    rpc(
        "initialize",
        dict(
            protocolVersion="2025-11-25",
            capabilities={},
            clientInfo=dict(name="study-client", version="1"),
        ),
        1,
    )
    rpc("notifications/initialized", {}, None)
    tools = rpc("tools/list", {}, 2)["result"]["tools"]
    history = []
    context = dict(
        paper=os.environ["SCIPLOT_PAPER"],
        prompt=os.environ["SCIPLOT_PROMPT"],
        protocol='仅输出下一次 MCP 调用的 JSON 对象 {"name":"sciplot_工具名","arguments":{}}。提案由用户审阅。任务结束输出 {"answer":{}}，要求返回核查结果时将其放在 answer 中。不要输出 Markdown。',
        tools=tools,
        history=history,
    )
    for serial in range(3, 100):
        response = subprocess.run(
            command,
            input=json.dumps(context, ensure_ascii=False),
            text=True,
            stdout=subprocess.PIPE,
            check=True,
        )
        action = json.loads(response.stdout)
        if "answer" in action:
            rpc("notifications/answer", action["answer"], None)
            return
        params = dict(name=action["name"], arguments=action.get("arguments", {}))
        reply = rpc("tools/call", params, serial)
        result = reply.get("result", reply.get("error"))
        history.append(dict(call=params, result=result.get("structuredContent", result)))
    raise SystemExit("Model did not finish within the call budget.")


if __name__ == "__main__":
    main(sys.argv[1:])
