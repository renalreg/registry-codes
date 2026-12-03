import json
import logging
import os
from collections.abc import Hashable
from pathlib import Path

import pandas as pd
from pandas.api.extensions import ExtensionDtype
from sqlalchemy import Boolean, DateTime, Integer, Numeric, inspect
from sqlalchemy.dialects.postgresql import ARRAY, BIT
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from ukrdc_sqla.ukrdc import Base

from registry_codes.schema import SQLA_TO_PANDAS_DTYPE, TABLE_MODEL_MAP


def coerce_sqla_types(data_row: dict, sqla_model: type[Base]) -> dict:
    """Data from csv files is loaded into python as strings. To keep sqla happy
    we need to cast some of the types.
    """

    # Get mapper to access columns by their attribute names
    mapper = sqla_model.__mapper__

    coerced_data = {}
    for key, value in data_row.items():
        if pd.isna(value) or value == "":
            value = None

        # Get the column by its attribute key, not database name
        column = mapper.columns[key]

        match column.type:
            case Boolean():
                if value is None:
                    value = False
                else:
                    text = str(value).strip().lower()
                    if text in ("true", "t", "1"):
                        value = True
                    elif text in ("false", "f", "0"):
                        value = False
                    else:
                        raise ValueError(f"{key}: not a boolean: {value!r}")
            case ARRAY():
                if value:
                    value = json.loads(value)
            case DateTime():
                if value and isinstance(value, pd.Timestamp):
                    value = value.to_pydatetime()
                elif value and isinstance(value, str):
                    value = pd.to_datetime(value).to_pydatetime()
            case Numeric():
                # Handle NULL strings and convert to proper numeric or None
                if value is None or value == "NULL":
                    value = None
                else:
                    value = float(value)
        coerced_data[key] = value

    return coerced_data


def create_table(table_name: str, engine, schema=None) -> None:
    """Build tables from sqla models"""
    if table_name not in TABLE_MODEL_MAP:
        raise ValueError(f"Unknown table: {table_name}")

    model = TABLE_MODEL_MAP[table_name]["sqla_model"]
    inspector = inspect(engine)

    # SQLite: replace BIT columns with Integer equivalents
    if engine.dialect.name == "sqlite":
        for column in model.__table__.columns:
            if isinstance(column.type, BIT) or isinstance(column.type, ARRAY):
                # Replace column type in-place for SQLite
                column.type = Integer()

        TABLE_MODEL_MAP[table_name]["sqla_model"] = model

    # Schema should already be set by caller, but set it if not
    if schema and not model.__table__.schema:
        model.__table__.schema = schema

    if not inspector.has_table(table_name, schema=schema):
        model.__table__.create(engine)  # type: ignore[attr-defined]
        print(
            f"Created table: {schema}.{table_name}"
            if schema
            else f"Created table: {table_name}"
        )
    else:
        print(
            f"Table already exists: {schema}.{table_name}"
            if schema
            else f"Table already exists: {table_name}"
        )


def _build_pandas_dtypes(table_name: str) -> dict[Hashable, ExtensionDtype]:
    """Build read_csv dtypes for a table from its SQLAlchemy model.

    Columns with a type that is not in SQLA_TO_PANDAS_DTYPE are read as text.
    """
    sqla_model = TABLE_MODEL_MAP[table_name]["sqla_model"]
    dtypes: dict[Hashable, ExtensionDtype] = {}
    for key, column in sqla_model.__mapper__.columns.items():
        dtype: ExtensionDtype = pd.StringDtype()
        for sqla_type, pandas_dtype in SQLA_TO_PANDAS_DTYPE.items():
            if isinstance(column.type, sqla_type):
                dtype = pandas_dtype
                break
        dtypes[key] = dtype
    return dtypes


# Built once at import time. create_table() changes BIT and ARRAY columns to
# Integer in place for SQLite, so the model types are not reliable after that.
_PANDAS_DTYPES = {table: _build_pandas_dtypes(table) for table in TABLE_MODEL_MAP}


def pandas_dtypes_for_table(table_name: str) -> dict[Hashable, ExtensionDtype]:
    """Return the read_csv dtypes for a table, from the original model types."""
    return _PANDAS_DTYPES[table_name]


