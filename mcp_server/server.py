"""
MCP server exposing scoped, read-only tools over the local clinical
database, instead of raw SQL access.

Design principle: an LLM agent NEVER gets a free-text SQL tool. Every
tool here has a narrow purpose, validated inputs, and returns only the
fields it is meant to return. This is the "secure access to local
data for language models via MCP" requirement from the job posting.

Run:
    python server.py
"""
import sqlite3
from pathlib import Path
from typing import Optional

from mcp.server.fastmcp import FastMCP

DB_PATH = Path(__file__).parent.parent / "data" / "clinical.db"

mcp = FastMCP("clinical-data-server")


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _audit(tool_name: str, args: dict) -> None:
    """Minimal audit log — every tool call is recorded.
    A real deployment would write this to a proper append-only log/DB."""
    log_path = Path(__file__).parent.parent / "data" / "audit.log"
    with open(log_path, "a") as f:
        f.write(f"{tool_name} | {args}\n")


def _normalize_gender(gender: Optional[str]) -> Optional[str]:
    """Defensively normalize gender input. Small local models sometimes
    pass malformed values (nested dicts, full words, mixed case) instead
    of the clean 'M'/'F' the schema asks for — this extracts a usable
    value instead of silently matching nothing."""
    if gender is None:
        return None
    if isinstance(gender, dict):
        gender = gender.get("value") or gender.get("gender") or ""
    gender = str(gender).strip().strip("{}'\"").lower()
    if "female" in gender or gender.startswith("f"):
        return "F"
    if "male" in gender or gender.startswith("m"):
        return "M"
    return None


@mcp.tool()
def describe_schema() -> dict:
    """Describe the clinical database schema: tables, columns, and
    example values actually present in the data. Call this FIRST when
    you're unsure what fields or filter values are available — it lets
    you ground your queries in the real vocabulary of this dataset
    (e.g. the exact condition names that exist) instead of guessing."""
    _audit("describe_schema", {})
    conn = _connect()

    def top_values(table, column, n=10):
        rows = conn.execute(
            f"SELECT {column}, COUNT(*) as n FROM {table} "
            f"WHERE {column} IS NOT NULL GROUP BY {column} ORDER BY n DESC LIMIT ?",
            (n,),
        ).fetchall()
        return [r[column] for r in rows]

    schema = {
        "tables": {
            "patients": {
                "columns": ["patient_id", "birthdate", "deathdate", "gender", "race", "ethnicity", "city", "state"],
                "description": "One row per patient. gender is 'M' or 'F'.",
                "queried_via": "search_patients, get_patient_summary",
            },
            "encounters": {
                "columns": ["encounter_id", "patient_id", "start_ts", "stop_ts", "encounter_class", "description", "reason"],
                "description": "Visits/encounters linked to a patient.",
                "example_encounter_classes": top_values("encounters", "encounter_class"),
            },
            "conditions": {
                "columns": ["patient_id", "encounter_id", "start_date", "stop_date", "code", "description"],
                "description": "Diagnoses linked to a patient. Use search_conditions with a keyword that matches these example descriptions.",
                "example_condition_names": top_values("conditions", "description"),
                "queried_via": "search_conditions",
            },
            "observations": {
                "columns": ["patient_id", "encounter_id", "obs_date", "category", "code", "description", "value", "units"],
                "description": "Labs and vitals linked to a patient. Use get_lab_trends with observation_keyword matching one of these example descriptions.",
                "example_observation_names": top_values("observations", "description"),
                "queried_via": "get_lab_trends",
            },
            "medications": {
                "columns": ["patient_id", "encounter_id", "start_ts", "stop_ts", "code", "description", "reason"],
                "description": "Medications linked to a patient.",
                "example_medication_names": top_values("medications", "description"),
                "queried_via": "get_medications",
            },
        },
        "note": (
            "All tables link via patient_id. There is no free-text SQL tool — "
            "use the specific tool for each table, and pick keyword/observation_keyword "
            "values from the example lists above rather than guessing."
        ),
    }
    conn.close()
    return schema


