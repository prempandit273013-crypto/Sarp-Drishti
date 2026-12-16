"""Stage 2 - clean the raw landing zone and record every data-quality decision.

Nothing is dropped silently: each rule counts what it touched and the counts are
written to reports/quality_report.json (and a human-readable .md) so the cleaning
stage can be defended in a viva.

Outputs
  data/clean/sales/            partitioned parquet (year, month)
  data/clean/returns/          negative-quantity rows kept separately
  reports/quality_report.json
  reports/quality_report.md
"""
import json
import sys
from datetime import date

from pyspark.sql import Window, functions as F

from src.config import (
    CATEGORY_SYNONYMS,
    CLEAN_DIR,
    END_DATE,
    RAW_DIR,
    REPORTS_DIR,
)
from src.spark_session import get_spark


def parse_sale_date(column):
    """The POS export writes dates as either yyyy-MM-dd or dd/MM/yyyy."""
    return F.coalesce(
        F.to_date(F.trim(column), "yyyy-MM-dd"),
        F.to_date(F.trim(column), "dd/MM/yyyy"),
    )


def standardise_category(column):
    """Map the messy category feed onto canonical names."""
    items = []
    for raw, canonical in CATEGORY_SYNONYMS.items():
        items.extend([F.lit(raw), F.lit(canonical)])
    mapping = F.create_map(*items)
    key = F.lower(F.regexp_replace(F.trim(column), r"\s+", " "))
    return F.coalesce(mapping[key], F.initcap(F.trim(column)))


def clean_sales(spark, raw_sales):
    metrics = {}
    df = spark.read.option("header", True).option("inferSchema", False).csv(str(raw_sales))
    metrics["raw_rows"] = df.count()

    # ---- 1. dates: two formats in the same column -----------------------------
    df = df.withColumn("sale_date_parsed", parse_sale_date(F.col("sale_date")))
    unparseable = df.filter(F.col("sale_date_parsed").isNull()).count()
    metrics["unparseable_dates"] = unparseable
    metrics["mixed_date_formats"] = df.filter(
        F.col("sale_date").rlike(r"^\d{2}/\d{2}/\d{4}$")
    ).count()
    df = df.filter(F.col("sale_date_parsed").isNotNull())

    future = df.filter(F.col("sale_date_parsed") > F.lit(END_DATE)).count()
    metrics["future_dated_rows"] = future
    df = df.filter(F.col("sale_date_parsed") <= F.lit(END_DATE))

    # ---- 2. text hygiene ------------------------------------------------------
    df = (
        df.withColumn("channel", F.initcap(F.trim("channel")))
        .withColumn("payment_method", F.initcap(F.trim("payment_method")))
        .withColumn("channel", F.coalesce(F.col("channel"), F.lit("Unknown")))
        .withColumn("payment_method", F.coalesce(F.col("payment_method"), F.lit("Unknown")))
    )
    metrics["null_channel_filled"] = df.filter(F.col("channel") == "Unknown").count()

    # ---- 3. numeric casting ---------------------------------------------------
    df = (
        df.withColumn("quantity", F.col("quantity").cast("double"))
        .withColumn("unit_price", F.col("unit_price").cast("double"))
        .withColumn("discount_pct", F.coalesce(F.col("discount_pct").cast("double"), F.lit(0.0)))
    )
    metrics["null_quantity"] = df.filter(F.col("quantity").isNull()).count()
    metrics["null_price"] = df.filter(F.col("unit_price").isNull()).count()
    df = df.filter(F.col("quantity").isNotNull() & F.col("unit_price").isNotNull())

    # ---- 4. duplicates: a re-sent batch, keep the last ingest ------------------
    before = df.count()
    dedupe = Window.partitionBy("sale_id").orderBy(F.col("ingest_ts").cast("timestamp").desc())
    df = df.withColumn("_rn", F.row_number().over(dedupe)).filter(F.col("_rn") == 1).drop("_rn")
    metrics["duplicate_rows_removed"] = before - df.count()

    # ---- 5. returns are not sales --------------------------------------------
    returns = df.filter(F.col("quantity") < 0)
    metrics["return_rows_split_out"] = returns.count()
    df = df.filter(F.col("quantity") > 0)

    # ---- 6. impossible prices and bulk-quantity outliers ----------------------
    zero_price = df.filter(F.col("unit_price") <= 0).count()
    metrics["zero_price_rows_dropped"] = zero_price
    df = df.filter(F.col("unit_price") > 0)

    q99 = df.approxQuantile("quantity", [0.999], 0.001)[0]
    metrics["quantity_outlier_threshold"] = float(q99)
    outliers = df.filter(F.col("quantity") > q99).count()
    metrics["quantity_outliers_flagged"] = outliers
    df = df.withColumn("is_quantity_outlier", F.col("quantity") > F.lit(q99))

    # ---- 7. dimensions --------------------------------------------------------
    products = (
        spark.read.option("header", True).csv(str(RAW_DIR / "products"))
        .withColumn("category", standardise_category(F.col("category")))
        .withColumn("list_price", F.col("list_price").cast("double"))
        .select("product_id", "product_name", "subcategory", "category", "brand", "list_price")
    )
    stores = (
        spark.read.option("header", True).csv(str(RAW_DIR / "stores"))
        .select("store_id", "store_name", "region", "city", "store_type")
    )

    orphan_products = df.join(products, "product_id", "left_anti").count()
    metrics["orphan_product_rows"] = orphan_products
    df = df.join(products, "product_id", "inner").join(stores, "store_id", "inner")

    # ---- 8. derived business columns -----------------------------------------
    df = (
        df.withColumn("sale_date", F.col("sale_date_parsed"))
        .withColumn("gross_revenue", F.round(F.col("quantity") * F.col("unit_price"), 2))
        .withColumn(
            "net_revenue",
            F.round(F.col("quantity") * F.col("unit_price") * (1 - F.col("discount_pct")), 2),
        )
        .withColumn(
            "est_cost",
            F.round(F.col("quantity") * F.col("list_price") * F.lit(0.62), 2),
        )
        .drop("sale_date_parsed", "ingest_ts")
        .withColumn("year", F.year("sale_date"))
        .withColumn("month", F.month("sale_date"))
    )

    metrics["clean_rows"] = df.count()
    metrics["rows_retained_pct"] = round(100 * metrics["clean_rows"] / metrics["raw_rows"], 2)
    metrics["date_min"] = str(df.agg(F.min("sale_date")).first()[0])
    metrics["date_max"] = str(df.agg(F.max("sale_date")).first()[0])
    return df, returns.withColumn("sale_date", F.col("sale_date_parsed")).drop("sale_date_parsed"), metrics


