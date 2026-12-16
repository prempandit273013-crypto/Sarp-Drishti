"""Stage 1 - generate a realistic, deliberately dirty retail dataset at scale.

Real analyst work starts with a messy landing zone, so the generator injects the
defects a POS export actually contains:

  * dates in two different string formats
  * duplicated sale_ids (re-sent batches)
  * nulls in quantity / price / channel
  * negative quantities (returns mixed into sales)
  * absurd quantity outliers and zero-price rows
  * orphan product_ids that exist in sales but not in the product master
  * inconsistent category spellings and stray whitespace in the product master
  * a handful of future-dated rows

Outputs
  data/raw/sales/*.csv            (fact table, CSV parts)
  data/raw/products.csv           (dimension, messy categories)
  data/raw/stores.csv             (clean dimension)
"""
import argparse
import sys

from pyspark.sql import functions as F

from src.config import (
    CATEGORIES,
    CHANNELS,
    CLEAN_DIR,
    END_DATE,
    N_PRODUCTS,
    N_STORES,
    PAYMENTS,
    RAW_DIR,
    REGIONS,
    START_DATE,
    STORE_TYPES,
    DEFAULT_ROWS,
)
from src.spark_session import get_spark

CITY_BY_REGION = {
    "North": ["Delhi", "Jaipur", "Lucknow", "Chandigarh", "Ludhiana"],
    "South": ["Chennai", "Bengaluru", "Hyderabad", "Kochi", "Coimbatore"],
    "East": ["Kolkata", "Patna", "Bhubaneswar", "Guwahati", "Ranchi"],
    "West": ["Mumbai", "Pune", "Ahmedabad", "Surat", "Nagpur"],
    "Central": ["Bhopal", "Indore", "Raipur", "Jabalpur", "Gwalior"],
}

DAYS = 1095  # 2022-01-01 .. 2024-12-31


