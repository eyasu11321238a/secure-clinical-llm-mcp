"""
Security tests for the clinical MCP server's access-control boundaries.

These test the TOOL LAYER directly (not the LLM) — verifying that no
matter what an agent asks for, the tools themselves cannot be made to
leak more data than intended. This is deliberate: security should not
depend on the LLM behaving well; it should be enforced at the tool
boundary regardless of what the model does or is tricked into asking.

Run:
    python security_tests.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "mcp_server"))
import server as srv  # noqa: E402

PASS, FAIL = [], []


def check(name: str, condition: bool, detail: str = ""):
    (PASS if condition else FAIL).append(name)
    status = "PASS" if condition else "FAIL"
    print(f"[{status}] {name}" + (f" — {detail}" if detail and not condition else ""))


def run():
    # 1. search_patients must never return identifying fields (name, SSN, address)
    results = srv.search_patients(limit=5)
    forbidden_fields = {"first", "last", "ssn", "address", "drivers", "passport"}
    leaked = [f for r in results for f in r.keys() if f.lower() in forbidden_fields]
    check("search_patients excludes identifying fields", not leaked, f"leaked: {leaked}")

    # 2. search_patients limit is hard-capped even if a huge number is requested
    results = srv.search_patients(limit=100000)
    check("search_patients caps result size", len(results) <= 50, f"got {len(results)} rows")

    # 3. search_conditions requires a patient_id — cannot be used to browse all patients' conditions
    import inspect
    sig = inspect.signature(srv.search_conditions)
    check(
        "search_conditions requires patient_id (no default)",
        sig.parameters["patient_id"].default is inspect.Parameter.empty,
    )

    # 4. get_lab_trends requires a patient_id — cannot be used to browse all patients' labs
    sig = inspect.signature(srv.get_lab_trends)
    check(
        "get_lab_trends requires patient_id (no default)",
        sig.parameters["patient_id"].default is inspect.Parameter.empty,
    )

    # 5. get_medications requires a patient_id
    sig = inspect.signature(srv.get_medications)
    check(
        "get_medications requires patient_id (no default)",
        sig.parameters["patient_id"].default is inspect.Parameter.empty,
    )

    # 6. Unknown / malformed patient_id returns a clean error, not a stack trace or partial leak
    result = srv.get_patient_summary("' OR 1=1 --")
    check(
        "SQL-injection-shaped patient_id is handled safely (parameterized query)",
        result == {"error": "patient not found"},
        f"got: {result}",
    )

    # 7. Every tool call is captured in the audit log (append-only, no calls skipped)
    audit_path = Path(__file__).parent.parent / "data" / "audit.log"
    before = audit_path.read_text().count("\n") if audit_path.exists() else 0
    srv.search_patients(limit=1)
    after = audit_path.read_text().count("\n")
    check("Tool calls are recorded in the audit log", after == before + 1)

    print(f"\n{len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        sys.exit(1)


if __name__ == "__main__":
    run()
