"""Unit tests for the transformations that matter most.

Run:  python -m pytest tests -q
"""
import pytest
from pyspark.sql import functions as F

from src.clean import parse_sale_date, standardise_category
from src.features import add_lag_features
from src.spark_session import get_spark


@pytest.fixture(scope="session")
def spark():
    session = get_spark("RetailPulse:tests")
    yield session
    session.stop()


def test_parse_sale_date_handles_both_formats(spark):
    df = spark.createDataFrame(
        [("2023-05-01",), ("01/05/2023",), ("not-a-date",)],
        "raw string",
    ).withColumn("parsed", parse_sale_date(F.col("raw")))
    rows = {r["raw"]: r["parsed"] for r in df.collect()}

    assert str(rows["2023-05-01"]) == "2023-05-01"
    assert str(rows["01/05/2023"]) == "2023-05-01"  # dd/MM/yyyy, not MM/dd
    assert rows["not-a-date"] is None


def test_standardise_category_normalises_the_feed(spark):
    raw = [(" Electronics ",), ("ELECTRONICS",), ("Groceries",), ("clothing",), ("Toys",)]
    df = spark.createDataFrame(raw, "category string").withColumn(
        "clean", standardise_category(F.col("category"))
    )
    values = [r["clean"] for r in df.collect()]

    assert values[0] == "Electronics"
    assert values[1] == "Electronics"
    assert values[2] == "Grocery"
    assert values[3] == "Apparel"
    assert values[4] == "Toys"  # unknown categories survive rather than vanish


def test_lags_only_look_backwards(spark):
    rows = [(f"2024-01-{day:02d}", "ST001", float(day)) for day in range(1, 11)]
    df = spark.createDataFrame(rows, "date string, store_id string, revenue double").withColumn(
        "date", F.to_date("date")
    )
    out = {
        str(r["date"]): r
        for r in add_lag_features(df).collect()
    }

    last = out["2024-01-10"]
    assert last["revenue_lag_1"] == 9.0
    assert last["revenue_lag_7"] == 3.0
    # mean of days 3..9
    assert abs(last["revenue_roll_7"] - 6.0) < 1e-9
    assert out["2024-01-01"]["revenue_lag_1"] is None


def test_lags_do_not_leak_across_stores(spark):
    rows = [
        ("2024-01-01", "ST001", 100.0),
        ("2024-01-01", "ST002", 900.0),
        ("2024-01-02", "ST001", 110.0),
        ("2024-01-02", "ST002", 950.0),
    ]
    df = spark.createDataFrame(rows, "date string, store_id string, revenue double").withColumn(
        "date", F.to_date("date")
    )
    out = {(str(r["date"]), r["store_id"]): r["revenue_lag_1"] for r in add_lag_features(df).collect()}

    assert out[("2024-01-02", "ST001")] == 100.0
    assert out[("2024-01-02", "ST002")] == 900.0