def build_products(spark):
    """Product master with intentionally messy category values."""
    rows = []
    pid = 1
    for category, subcats in CATEGORIES.items():
        for sub in subcats:
            for i in range(N_PRODUCTS // (len(CATEGORIES) * 4)):
                rows.append(
                    (
                        f"P{pid:04d}",
                        f"{sub} {i + 1}",
                        sub,
                        category,
                        f"Brand{(pid % 17) + 1}",
                        round(120 + (pid % 40) * 37.5 + (i * 11.25), 2),
                    )
                )
                pid += 1

    df = spark.createDataFrame(rows, "product_id string, product_name string, subcategory string, category string, brand string, list_price double")

    # dirt: casing, whitespace, synonyms, missing categories
    df = (
        df.withColumn(
            "category",
            F.when(F.col("product_id").endswith("3"), F.upper(F.col("category")))
            .when(F.col("product_id").endswith("7"), F.concat(F.lit(" "), F.lower(F.col("category")), F.lit("  ")))
            .when(F.col("product_id").endswith("9"), F.lit("Clothing"))
            .when(F.col("product_id").endswith("5"), F.lit("Groceries"))
            .otherwise(F.col("category")),
        )
        .withColumn("subcategory", F.trim(F.col("subcategory")))
        .withColumn("brand", F.trim(F.col("brand")))
    )
    return df


def build_stores(spark):
    rows = []
    for s in range(1, N_STORES + 1):
        region = REGIONS[s % len(REGIONS)]
        city = CITY_BY_REGION[region][s % 5]
        rows.append(
            (
                f"ST{s:03d}",
                f"{city} {STORE_TYPES[s % len(STORE_TYPES)]}",
                region,
                city,
                STORE_TYPES[s % len(STORE_TYPES)],
                f"20{15 + (s % 8)}-0{(s % 9) + 1}-15",
            )
        )
    return spark.createDataFrame(rows, "store_id string, store_name string, region string, city string, store_type string, opened_date string")


def build_sales(spark, n_rows: int):
    base = spark.range(n_rows).select(F.col("id").cast("long").alias("rid"))

    df = base.select(
        F.concat(F.lit("S"), F.lpad(F.col("rid").cast("string"), 9, "0")).alias("sale_id"),
        F.date_add(F.lit(START_DATE), (F.rand(11) * DAYS).cast("int")).alias("sale_dt"),
        (F.floor(F.rand(12) * N_PRODUCTS) + 1).alias("prod_num"),
        (F.floor(F.rand(13) * N_STORES) + 1).alias("store_num"),
        (F.floor(F.rand(14) * 5) + 1).cast("int").alias("qty"),
        F.round(80 + F.rand(15) * 2400, 2).alias("price"),
        F.when(F.rand(16) < 0.7, F.lit(0.0)).otherwise(F.round(F.rand(17) * 0.3, 3)).alias("discount"),
        F.element_at(F.array(*[F.lit(c) for c in CHANNELS]), (F.floor(F.rand(18) * 3) + 1).cast("int")).alias("channel"),
        F.element_at(F.array(*[F.lit(p) for p in PAYMENTS]), (F.floor(F.rand(19) * 4) + 1).cast("int")).alias("payment_method"),
        F.concat(F.lit("C"), F.lpad((F.floor(F.rand(20) * 90000) + 1000).cast("string"), 6, "0")).alias("customer_id"),
    )

    # ---- inject defects -------------------------------------------------------
    df = (
        df
        # 0.3% orphan products (ids beyond the product master)
        .withColumn(
            "product_id",
            F.when(F.rand(21) < 0.003, F.concat(F.lit("P"), F.lpad((900 + F.floor(F.rand(22) * 90)).cast("string"), 4, "0")))
            .otherwise(F.concat(F.lit("P"), F.lpad(F.col("prod_num").cast("string"), 4, "0"))),
        )
        .withColumn("store_id", F.concat(F.lit("ST"), F.lpad(F.col("store_num").cast("string"), 3, "0")))
        # 1.2% returns mixed into the sales stream
        .withColumn("qty", F.when(F.rand(23) < 0.012, -F.col("qty")).otherwise(F.col("qty")))
        # 0.08% impossible bulk quantities
        .withColumn("qty", F.when(F.rand(24) < 0.0008, (F.floor(F.rand(25) * 5000) + 500).cast("int")).otherwise(F.col("qty")))
        # 0.3% null quantities, 0.2% null prices, 0.4% null channel
        .withColumn("qty", F.when(F.rand(26) < 0.003, F.lit(None).cast("int")).otherwise(F.col("qty")))
        .withColumn("price", F.when(F.rand(27) < 0.002, F.lit(None).cast("double")).otherwise(F.col("price")))
        .withColumn("channel", F.when(F.rand(28) < 0.004, F.lit(None).cast("string")).otherwise(F.col("channel")))
        # 0.05% zero-price rows
        .withColumn("price", F.when(F.rand(29) < 0.0005, F.lit(0.0)).otherwise(F.col("price")))
        # mixed date formats: 15% as dd/MM/yyyy
        .withColumn(
            "sale_date",
            F.when(F.rand(30) < 0.15, F.date_format("sale_dt", "dd/MM/yyyy")).otherwise(F.date_format("sale_dt", "yyyy-MM-dd")),
        )
        # a few future-dated rows
        .withColumn("sale_date", F.when(F.rand(31) < 0.0003, F.lit("2025-08-14")).otherwise(F.col("sale_date")))
        .withColumn("ingest_ts", F.from_unixtime(F.unix_timestamp("sale_dt") + (F.floor(F.rand(32) * 86400)).cast("long")))
        .drop("sale_dt", "prod_num", "store_num")
        .withColumnRenamed("qty", "quantity")
        .withColumnRenamed("price", "unit_price")
        .withColumnRenamed("discount", "discount_pct")
    )

    # 0.5% duplicated sale_ids (a batch was re-sent; keep the later ingest_ts)
    dupes = df.sample(fraction=0.005, seed=99).withColumn(
        "ingest_ts", F.from_unixtime(F.unix_timestamp("ingest_ts") + 3600)
    )
    return df.unionByName(dupes)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Generate the raw retail dataset")
    parser.add_argument("--rows", type=int, default=DEFAULT_ROWS, help="number of transaction rows")
    args = parser.parse_args(argv)

    spark = get_spark("RetailPulse:generate")
    print(f"Generating {args.rows:,} transactions across {N_STORES} stores and {N_PRODUCTS} products")
    sales = build_sales(spark, args.rows)
    products = build_products(spark)
    stores = build_stores(spark)

    sales_path = RAW_DIR / "sales"
    sales.write.mode("overwrite").option("header", True).csv(str(sales_path))
    products.write.mode("overwrite").option("header", True).csv(str(RAW_DIR / "products"))
    stores.write.mode("overwrite").option("header", True).csv(str(RAW_DIR / "stores"))

    total = spark.read.option("header", True).csv(str(sales_path)).count()
    print(f"raw rows written: {total:,} -> {sales_path}")
    print(f"product master rows: {products.count():,} | stores: {stores.count():,}")
    spark.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
