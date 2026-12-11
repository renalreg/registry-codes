import pandas as pd

from registry_codes.utils import clean_data, load_data_to_df


def test_rr_data_definition_keeps_all_rows():
    df = load_data_to_df("rr_data_definition")
    before = len(df)
    after = len(clean_data("rr_data_definition", df))
    assert after == before, f"clean_data dropped {before - after} rows"


def test_clean_data_reports_missing_and_duplicate_keys(capsys):
    df = pd.DataFrame({"id": ["A", "A", None], "rr_code": ["1", "1", "2"]})
    clean_data("rr_codes", df)
    out = capsys.readouterr().out
    assert "Removed 1 duplicate rows" in out
    assert "Removed 1 rows with missing key values" in out
