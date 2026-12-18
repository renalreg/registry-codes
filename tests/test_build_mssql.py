import csv
import sqlite3
import subprocess
import sys
from pathlib import Path

SOURCES = {
    "LOCATIONS": "tables/locations/locations.csv",
    "MODALITY_CODES": "tables/modality_codes/v4.csv",
    "RR_CODES": "tables/rr_codes/renalreg_codes_dump.csv",
    "RR_DATA_DEFINITION": "tables/rr_data_definition/renalreg_data_definition_dump.csv",
}
V5_FILE = "tables/modality_codes/v5.csv"


def build(tmp_path):
    db = tmp_path / "mssql.sqlite"
    subprocess.run(  # noqa: S603
        [sys.executable, "scripts/build_mssql.py", str(db)], check=True
    )
    return sqlite3.connect(db)


def csv_rows(path):
    with Path(path).open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def test_row_counts_match_csv(tmp_path):
    con = build(tmp_path)
    for table, path in SOURCES.items():
        got = con.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0]
        assert got == len(csv_rows(path)), table


def test_no_v5_modality_codes(tmp_path):
    con = build(tmp_path)
    v5_codes = [row["registry_code"] for row in csv_rows(V5_FILE)]
    marks = ",".join("?" * len(v5_codes))
    found = con.execute(
        f"SELECT count(*) FROM MODALITY_CODES WHERE REGISTRY_CODE IN ({marks})",
        v5_codes,
    ).fetchone()[0]
    assert found == 0


def test_nulls_and_renamed_columns(tmp_path):
    con = build(tmp_path)
    cols = [r[1] for r in con.execute('PRAGMA table_info("RR_DATA_DEFINITION")')]
    assert "TYPE" in cols
    assert "CKD5_MAND" in cols
    nulls = con.execute(
        "SELECT count(*) FROM RR_DATA_DEFINITION WHERE UPLOAD_KEY IS NULL"
    ).fetchone()[0]
    assert nulls > 0