def write_report(metrics, quality):
    (REPORTS_DIR / "quality_report.json").write_text(json.dumps({"pipeline": metrics, "columns": quality}, indent=2))

    lines = ["# Data quality report", "", f"Generated: {date.today().isoformat()}", "", "## Pipeline", "", "| check | rows |", "|---|---:|"]
    for key, value in metrics.items():
        lines.append(f"| {key} | {value:,} |" if isinstance(value, (int, float)) else f"| {key} | {value} |")
    lines += ["", "## Null / distinct profile of the clean table", "", "| column | nulls | distinct |", "|---|---:|---:|"]
    for row in quality:
        lines.append(f"| {row['column']} | {row['nulls']:,} | {row['distinct']:,} |")
    (REPORTS_DIR / "quality_report.md").write_text("\n".join(lines) + "\n")


def main(argv=None):
    spark = get_spark("RetailPulse:clean")
    clean, returns, metrics = clean_sales(spark, RAW_DIR / "sales")

    clean.write.mode("overwrite").partitionBy("year", "month").parquet(str(CLEAN_DIR / "sales"))
    returns.write.mode("overwrite").parquet(str(CLEAN_DIR / "returns"))

    profiled = ["channel", "payment_method", "region", "category", "store_type", "subcategory"]
    quality = []
    total = clean.count()
    for column in profiled:
        nulls = clean.filter(F.col(column).isNull()).count()
        distinct = clean.select(column).distinct().count()
        quality.append({"column": column, "nulls": nulls, "distinct": distinct})
    quality.append({"column": "__rows__", "nulls": 0, "distinct": total})

    write_report(metrics, quality)
    print(json.dumps(metrics, indent=2))
    print(f"\nclean rows written: {total:,}")
    spark.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