def load_data_to_df(table_name: str) -> pd.DataFrame:
    """Data is defined using csv folders named after the table names on the
    database. This function loads all of the csv files for a given table into a
    dataframe for further processing.
    """
    if table_name not in TABLE_MODEL_MAP:
        raise ValueError(f"Unknown table: {table_name}")

    table_dir = Path("tables") / table_name

    if not os.path.exists(table_dir):
        raise FileNotFoundError(f"Table directory not found: {table_dir}")

    all_dfs = []

    for filename in os.listdir(table_dir):
        if filename.endswith(".csv"):
            filepath = table_dir / filename
            df = pd.read_csv(
                filepath,
                dtype=pandas_dtypes_for_table(table_name),
                encoding="utf-8",
                index_col=False,
            )
            all_dfs.append(df)

    if not all_dfs:
        print(f"WARNING: No CSV files found in directory {table_dir}")
        return pd.DataFrame()

    return pd.concat(all_dfs, ignore_index=True)


def insert_data_to_table(table_name: str, df: pd.DataFrame, engine) -> int:
    """Insert DataFrame into table using SQLAlchemy ORM. Previous versions used
    pandas.to_sql functionality but this proved opaque and tricky to debug.
    """

    sqla_model = TABLE_MODEL_MAP[table_name]["sqla_model"]

    # Delete existing data
    print(f"Deleting existing data from {table_name}")
    with Session(engine) as session:
        session.query(sqla_model).delete()
        session.commit()

    # Insert new data
    print(f"Inserting {len(df)} rows into {table_name}")
    total_rows = 0
    chunksize = 1000

    with Session(engine) as session:
        for i in range(0, len(df), chunksize):
            chunk = df[i : i + chunksize]

            # Convert each row to dict and create model instances
            instances = []
            for _, row in chunk.iterrows():
                # Convert row to dict, handling NaN/NaT values
                row_dict = row.to_dict()
                instances.append(sqla_model(**coerce_sqla_types(row_dict, sqla_model)))

            try:
                session.add_all(instances)
                session.commit()
                total_rows += len(instances)
                print(f"  Inserted {total_rows}/{len(df)} rows")
            except SQLAlchemyError as e:
                session.rollback()
                logging.error(f"Error inserting chunk into {table_name}: {e}")
                raise

    return total_rows


def clean_data(
    table_name: str, df: pd.DataFrame, fill_creation_date: bool = False
) -> pd.DataFrame:
    """Applies some light cleaning. At the moment this is just code
    deduplication but it could be expanded in the future.
    """
    if table_name not in TABLE_MODEL_MAP:
        return df

    unique_columns = TABLE_MODEL_MAP[table_name].get("unique_columns", [])
    print(unique_columns)
    if not unique_columns:
        return df

    # Remove rows with missing key values
    cleaned_df = df.dropna(subset=unique_columns)
    missing_count = len(df) - len(cleaned_df)

    # Remove duplicates (keep first occurrence)
    cleaned_df = cleaned_df.drop_duplicates(subset=unique_columns, keep="first")
    duplicate_count = len(df) - missing_count - len(cleaned_df)

    if duplicate_count > 0:
        print(f"WARNING: Removed {duplicate_count} duplicate rows in {table_name}")

    else:
        print(f"No duplicate rows in {table_name}")

    if missing_count > 0:
        print(
            f"WARNING: Removed {missing_count} rows with missing key values in {table_name}"
        )
    else:
        print(f"No missing data in {table_name}")

    if fill_creation_date:
        if hasattr(TABLE_MODEL_MAP[table_name]["sqla_model"], "creation_date"):
            cleaned_df["creation_date"] = pd.Timestamp.now()
        if hasattr(TABLE_MODEL_MAP[table_name]["sqla_model"], "update_date"):
            cleaned_df["update_date"] = pd.Timestamp.now()

    return cleaned_df


def load_data(table_name: str, engine) -> int:
    """Load all CSV files from the specified table directory and insert into database."""
    # Load data into DataFrame to allow more flexibly with cleaning/validation etc.
    df = load_data_to_df(table_name)

    # Validate and clean data
    if len(df) > 0:
        if engine.dialect.name == "sqlite":
            df = clean_data(table_name, df, fill_creation_date=True)
        else:
            df = clean_data(table_name, df)
    else:
        return 0

    # Insert data into table
    total_rows = insert_data_to_table(table_name, df, engine)

    print(f"Total rows inserted for {table_name}: {total_rows}")
    return total_rows
