"""
Ingestion pipeline: normalizes heterogeneous Synthea CSV exports
(patients, encounters, conditions, observations, medications) into
a clean, linked relational SQLite schema.

This is the "data transformation pipeline for integration of
heterogeneous medical data" component of the project.

Usage:
    python ingest.py --csv-dir ../synthea/output/csv --db ../data/clinical.db
"""
import argparse
import sqlite3
from pathlib import Path

import pandas as pd

SCHEMA = """
CREATE TABLE IF NOT EXISTS patients (
    patient_id      TEXT PRIMARY KEY,
    birthdate       TEXT,
    deathdate       TEXT,
    gender          TEXT,
    race            TEXT,
    ethnicity       TEXT,
    city            TEXT,
    state           TEXT
);

CREATE TABLE IF NOT EXISTS encounters (
    encounter_id    TEXT PRIMARY KEY,
    patient_id      TEXT REFERENCES patients(patient_id),
    start_ts        TEXT,
    stop_ts         TEXT,
    encounter_class TEXT,
    description     TEXT,
    reason          TEXT
);

CREATE TABLE IF NOT EXISTS conditions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id      TEXT REFERENCES patients(patient_id),
    encounter_id    TEXT REFERENCES encounters(encounter_id),
    start_date      TEXT,
    stop_date       TEXT,
    code_system     TEXT,
    code            TEXT,
    description     TEXT
);

CREATE TABLE IF NOT EXISTS observations (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id      TEXT REFERENCES patients(patient_id),
    encounter_id    TEXT REFERENCES encounters(encounter_id),
    obs_date        TEXT,
    category        TEXT,
    code            TEXT,
    description     TEXT,
    value           TEXT,
    units           TEXT,
    value_type      TEXT
);

CREATE TABLE IF NOT EXISTS medications (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id      TEXT REFERENCES patients(patient_id),
    encounter_id    TEXT REFERENCES encounters(encounter_id),
    start_ts        TEXT,
    stop_ts         TEXT,
    code            TEXT,
    description     TEXT,
    reason          TEXT
);

CREATE INDEX IF NOT EXISTS idx_conditions_patient ON conditions(patient_id);
CREATE INDEX IF NOT EXISTS idx_observations_patient ON observations(patient_id);
CREATE INDEX IF NOT EXISTS idx_observations_code ON observations(code);
CREATE INDEX IF NOT EXISTS idx_medications_patient ON medications(patient_id);
CREATE INDEX IF NOT EXISTS idx_encounters_patient ON encounters(patient_id);
"""


def load_csv(csv_dir: Path, name: str) -> pd.DataFrame:
    return pd.read_csv(csv_dir / f"{name}.csv", dtype=str)


def ingest(csv_dir: Path, db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.executescript(SCHEMA)

    patients = load_csv(csv_dir, "patients")
    patients_out = patients.rename(columns={
        "Id": "patient_id", "BIRTHDATE": "birthdate", "DEATHDATE": "deathdate",
        "GENDER": "gender", "RACE": "race", "ETHNICITY": "ethnicity",
        "CITY": "city", "STATE": "state",
    })[["patient_id", "birthdate", "deathdate", "gender", "race", "ethnicity", "city", "state"]]
    patients_out.to_sql("patients", conn, if_exists="append", index=False)

    encounters = load_csv(csv_dir, "encounters")
    encounters_out = encounters.rename(columns={
        "Id": "encounter_id", "PATIENT": "patient_id", "START": "start_ts",
        "STOP": "stop_ts", "ENCOUNTERCLASS": "encounter_class",
        "DESCRIPTION": "description", "REASONDESCRIPTION": "reason",
    })[["encounter_id", "patient_id", "start_ts", "stop_ts", "encounter_class", "description", "reason"]]
    encounters_out.to_sql("encounters", conn, if_exists="append", index=False)

    conditions = load_csv(csv_dir, "conditions")
    conditions_out = conditions.rename(columns={
        "PATIENT": "patient_id", "ENCOUNTER": "encounter_id", "START": "start_date",
        "STOP": "stop_date", "SYSTEM": "code_system", "CODE": "code", "DESCRIPTION": "description",
    })[["patient_id", "encounter_id", "start_date", "stop_date", "code_system", "code", "description"]]
    conditions_out.to_sql("conditions", conn, if_exists="append", index=False)

    observations = load_csv(csv_dir, "observations")
    observations_out = observations.rename(columns={
        "PATIENT": "patient_id", "ENCOUNTER": "encounter_id", "DATE": "obs_date",
        "CATEGORY": "category", "CODE": "code", "DESCRIPTION": "description",
        "VALUE": "value", "UNITS": "units", "TYPE": "value_type",
    })[["patient_id", "encounter_id", "obs_date", "category", "code", "description", "value", "units", "value_type"]]
    observations_out.to_sql("observations", conn, if_exists="append", index=False)

    medications = load_csv(csv_dir, "medications")
    medications_out = medications.rename(columns={
        "PATIENT": "patient_id", "ENCOUNTER": "encounter_id", "START": "start_ts",
        "STOP": "stop_ts", "CODE": "code", "DESCRIPTION": "description",
        "REASONDESCRIPTION": "reason",
    })[["patient_id", "encounter_id", "start_ts", "stop_ts", "code", "description", "reason"]]
    medications_out.to_sql("medications", conn, if_exists="append", index=False)

    conn.commit()

    counts = {}
    for table in ["patients", "encounters", "conditions", "observations", "medications"]:
        counts[table] = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    conn.close()

    print("Ingestion complete:")
    for table, n in counts.items():
        print(f"  {table}: {n} rows")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--csv-dir", type=Path, default=Path("../synthea/output/csv"))
    parser.add_argument("--db", type=Path, default=Path("../data/clinical.db"))
    args = parser.parse_args()
    ingest(args.csv_dir, args.db)
