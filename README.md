# Clinical MCP: Secure LLM Access to Structured Clinical Data

A small research project demonstrating secure, tool-scoped LLM access to
structured/relational clinical data via the Model Context Protocol (MCP) —
built to match the requirements of AI Engineer roles working at the
intersection of LLMs and clinical data (transformer frameworks over
relational data, MCP-based secure tool access, heterogeneous data
integration, and usability/security evaluation).

**All data is synthetic** (generated with [Synthea](https://github.com/synthetichealth/synthea)) —
no real patient data is used anywhere in this project.

## Architecture

```
Synthea (synthetic patient generator)
        │  CSV export (patients, encounters, conditions, observations, medications)
        ▼
pipeline/ingest.py  →  data/clinical.db  (linked relational SQLite schema)
        ▼
mcp_server/server.py  →  5 scoped, validated, audited MCP tools
        ▼
[NEXT] a local open-weight LLM (via Ollama) acting as an MCP client,
       answering natural-language clinical questions by calling the tools
        ▼
eval/  →  usability benchmark + security tests
```

## Why tool-scoped access, not raw SQL

The MCP server deliberately does **not** expose a free-text SQL tool to the
LLM. Every tool has a narrow purpose (e.g. `get_medications`, `get_lab_trends`),
validates its inputs, hard-caps result sizes, and excludes identifying
fields by construction. Security is enforced at the tool boundary — it does
not depend on the LLM behaving well or being well-prompted. See
`eval/security_tests.py` for the tests that verify this.

## Status

- [x] Step 1: Generate synthetic clinical data (Synthea)
- [x] Step 2: Ingestion pipeline — heterogeneous CSVs → linked relational SQLite
- [x] Step 3: MCP server with 5 scoped, audited tools (tested against real protocol layer)
- [x] Step 6 (partial): Security test suite — 7/7 passing
- [x] Step 4: Agent connecting a local Ollama model as an MCP client (wiring verified end to end with a mocked model; needs your machine for real model reasoning)
- [ ] Step 5: Schema-aware query layer (model reasons over table/column descriptions)
- [ ] Step 6 (remaining): Usability benchmark (accuracy/latency on a question set)
- [ ] Step 7: Write-up as a short evaluation report

## Setup

```bash
pip install -r requirements.txt

# 0. Download Synthea (not included in this repo — ~190MB)
cd synthea
curl -L -o synthea-with-dependencies.jar \
  https://github.com/synthetichealth/synthea/releases/download/master-branch-latest/synthea-with-dependencies.jar

# 1. Generate synthetic data (requires Java 17+)
java -jar synthea-with-dependencies.jar -p 25 -c synthea.properties Massachusetts

# 2. Ingest into relational SQLite
cd ../pipeline
python ingest.py --csv-dir ../synthea/output/csv --db ../data/clinical.db

# 3. Run the MCP server
cd ../mcp_server
python server.py

# 4. Run security tests
cd ../eval
python security_tests.py
```

## Next steps (to finish on your own machine)

1. **Ollama + a model** — already done if you're reading this with `llama3.2:3b`
   pulled. If not: `ollama pull llama3.2:3b`.
2. **Run the agent**: `python agent/clinical_agent.py "Find a female patient and summarize her conditions"`
   This connects your local model to the MCP server as a real MCP client —
   the tool discovery, tool-calling loop, and result-passing have already
   been tested end to end against the live server (see wiring test in
   `agent/` comments); the only untested part is the model's own reasoning,
   which needs Ollama running locally.
3. **Add the schema-aware layer**: instead of hardcoding which tool to call,
   give the model a description of the database schema and let it reason
   about which tool + filters to use — closer to text-to-SQL / schema-grounded
   retrieval than plain RAG.
4. **Extend the eval suite** with a small benchmark of clinical questions +
   expected answers (accuracy, latency) and prompt-injection tests (e.g. a
   malicious string in an observation description that tries to hijack the
   agent's next tool call).
5. **Write it up** as a short report: what you tested, what worked, what
   didn't, and what you'd improve with more time. This is what turns a demo
   into something that reads as research, not just a working script.

## Data notes

- Data is regenerated fresh by Synthea each run — patient IDs will differ
  between runs unless you fix the RNG seed (`-s <seed>` flag).
- `data/audit.log` records every MCP tool call (tool name + arguments) for
  the security evaluation. Delete it to reset between test runs.