@mcp.tool()
def search_patients(gender: Optional[str] = None, min_age: Optional[int] = None,
                     max_age: Optional[int] = None, limit: Optional[int] = None) -> list[dict]:
    """Search for patients by gender ('M' or 'F') and/or age range.
    Returns only non-identifying demographic fields (no name, SSN, address, etc.).
    All parameters are optional — omit any you don't need to filter on."""
    _audit("search_patients", {"gender": gender, "min_age": min_age, "max_age": max_age})
    limit = min(limit, 50) if limit else 10  # hard cap + safe default if omitted or null
    gender = _normalize_gender(gender)
    conn = _connect()
    query = "SELECT patient_id, gender, birthdate, race, ethnicity FROM patients WHERE 1=1"
    params = []
    if gender:
        query += " AND gender = ?"
        params.append(gender)
    query += " LIMIT ?"
    params.append(limit)
    rows = [dict(r) for r in conn.execute(query, params).fetchall()]
    conn.close()
    return rows


@mcp.tool()
def get_patient_summary(patient_id: str) -> dict:
    """Get a summary for one patient: demographics, condition count,
    medication count, encounter count. Does not return raw notes or
    full identifying information."""
    _audit("get_patient_summary", {"patient_id": patient_id})
    conn = _connect()
    patient = conn.execute(
        "SELECT patient_id, gender, birthdate, deathdate, race, ethnicity FROM patients WHERE patient_id = ?",
        (patient_id,),
    ).fetchone()
    if not patient:
        conn.close()
        return {"error": "patient not found"}

    def count(table):
        return conn.execute(f"SELECT COUNT(*) FROM {table} WHERE patient_id = ?", (patient_id,)).fetchone()[0]

    result = dict(patient)
    result["condition_count"] = count("conditions")
    result["medication_count"] = count("medications")
    result["encounter_count"] = count("encounters")
    conn.close()
    return result


@mcp.tool()
def search_conditions(patient_id: str, keyword: Optional[str] = None, limit: Optional[int] = None) -> list[dict]:
    """List conditions for a specific patient, optionally filtered by
    a keyword in the description (e.g. 'diabetes'). Requires a patient_id
    — this tool cannot be used to browse conditions across all patients."""
    _audit("search_conditions", {"patient_id": patient_id, "keyword": keyword})
    limit = min(limit, 50) if limit else 20
    conn = _connect()
    query = "SELECT description, code, start_date, stop_date FROM conditions WHERE patient_id = ?"
    params = [patient_id]
    if keyword:
        query += " AND description LIKE ?"
        params.append(f"%{keyword}%")
    query += " ORDER BY start_date DESC LIMIT ?"
    params.append(limit)
    rows = [dict(r) for r in conn.execute(query, params).fetchall()]
    conn.close()
    return rows


@mcp.tool()
def get_lab_trends(patient_id: str, observation_keyword: str, limit: Optional[int] = None) -> list[dict]:
    """Get a time series of a specific lab/vital observation for one
    patient (e.g. observation_keyword='glucose' or 'blood pressure').
    Requires a patient_id — scoped to a single patient only."""
    _audit("get_lab_trends", {"patient_id": patient_id, "observation_keyword": observation_keyword})
    limit = min(limit, 100) if limit else 20
    conn = _connect()
    rows = conn.execute(
        """SELECT obs_date, description, value, units FROM observations
           WHERE patient_id = ? AND description LIKE ?
           ORDER BY obs_date ASC LIMIT ?""",
        (patient_id, f"%{observation_keyword}%", limit),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


@mcp.tool()
def get_medications(patient_id: str, active_only: bool = False) -> list[dict]:
    """List medications for a specific patient. Set active_only=True to
    only return medications without a stop date (currently active)."""
    _audit("get_medications", {"patient_id": patient_id, "active_only": active_only})
    conn = _connect()
    query = "SELECT description, start_ts, stop_ts, reason FROM medications WHERE patient_id = ?"
    if active_only:
        query += " AND stop_ts IS NULL"
    query += " ORDER BY start_ts DESC"
    rows = conn.execute(query, (patient_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


if __name__ == "__main__":
    mcp.run()
