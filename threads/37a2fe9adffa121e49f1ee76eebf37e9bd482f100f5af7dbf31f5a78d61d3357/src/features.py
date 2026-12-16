"""Stage 4 - feature engineering for daily store-level revenue forecasting.

Grain: one row per store per day. Gaps (days a store recorded no sale) are filled
with zero revenue on a complete date spine, otherwise lag features would silently
compare different dates.

Features
  calendar     day-of-week, month, day-of-year, week, quarter, weekend, holiday
  lags         revenue at t-1, t-7, t-14, t-28
  rolling      mean over the previous 7 and 28 days, standard deviation over 7
  store        indexed region and store type

Output: data/serving/features.parquet
"""
import sys

from pyspark.sql import Window, functions as F

from src.config import HOLIDAYS_MMDD, RAW_DIR, SERVING_DIR
from src.spark_session import get_spark

LAGS = [1, 7, 14, 28]


def add_lag_features(df, store_col: str = "store_id", date_col: str = "date"):
    """Lag and rolling aggregates computed strictly from earlier days."""
    by_store = Window.partitionBy(store_col).orderBy(date_col)
    for lag in LAGS:
        df = df.withColumn(f"revenue_lag_{lag}", F.lag("revenue", lag).over(by_store))
    df = (
        df.withColumn("revenue_roll_7", F.avg("revenue").over(by_store.rowsBetween(-7, -1)))
        .withColumn("revenue_roll_28", F.avg("revenue").over(by_store.rowsBetween(-28, -1)))
        .withColumn("revenue_std_7", F.stddev("revenue").over(by_store.rowsBetween(-7, -1)))
    )
    return df


def build_features(spark):
    daily = spark.read.parquet(str(SERVING_DIR / "daily_store_revenue.parquet"))
    stores = (
        spark.read.option("header", True).csv(str(RAW_DIR / "stores"))
        .select("store_id", "region", "store_type")
    )

    # ---- complete date spine per store so lag() compares consecutive days ----
    dates = daily.select("date").distinct()
    store_ids = stores.select("store_id").distinct()
    spine = store_ids.crossJoin(dates)
    base = (
        spine.join(daily, ["store_id", "date"], "left")
        .withColumn("revenue", F.coalesce(F.col("revenue"), F.lit(0.0)))
        .withColumn("orders", F.coalesce(F.col("orders"), F.lit(0)))
        .withColumn("units", F.coalesce(F.col("units"), F.lit(0)))
        .withColumn("avg_discount", F.coalesce(F.col("avg_discount"), F.lit(0.0)))
        .join(stores, "store_id", "left")
    )

    df = add_lag_features(base)

    mmdd = F.date_format("date", "MM-dd")
    df = (
        df.withColumn("dow", F.dayofweek("date"))
        .withColumn("month", F.month("date"))
        .withColumn("day_of_year", F.dayofyear("date"))
        .withColumn("week_of_year", F.weekofyear("date"))
        .withColumn("quarter", F.quarter("date"))
        .withColumn("is_weekend", F.when(F.col("dow").isin(1, 7), 1).otherwise(0))
        .withColumn("is_holiday", F.when(mmdd.isin(sorted(HOLIDAYS_MMDD)), 1).otherwise(0))
        .withColumn("revenue_std_7", F.coalesce("revenue_std_7", F.lit(0.0)))
    )

    # the first 28 days of each series have no lag_28 and cannot be modelled
    return df.filter(F.col("revenue_lag_28").isNotNull())


def main(argv=None):
    spark = get_spark("RetailPulse:features")
    df = build_features(spark)
    df.coalesce(4).write.mode("overwrite").parquet(str(SERVING_DIR / "features.parquet"))
    print(f"feature rows: {df.count():,} | stores: {df.select('store_id').distinct().count()}")
    spark.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
