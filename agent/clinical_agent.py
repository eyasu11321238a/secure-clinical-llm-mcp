"""
Connects a local open-weight LLM (via Ollama) to the clinical MCP
server as a proper MCP client, letting the model answer natural-
language clinical questions by calling scoped tools.

This is step 4 of the project: "development of LLM tools to enable
secure access to local data for language models, e.g., via MCP."

Requires:
    - Ollama running locally (https://ollama.com) with a model pulled,
      e.g.: `ollama pull llama3.2`
    - The clinical database already built (see pipeline/ingest.py)

Usage:
    python agent/clinical_agent.py "How many conditions does patient <id> have?"
    python agent/clinical_agent.py                # interactive mode
"""
import asyncio
import json
import sys
from pathlib import Path

import ollama
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

MODEL = "llama3.2:3b"
SERVER_SCRIPT = Path(__file__).parent.parent / "mcp_server" / "server.py"

SYSTEM_PROMPT = (
    "You are a clinical data assistant. You can only access patient data "
    "through the tools provided — you have no other knowledge of any "
    "specific patient. If you are unsure what fields or filter values "
    "(e.g. exact condition or observation names) are available, call "
    "describe_schema first to see the real vocabulary of this dataset "
    "rather than guessing a keyword. Always use search_patients first if "
    "you don't already have a patient_id. Be precise and only state what "
    "the tool results actually show; do not guess or fill in missing "
    "data. If a tool call returns an error, that means your arguments "
    "were invalid — it does NOT mean no data exists. Fix your arguments "
    "(e.g. use exactly 'M' or 'F' for gender, and only pass a number for "
    "limit, never null) and try again. Never conclude data is absent "
    "because of a tool error."
)


def mcp_tool_to_ollama_tool(mcp_tool) -> dict:
    """Convert an MCP tool definition into the JSON-schema tool format
    Ollama's function-calling API expects."""
    return {
        "type": "function",
        "function": {
            "name": mcp_tool.name,
            "description": mcp_tool.description or "",
            "parameters": mcp_tool.inputSchema,
        },
    }


async def run_agent(question: str, max_turns: int = 6) -> dict:
    """Runs the agent and returns a structured trace:
    {"answer": str, "tool_calls": [{"name":..., "args":..., "error": bool}], "turns": int, "elapsed_seconds": float}
    This trace is what the evaluation benchmark uses to score runs —
    not just the final text, but what actually happened along the way."""
    import time
    start = time.monotonic()
    trace = {"tool_calls": [], "turns": 0}

    server_params = StdioServerParameters(command=sys.executable, args=[str(SERVER_SCRIPT)])

    async with stdio_client(server_params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            mcp_tools = (await session.list_tools()).tools
            ollama_tools = [mcp_tool_to_ollama_tool(t) for t in mcp_tools]

            messages = [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": question},
            ]

            for turn in range(max_turns):
                trace["turns"] = turn + 1
                response = ollama.chat(model=MODEL, messages=messages, tools=ollama_tools)
                msg = response["message"]
                messages.append(msg)

                tool_calls = msg.get("tool_calls")
                if not tool_calls:
                    trace["answer"] = msg.get("content", "")
                    trace["elapsed_seconds"] = time.monotonic() - start
                    return trace

                for call in tool_calls:
                    tool_name = call["function"]["name"]
                    tool_args = call["function"]["arguments"]
                    if isinstance(tool_args, str):
                        tool_args = json.loads(tool_args)

                    print(f"  [tool call] {tool_name}({tool_args})", file=sys.stderr)
                    call_record = {"name": tool_name, "args": tool_args, "error": False}
                    try:
                        result = await session.call_tool(tool_name, tool_args)
                        result_text = "".join(
                            block.text for block in result.content if hasattr(block, "text")
                        )
                        if result.isError:
                            call_record["error"] = True
                            result_text = (
                                f"ERROR: your arguments were invalid: {result_text}. "
                                "Fix them and call the tool again — this does not mean "
                                "the data doesn't exist."
                            )
                    except Exception as e:
                        call_record["error"] = True
                        result_text = (
                            f"ERROR: your arguments were invalid: {e}. "
                            "Fix them and call the tool again — this does not mean "
                            "the data doesn't exist."
                        )
                    trace["tool_calls"].append(call_record)
                    print(f"  [tool result] {result_text[:300]}", file=sys.stderr)

                    messages.append({
                        "role": "tool",
                        "content": result_text,
                        "name": tool_name,
                    })

            trace["answer"] = "[stopped: max turns reached without a final answer]"
            trace["elapsed_seconds"] = time.monotonic() - start
            return trace


def main():
    if len(sys.argv) > 1:
        question = " ".join(sys.argv[1:])
        trace = asyncio.run(run_agent(question))
        print(trace["answer"])
    else:
        print("Clinical MCP agent — interactive mode. Ctrl+C to quit.")
        while True:
            try:
                question = input("\n> ")
            except (EOFError, KeyboardInterrupt):
                break
            if not question.strip():
                continue
            trace = asyncio.run(run_agent(question))
            print(trace["answer"])


if __name__ == "__main__":
    main()
