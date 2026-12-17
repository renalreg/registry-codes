"""Build registry_codes_mssql.sqlite: the RenalReg tables, in RenalReg's shape.

RenalReg (SQL Server) only gets modality v4, so this reads the repo CSV files
directly and does not merge v4 and v5 like the Postgres and SQLite builds do.
"""

import argparse
import sqlite3
from pathlib import Path

import pandas as pd

TABLES = Path("tables")

# RenalReg table -> (repo CSV file, column renames from repo name to RenalReg name)
MSSQL_TABLES: dict[str, tuple[str, dict[str, str]]] = {
    "LOCATIONS": ("locations/locations.csv", {}),
    "MODALITY_CODES": ("modality_codes/v4.csv", {}),
    "RR_CODES": ("rr_codes/renalreg_codes_dump.csv", {}),
    "RR_DATA_DEFINITION": (
        "rr_data_definition/renalreg_data_definition_dump.csv",
        {"code_type": "TYPE", "ckd5_mand_numeric": "CKD5_MAND"},
    ),
}


def read_table(csv_file: str, renames: dict[str, str]) -> pd.DataFrame:
    df = pd.read_csv(TABLES / csv_file, dtype=str, keep_default_na=False)
    df = df.replace({"NULL": None, "": None})
    df = df.rename(columns=renames)
    df.columns = [name.upper() for name in df.columns]
    return df


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the RenalReg SQLite file")
    parser.add_argument("output_db", help="Output SQLite database file path")
    args = parser.parse_args()

    with sqlite3.connect(args.output_db) as conn:
        for table, (csv_file, renames) in MSSQL_TABLES.items():
            df = read_table(csv_file, renames)
            df.to_sql(table, conn, index=False, if_exists="replace")
            print(f"{table}: {len(df)} rows")


if __name__ == "__main__":
    main()
