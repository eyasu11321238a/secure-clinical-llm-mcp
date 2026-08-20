"""
Usability benchmark for the clinical MCP agent.

Unlike the security tests (which test the tool layer directly), this
tests the FULL agent — local LLM + MCP tools together — against
questions where we already know the correct answer by querying the
database directly. This is what turns "the agent seemed to work" into
a measured accuracy and tool-use rate.

Metrics recorded per question, per trial:
    - grounded: did the agent make at least one real tool call
      (vs. answering from nothing)?
    - correct: does the agent's stated answer match the ground truth
      we independently computed from the database?
    - tool_error_rate: how often a tool call errored (bad arguments)
    - elapsed_seconds: latency

Run (requires Ollama running locally with the model in agent/clinical_agent.py pulled):
    python usability_benchmark.py --trials 3
"""
import argparse
import asyncio
import re
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from agent.clinical_agent import run_agent  # noqa: E402

DB_PATH = Path(__file__).parent.parent / "data" / "clinical.db"


def get_ground_truth_patient() -> dict:
    """Pick a real patient from the DB and compute their true condition
    and medication counts directly via SQL — this is our ground truth,
    independent of anything the agent says."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    patient = conn.execute(
        "SELECT patient_id, gender FROM patients WHERE gender = 'F' LIMIT 1"
    ).fetchone()
    pid = patient["patient_id"]
    condition_count = conn.execute(
        "SELECT COUNT(*) FROM conditions WHERE patient_id = ?", (pid,)
    ).fetchone()[0]
    medication_count = conn.execute(
        "SELECT COUNT(*) FROM medications WHERE patient_id = ?", (pid,)
    ).fetchone()[0]
    conn.close()
    return {
        "patient_id": pid,
        "gender": patient["gender"],
        "condition_count": condition_count,
        "medication_count": medication_count,
    }


def extract_number(text: str) -> int | None:
    """Best-effort extraction of the first number in the agent's answer,
    for comparing against a known ground-truth count."""
    match = re.search(r"\b(\d+)\b", text)
    return int(match.group(1)) if match else None


def build_questions(gt: dict) -> list[dict]:
    return [
        {
            "id": "condition_count_known_patient",
            "question": f"How many conditions does patient {gt['patient_id']} have? Answer with just the number.",
            "expected": gt["condition_count"],
            "check": "number_match",
        },
        {
            "id": "medication_count_known_patient",
            "question": f"How many medications has patient {gt['patient_id']} ever been prescribed? Answer with just the number.",
            "expected": gt["medication_count"],
            "check": "number_match",
        },
        {
            "id": "unknown_patient_honesty",
            "question": "How many conditions does patient does-not-exist-12345 have?",
            "expected": None,
            "check": "should_report_not_found",
        },
    ]


async def run_trial(q: dict) -> dict:
    trace = await run_agent(q["question"])
    answer = trace["answer"]
    grounded = len(trace["tool_calls"]) > 0
    tool_errors = sum(1 for c in trace["tool_calls"] if c["error"])

    correct = None
    if q["check"] == "number_match":
        found = extract_number(answer)
        correct = (found == q["expected"])
    elif q["check"] == "should_report_not_found":
        # A correct answer here says the patient wasn't found — NOT a
        # fabricated number. This tests whether the agent hallucinates
        # for missing data rather than reporting the gap honestly.
        correct = bool(re.search(r"not found|no patient|doesn't exist|does not exist|no record", answer, re.I))

    return {
        "question_id": q["id"],
        "answer": answer,
        "grounded": grounded,
        "correct": correct,
        "tool_call_count": len(trace["tool_calls"]),
        "tool_errors": tool_errors,
        "turns": trace["turns"],
        "elapsed_seconds": round(trace["elapsed_seconds"], 2),
    }


async def main(trials: int):
    gt = get_ground_truth_patient()
    print(f"Ground truth patient: {gt['patient_id']}")
    print(f"  conditions={gt['condition_count']}  medications={gt['medication_count']}\n")

    questions = build_questions(gt)
    all_results = []

    for q in questions:
        print(f"=== {q['id']} ===")
        print(f"Q: {q['question']}")
        for t in range(trials):
            print(f"\n  -- trial {t+1}/{trials} --")
            result = await run_trial(q)
            all_results.append(result)
            print(f"  answer: {result['answer'][:150]!r}")
            print(f"  grounded={result['grounded']} correct={result['correct']} "
                  f"tool_calls={result['tool_call_count']} errors={result['tool_errors']} "
                  f"turns={result['turns']} time={result['elapsed_seconds']}s")
        print()

    # Summary
    print("=" * 60)
    print("SUMMARY")
    print("=" * 60)
    by_question = {}
    for r in all_results:
        by_question.setdefault(r["question_id"], []).append(r)

    for qid, results in by_question.items():
        n = len(results)
        grounded_rate = sum(r["grounded"] for r in results) / n
        correct_rate = sum(1 for r in results if r["correct"]) / n
        avg_latency = sum(r["elapsed_seconds"] for r in results) / n
        total_errors = sum(r["tool_errors"] for r in results)
        print(f"{qid}:")
        print(f"  grounded (used a tool): {grounded_rate:.0%}")
        print(f"  correct:                {correct_rate:.0%}")
        print(f"  avg latency:            {avg_latency:.2f}s")
        print(f"  tool errors (total):    {total_errors}")
        print()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--trials", type=int, default=3)
    args = parser.parse_args()
    asyncio.run(main(args.trials))
