"""Stage 5 - train and evaluate the revenue forecasting model (Spark MLlib).

Model   : Gradient-Boosted Trees regressor
Split   : time-based holdout, the final FORECAST_HORIZON_DAYS days (never random,
          a random split would leak future information into the training set)
Baseline: seasonal naive forecast (revenue = same weekday last week), so the
          reported gain is honest rather than just "the model fits".

Outputs
  models/gbt_revenue/                     (Spark pipeline model)
  data/serving/predictions.parquet        (date, store, actual, predicted)
  reports/model_metrics.json
  reports/feature_importance.csv
"""
import json
import sys

from pyspark.ml import Pipeline
from pyspark.ml.evaluation import RegressionEvaluator
from pyspark.ml.feature import StringIndexer, VectorAssembler
from pyspark.ml.regression import GBTRegressor
from pyspark.sql import functions as F

from src.config import FORECAST_HORIZON_DAYS, MODELS_DIR, REPORTS_DIR, SERVING_DIR
from src.spark_session import get_spark

NUMERIC = [
    "dow", "month", "day_of_year", "week_of_year", "quarter", "is_weekend", "is_holiday",
    "revenue_lag_1", "revenue_lag_7", "revenue_lag_14", "revenue_lag_28",
    "revenue_roll_7", "revenue_roll_28", "revenue_std_7",
    "orders", "units", "avg_discount",
]
CATEGORICAL = ["region_idx", "store_type_idx"]
LABEL = "revenue"


def evaluate(df, pred_col, label=LABEL):
    out = {}
    for metric in ("rmse", "mae", "r2"):
        evaluator = RegressionEvaluator(labelCol=label, predictionCol=pred_col, metricName=metric)
        out[metric.upper()] = round(evaluator.evaluate(df), 3)

    mape = (
        df.filter(F.col(label) > 0)
        .withColumn("ape", F.abs((F.col(label) - F.col(pred_col)) / F.col(label)))
        .agg(F.avg("ape"))
        .first()[0]
    )
    out["MAPE_PCT"] = round(100 * mape, 2) if mape is not None else None
    return out


def main(argv=None):
    spark = get_spark("RetailPulse:train")
    base = spark.read.parquet(str(SERVING_DIR / "features.parquet")).cache()

    max_date = base.agg(F.max("date")).first()[0]
    cutoff = F.date_sub(F.lit(max_date), FORECAST_HORIZON_DAYS)
    train = base.filter(F.col("date") <= cutoff)
    test = base.filter(F.col("date") > cutoff)
    print(f"train rows={train.count():,}  test rows={test.count():,}  cutoff={cutoff}")

    indexers = [StringIndexer(inputCol=c, outputCol=f"{c}_idx", handleInvalid="keep") for c in ("region", "store_type")]
    assembler = VectorAssembler(inputs=NUMERIC + CATEGORICAL, outputCol="features", handleInvalid="skip")
    gbt = GBTRegressor(featuresCol="features", labelCol=LABEL, maxIter=80, maxDepth=5, stepSize=0.1, subsamplingRate=0.9, seed=42)

    pipeline = Pipeline(stages=[*indexers, assembler, gbt])
    model = pipeline.fit(train)
    predictions = model.transform(test).cache()

    model_metrics = evaluate(predictions, "prediction")
    baseline_metrics = evaluate(predictions.withColumn("prediction", F.col("revenue_lag_7")), "prediction")

    improvement = round(
        100 * (baseline_metrics["RMSE"] - model_metrics["RMSE"]) / baseline_metrics["RMSE"], 2
    ) if baseline_metrics["RMSE"] else None

    report = {
        "model": "GBTRegressor",
        "train_rows": train.count(),
        "test_rows": predictions.count(),
        "test_window_days": FORECAST_HORIZON_DAYS,
        "metrics": model_metrics,
        "baseline_seasonal_naive": baseline_metrics,
        "rmse_improvement_vs_baseline_pct": improvement,
    }

    model.write().overwrite().save(str(MODELS_DIR / "gbt_revenue"))
    predictions.select("date", "store_id", "region", "store_type", "revenue", "prediction") \
        .withColumnRenamed("revenue", "actual") \
        .coalesce(4).write.mode("overwrite").parquet(str(SERVING_DIR / "predictions.parquet"))

    (REPORTS_DIR / "model_metrics.json").write_text(json.dumps(report, indent=2))

    # feature importance is stored on the last stage of the fitted pipeline
    importances = model.stages[-1].featureImportances.toArray().tolist()
    names = NUMERIC + CATEGORICAL
    rows = sorted(zip(names, importances), key=lambda r: r[1], reverse=True)
    (REPORTS_DIR / "feature_importance.csv").write_text(
        "feature,importance\n" + "\n".join(f"{n},{round(v, 4)}" for n, v in rows)
    )

    print(json.dumps(report, indent=2))
    print("\ntop features:")
    for name, value in rows[:8]:
        print(f"  {name:<20} {value:.4f}")
    spark.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
