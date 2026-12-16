"""Stage 6 - score with the saved model and write the serving tables.

  data/serving/scored.parquet              every scored store-day with residuals
  data/serving/forecast_by_store.parquet   last 30 scored days rolled up per store
"""
import sys

from pyspark.ml import PipelineModel
from pyspark.sql import functions as F

from src.config import MODELS_DIR, REPORTS_DIR, SERVING_DIR
from src.spark_session import get_spark


def main(argv=None):
    spark = get_spark("RetailPulse:predict")
    model = PipelineModel.load(str(MODELS_DIR / "gbt_revenue"))
    features = spark.read.parquet(str(SERVING_DIR / "features.parquet"))

    scored = (
        model.transform(features)
        .withColumn("residual", F.round(F.col("revenue") - F.col("prediction"), 2))
        .withColumn(
            "abs_pct_error",
            F.when(F.col("revenue") > 0,
                   F.abs(F.col("revenue") - F.col("prediction")) / F.col("revenue") * 100),
        )
        .select("date", "store_id", "region", "store_type", "revenue", "prediction", "residual", "abs_pct_error")
    )
    scored.coalesce(4).write.mode("overwrite").parquet(str(SERVING_DIR / "scored.parquet"))

    last_date = scored.agg(F.max("date")).first()[0]
    recent = scored.filter(F.col("date") > F.date_sub(F.lit(last_date), 30))
    by_store = recent.groupBy("store_id", "region", "store_type").agg(
        F.round(F.sum("revenue"), 2).alias("revenue_30d"),
        F.round(F.sum("prediction"), 2).alias("predicted_30d"),
        F.round(F.avg("abs_pct_error"), 2).alias("mape_30d"),
    ).orderBy(F.desc("revenue_30d"))
    by_store.coalesce(1).write.mode("overwrite").parquet(str(SERVING_DIR / "forecast_by_store.parquet"))
    by_store.toPandas().to_csv(REPORTS_DIR / "forecast_by_store.csv", index=False)

    print(f"scored rows: {scored.count():,} | last scored date: {last_date}")
    spark.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
