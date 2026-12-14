import pytest

from registry_codes.schema import TABLE_MODEL_MAP
from registry_codes.utils import load_data_to_df

# Downloaded from NHS ODS during the build, not stored in the repo.
DOWNLOADED = {"ukrdc_ods_gp_codes"}


@pytest.mark.parametrize("table_name", sorted(set(TABLE_MODEL_MAP) - DOWNLOADED))
def test_table_csvs_load(table_name):
    df = load_data_to_df(table_name)
    assert len(df) > 0
