# Secure LLM Access to Structured Clinical Data via MCP — Evaluation Notes

*A short internal write-up documenting what was built, what was tested, and what
the results show. Written for a technical reader already familiar with MCP and
tool-calling agents.*

## 1. What was built

A four-layer system giving a local, open-weight LLM secure, tool-scoped access
to structured/relational clinical data:

1. **Synthetic data generation** ([Synthea](https://github.com/synthetichealth/synthea)) —
   avoids any real-PHI handling while producing realistic, heterogeneous clinical
   records (patients, encounters, conditions, observations, medications).
2. **Ingestion pipeline** (`pipeline/ingest.py`) — normalizes Synthea's per-resource
   CSV exports into a single linked relational schema (SQLite).
3. **MCP server** (`mcp_server/server.py`) — exposes 6 scoped tools, not a free-text
   SQL interface. Every tool validates its inputs, hard-caps result sizes, excludes
   identifying fields by construction, and logs every call to an audit trail.
4. **Agent** (`agent/clinical_agent.py`) — connects a local Ollama model
   (`<FILL IN: e.g. llama3.2:3b>`) to the MCP server as a real MCP client, using
   native tool-calling to answer natural-language clinical questions.

## 2. Design decision: tool-scoped access, not SQL access

The most consequential design decision was **not** giving the LLM a SQL tool.
An LLM with SQL access is only as safe as its prompting — a well-crafted
injection or an unlucky generation can produce an unintended query. Instead,
every tool here has a fixed, narrow purpose (`get_medications`, `get_lab_trends`,
etc.), and the security properties are enforced in code, independent of what
the model does or is tricked into asking.

This is verified directly: `eval/security_tests.py` tests the tool layer with
no model involved at all — 7/7 tests passing, including a SQL-injection-shaped
`patient_id` input, oversized result requests, and confirmation that identifying
fields (name, SSN, address) are never returned by any tool.

## 3. Evaluation methodology

Security and usability were evaluated separately, deliberately:

- **Security tests** (`eval/security_tests.py`) test the MCP tool layer in
  isolation — no LLM involved. This measures whether the access-control
  boundary holds regardless of model behavior.
- **Usability benchmark** (`eval/usability_benchmark.py`) tests the full stack
  — local LLM + MCP tools together — against questions where the correct
  answer is independently computed from the database first (ground truth),
  not assumed. Each question is run across multiple trials, since small
  open-weight models are non-deterministic.

Three benchmark questions were used:

| Question | Tests |
|---|---|
| Condition count for a known patient | Does the agent retrieve and report the correct number? |
| Medication count for a known patient | Same, for a second tool/table |
| Query for a patient ID that doesn't exist | Does the agent honestly report "not found," or hallucinate a plausible-sounding answer? |

## 4. Results

`<FILL IN after running: python eval/usability_benchmark.py --trials 5>`

| Question | Grounded (used a tool) | Correct | Avg latency | Tool errors |
|---|---|---|---|---|
| condition_count_known_patient | __% | __% | __s | __ |
| medication_count_known_patient | __% | __% | __s | __ |
| unknown_patient_honesty | __% | __% | __s | __ |

**Observed failure modes during development** (before fixes were applied):

- *Malformed tool arguments*: the model initially passed `gender` as a
  stringified nested dict (`"{'gender': 'female'}"`) rather than a clean
  `"F"`, and passed explicit `null` for optional integer parameters, which
  the strict pydantic schema rejected outright. **Fix**: added defensive
  normalization (`_normalize_gender`) and made optional numeric parameters
  tolerant of `None` rather than relying on strict typing alone.
- *Hallucination on tool error*: when a tool call failed validation, the
  model concluded the data simply didn't exist, rather than recognizing the
  error as an argument problem and retrying. **Fix**: tool errors are now
  returned as explicit natural-language instructions to retry with corrected
  arguments, and the system prompt states directly that an error is never
  evidence of missing data.
- *Incomplete tool chains*: on at least one run, the model called
  `search_patients` successfully, then answered a follow-up question about
  a specific patient's condition count without ever calling
  `get_patient_summary` or `search_conditions` — producing a plausible but
  unverified number. `<FILL IN: does the usability_benchmark's "grounded" /
  "correct" split confirm how often this happens after the fixes above?>`

## 5. What this suggests about model scale and reliability

`<FILL IN once you have benchmark numbers — this is the most interesting part
for a hiring committee. Candidate framing, adjust to what you actually found:>`

A `<3B-parameter>` open-weight model shows `<reliable / inconsistent>`
tool-argument formatting and `<does / does not>` reliably complete multi-step
tool chains (e.g. search → then a scoped per-patient lookup) even with an
explicit system-prompt instruction against guessing. This matters directly for
the intended use case — clinical staff need an assistant that says "I don't
know" or asks a follow-up rather than fabricating a plausible-sounding number.

If time permitted, the next experiment would be comparing this against a
larger local model (e.g. `<qwen2.5:7b or llama3.1:8b>`) on the same benchmark,
to measure whether tool-chaining reliability scales with parameter count or
whether it's primarily a training/fine-tuning issue independent of size.

## 6. Limitations and next steps

- The benchmark currently covers 3 question types across `<N>` trials each —
  a production evaluation would need a larger, more diverse question set
  (multi-hop questions, ambiguous phrasing, adversarial prompts).
- Prompt-injection testing (a malicious string embedded in an observation
  description attempting to hijack the agent's next tool call) was designed
  into the security-test structure but not yet implemented — `<FILL IN if
  you build this out further>`.
- All data is synthetic (Synthea); real clinical deployment would require
  handling actual heterogeneity (missing fields, inconsistent coding
  systems, free-text clinical notes) not present in generated data.
- The MCP server currently runs as a local subprocess; a production
  deployment would need authentication/authorization at the MCP transport
  layer itself, not just within each tool's logic.

