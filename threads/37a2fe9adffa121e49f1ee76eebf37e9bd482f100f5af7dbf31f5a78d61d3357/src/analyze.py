"""Stage 3 - Spark SQL analytics that feed the dashboard.

Every output is small enough for a BI tool: one parquet file per panel in
data/serving/, plus CSV copies in reports/ for the written report.

Outputs
  data/serving/kpi_summary.parquet
  data/serving/monthly_revenue.parquet
  data/serving/revenue_by_region.parquet
  data/serving/revenue_by_category.parquet
  data/serving/top_products.parquet
  data/serving/weekday_seasonality.parquet
  data/serving/store_performance.parquet
  data/serving/promo_effect.parquet
  data/serving/daily_store_revenue.parquet     (input to the forecasting stage)
"""
import sys

from pyspark.sql import Window, functions as F

from src.config import CLEAN_DIR, REPORTS_DIR, SERVING_DIR
from src.spark_session import get_spark


def write_small(df, name, sort_col=None, ascending=False):
    """Coalesce a small aggregate to one file for both parquet and CSV."""
    if sort_col:
        df = df.orderBy(F.col(sort_col).asc() if ascending else F.col(sort_col).desc())
    one = df.coalesce(1)
    one.write.mode("overwrite").parquet(str(SERVING_DIR / f"{name}.parquet"))
    one.toPandas().to_csv(REPORTS_DIR / f"{name}.csv", index=False)
    return df


def main(argv=None):
    spark = get_spark("RetailPulse:analyze")
    sales = spark.read.parquet(str(CLEAN_DIR / "sales")).filter(~F.col("is_quantity_outlier"))
    returns = spark.read.parquet(str(CLEAN_DIR / "returns"))
    sales.createOrReplaceTempView("sales")

    total_revenue = sales.agg(F.sum("net_revenue")).first()[0]

    # ---- headline KPIs --------------------------------------------------------
    kpi = spark.sql(
        """
        SELECT
            COUNT(*)                                   AS orders,
            ROUND(SUM(net_revenue), 2)                 AS revenue,
            ROUND(SUM(quantity), 0)                    AS units,
            COUNT(DISTINCT customer_id)                AS customers,
            COUNT(DISTINCT product_id)                 AS products_sold,
            ROUND(SUM(net_revenue) / COUNT(*), 2)      AS avg_order_value,
            ROUND(AVG(discount_pct) * 100, 2)          AS avg_discount_pct,
            ROUND(SUM(net_revenue - est_cost), 2)      AS est_gross_profit,
            MIN(sale_date)                             AS first_sale,
            MAX(sale_date)                             AS last_sale
        FROM sales
        """
    )
    kpi_row = kpi.first().asDict()
    return_rows = returns.count()
    kpi_row["return_rate_pct"] = round(100 * return_rows / max(1, kpi_row["orders"]), 2)
    kpi_row["gross_margin_pct"] = round(100 * kpi_row["est_gross_profit"] / max(1, total_revenue), 2)
    kpi_df = spark.createDataFrame([kpi_row])
    write_small(kpi_df, "kpi_summary")

    # ---- trends ---------------------------------------------------------------
    monthly = spark.sql(
        """
        SELECT DATE_TRUNC('month', sale_date) AS month,
               ROUND(SUM(net_revenue), 2) AS revenue,
               COUNT(*) AS orders,
               ROUND(SUM(quantity), 0) AS units,
               ROUND(AVG(discount_pct) * 100, 2) AS avg_discount_pct
        FROM sales
        GROUP BY 1
        ORDER BY 1
        """
    ).withColumn(
        "mom_growth_pct",
        F.round(100 * (F.col("revenue") / F.lag("revenue").over(Window.orderBy("month")) - 1), 2),
    )
    write_small(monthly, "monthly_revenue", "month", ascending=True)

    by_region = spark.sql(
        """
        SELECT region,
               ROUND(SUM(net_revenue), 2) AS revenue,
               COUNT(*) AS orders,
               COUNT(DISTINCT store_id) AS stores,
               ROUND(SUM(net_revenue) / COUNT(DISTINCT store_id), 2) AS revenue_per_store
        FROM sales GROUP BY region ORDER BY revenue DESC
        """
    )
    write_small(by_region, "revenue_by_region")

    by_category = spark.sql(
        """
        SELECT category, subcategory,
               ROUND(SUM(net_revenue), 2) AS revenue,
               COUNT(*) AS orders,
               ROUND(SUM(quantity), 0) AS units,
               ROUND(AVG(discount_pct) * 100, 2) AS avg_discount_pct
        FROM sales GROUP BY category, subcategory ORDER BY revenue DESC
        """
    )
    write_small(by_category, "revenue_by_category")

    top_products = spark.sql(
        """
        SELECT product_id, product_name, category,
               ROUND(SUM(net_revenue), 2) AS revenue,
               SUM(quantity) AS units,
               COUNT(*) AS orders
        FROM sales GROUP BY product_id, product_name, category
        ORDER BY revenue DESC LIMIT 25
        """
    )
    write_small(top_products, "top_products")

    weekday = spark.sql(
        """
        SELECT DATE_FORMAT(sale_date, 'EEEE') AS weekday,
               DATE_FORMAT(sale_date, 'u') AS day_num,
               ROUND(SUM(net_revenue), 2) AS revenue,
               COUNT(*) AS orders
        FROM sales GROUP BY 1, 2 ORDER BY day_num
        """
    )
    write_small(weekday, "weekday_seasonality")

    store_perf = spark.sql(
        """
        SELECT store_id, store_name, region, store_type,
               ROUND(SUM(net_revenue), 2) AS revenue,
               COUNT(*) AS orders,
               ROUND(SUM(net_revenue) / COUNT(*), 2) AS avg_order_value,
               ROUND(SUM(net_revenue - est_cost), 2) AS gross_profit
        FROM sales GROUP BY store_id, store_name, region, store_type
        ORDER BY revenue DESC
        """
    )
    write_small(store_perf, "store_performance")

    promo = spark.sql(
        """
        SELECT CASE WHEN discount_pct = 0 THEN '0%'
                    WHEN discount_pct <= 0.10 THEN '1-10%'
                    WHEN discount_pct <= 0.20 THEN '11-20%'
                    ELSE '20%+' END AS discount_band,
               COUNT(*) AS orders,
               ROUND(AVG(quantity), 2) AS avg_units_per_order,
               ROUND(AVG(net_revenue), 2) AS avg_net_revenue,
               ROUND(SUM(net_revenue), 2) AS revenue
        FROM sales GROUP BY 1
        ORDER BY MIN(discount_pct)
        """
    )
    write_small(promo, "promo_effect")

    # ---- daily grain used by the forecasting model ---------------------------
    daily = spark.sql(
        """
        SELECT sale_date AS date, store_id,
               ROUND(SUM(net_revenue), 2) AS revenue,
               COUNT(*) AS orders,
               ROUND(SUM(quantity), 0) AS units,
               ROUND(AVG(discount_pct), 3) AS avg_discount
        FROM sales GROUP BY sale_date, store_id
        """
    )
    daily.coalesce(4).write.mode("overwrite").parquet(str(SERVING_DIR / "daily_store_revenue.parquet"))

    print(f"orders={kpi_row['orders']:,} revenue={kpi_row['revenue']:,.0f} "
          f"AOV={kpi_row['avg_order_value']:.0f} return_rate={kpi_row['return_rate_pct']}%")
    print(f"daily store rows={daily.count():,} | series: {daily.select('store_id').distinct().count()} stores")
    spark.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
