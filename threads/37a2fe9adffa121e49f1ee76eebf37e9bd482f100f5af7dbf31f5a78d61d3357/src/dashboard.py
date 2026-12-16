"""Stage 7 - Streamlit dashboard.

Run:  streamlit run src/dashboard.py
Reads only the small serving tables, so it starts instantly on a laptop while the
heavy lifting stays in Spark.
"""
import json
from pathlib import Path

import pandas as pd
import plotly.express as px
import streamlit as st

BASE = Path(__file__).resolve().parent.parent
SERVING = BASE / "data" / "serving"
REPORTS = BASE / "reports"

st.set_page_config(page_title="RetailPulse", page_icon="📈", layout="wide")

ACCENT = "#f0a33c"
PALETTE = ["#f0a33c", "#3fbfa5", "#8b7bd8", "#df5b42", "#5aa0e0"]


@st.cache_data(show_spinner=False)
def load(name: str) -> pd.DataFrame:
    path = SERVING / f"{name}.parquet"
    if not path.exists():
        return pd.DataFrame()
    df = pd.read_parquet(path)
    for col in ("month", "date", "first_sale", "last_sale"):
        if col in df.columns:
            df[col] = pd.to_datetime(df[col])
    return df


@st.cache_data(show_spinner=False)
def load_json(name: str):
    path = REPORTS / name
    if not path.exists():
        return {}
    return json.loads(path.read_text())


def money(value) -> str:
    if value is None or pd.isna(value):
        return "—"
    value = float(value)
    if abs(value) >= 1e7:
        return f"₹{value / 1e7:.2f} Cr"
    if abs(value) >= 1e5:
        return f"₹{value / 1e5:.2f} L"
    return f"₹{value:,.0f}"


st.title("RetailPulse · sales analytics & demand forecasting")
st.caption("PySpark pipeline → cleaned parquet → Spark SQL marts → MLlib forecast → this dashboard")

kpi = load("kpi_summary")
monthly = load("monthly_revenue")
by_region = load("revenue_by_region")
by_category = load("revenue_by_category")
top_products = load("top_products")
weekday = load("weekday_seasonality")
store_perf = load("store_performance")
promo = load("promo_effect")
scored = load("scored")
by_store = load("forecast_by_store")
metrics = load_json("model_metrics.json")
quality = load_json("quality_report.json")

if kpi.empty:
    st.error("No serving data found. Run the pipeline first:  `python run_pipeline.py`")
    st.stop()

k = kpi.iloc[0]
tabs = st.tabs(["Overview", "Products & promo", "Stores", "Forecast", "Data quality"])

# ------------------------------------------------------------------ overview
with tabs[0]:
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Revenue", money(k["revenue"]))
    c2.metric("Orders", f"{int(k['orders']):,}")
    c3.metric("Avg order value", money(k["avg_order_value"]))
    c4.metric("Gross margin", f"{k['gross_margin_pct']}%")
    c5.metric("Return rate", f"{k['return_rate_pct']}%")
    st.caption(f"Period {pd.to_datetime(k['first_sale']).date()} → {pd.to_datetime(k['last_sale']).date()}")

    left, right = st.columns([2, 1])
    with left:
        fig = px.area(monthly, x="month", y="revenue", title="Monthly revenue",
                      color_discrete_sequence=[ACCENT])
        fig.update_layout(margin=dict(t=40, b=10), height=340)
        st.plotly_chart(fig, use_container_width=True)
    with right:
        fig = px.bar(by_region.sort_values("revenue"), x="revenue", y="region", orientation="h",
                     title="Revenue by region", color_discrete_sequence=["#3fbfa5"])
        fig.update_layout(margin=dict(t=40, b=10), height=340, yaxis_title="")
        st.plotly_chart(fig, use_container_width=True)

    st.plotly_chart(
        px.bar(weekday, x="weekday", y="revenue", title="Revenue by day of week",
               color_discrete_sequence=["#8b7bd8"]).update_layout(height=300),
        use_container_width=True,
    )

# ------------------------------------------------------------- products/promo
with tabs[1]:
    left, right = st.columns([3, 2])
    with left:
        cat = by_category.groupby("category", as_index=False)["revenue"].sum().sort_values("revenue")
        st.plotly_chart(
            px.bar(cat, x="revenue", y="category", orientation="h", title="Revenue by category",
                   color_discrete_sequence=[ACCENT]).update_layout(height=350, yaxis_title=""),
            use_container_width=True,
        )
    with right:
        st.plotly_chart(
            px.bar(promo, x="discount_band", y="avg_units_per_order", title="Units per order by discount band",
                   color_discrete_sequence=["#df5b42"]).update_layout(height=350),
            use_container_width=True,
        )
    st.subheader("Top 25 products")
    st.dataframe(
        top_products.assign(revenue=top_products["revenue"].round(0)).rename(
            columns={"product_name": "product", "product_id": "id"}
        )[["id", "product", "category", "revenue", "units", "orders"]],
        use_container_width=True, hide_index=True,
    )

# -------------------------------------------------------------------- stores
with tabs[2]:
    c1, c2, c3 = st.columns(3)
    c1.metric("Stores", f"{len(store_perf)}")
    c2.metric("Best store", store_perf.iloc[0]["store_name"])
    c3.metric("Best revenue", money(store_perf.iloc[0]["revenue"]))
    top = store_perf.head(15)
    st.plotly_chart(
        px.bar(top, x="revenue", y="store_name", orientation="h", color="region",
               title="Top 15 stores by revenue", color_discrete_sequence=PALETTE)
        .update_layout(height=460, yaxis_title="", legend_title=""),
        use_container_width=True,
    )
    st.dataframe(
        store_perf.assign(
            revenue=store_perf["revenue"].round(0),
            gross_profit=store_perf["gross_profit"].round(0),
        ).rename(columns={"store_name": "store", "store_id": "id"}),
        use_container_width=True, hide_index=True, height=320,
    )

# ------------------------------------------------------------------ forecast
with tabs[3]:
    if scored.empty or not metrics:
        st.warning("No model output yet — run the training stage.")
    else:
        m = metrics.get("metrics", {})
        b = metrics.get("baseline_seasonal_naive", {})
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("RMSE", m.get("RMSE"), f"{metrics.get('rmse_improvement_vs_baseline_pct')}% vs baseline")
        c2.metric("MAE", m.get("MAE"))
        c3.metric("MAPE", f"{m.get('MAPE_PCT')}%")
        c4.metric("R²", m.get("R2"))
        st.caption(
            f"Gradient-boosted trees · trained on {metrics.get('train_rows', 0):,} store-days · "
            f"tested on the final {metrics.get('test_window_days', 0)} days · "
            f"baseline (same weekday last week): RMSE {b.get('RMSE')}, MAPE {b.get('MAPE_PCT')}%"
        )

        stores = sorted(scored["store_id"].unique())
        choice = st.selectbox("Store", stores, index=0)
        sel = scored[scored["store_id"] == choice].sort_values("date")
        fig = px.line(sel, x="date", y=["revenue", "prediction"],
                      title=f"Actual vs predicted daily revenue · {choice}",
                      color_discrete_sequence=[ACCENT, "#3fbfa5"])
        fig.update_layout(height=380, legend_title="", margin=dict(t=40))
        st.plotly_chart(fig, use_container_width=True)

        left, right = st.columns(2)
        with left:
            st.plotly_chart(
                px.histogram(scored, x="residual", nbins=60, title="Residual distribution",
                             color_discrete_sequence=["#8b7bd8"]).update_layout(height=320),
                use_container_width=True,
            )
        with right:
            fi_path = REPORTS / "feature_importance.csv"
            if fi_path.exists():
                fi = pd.read_csv(fi_path).head(10).sort_values("importance")
                st.plotly_chart(
                    px.bar(fi, x="importance", y="feature", orientation="h", title="Top 10 features",
                           color_discrete_sequence=["#5aa0e0"]).update_layout(height=320, yaxis_title=""),
                    use_container_width=True,
                )
        if not by_store.empty:
            st.subheader("Last 30 days by store")
            st.dataframe(by_store.head(20), use_container_width=True, hide_index=True)

# -------------------------------------------------------------- data quality
with tabs[4]:
    pipeline = quality.get("pipeline", {})
    if not pipeline:
        st.info("Run the cleaning stage to generate a quality report.")
    else:
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Raw rows", f"{pipeline.get('raw_rows', 0):,}")
        c2.metric("Clean rows", f"{pipeline.get('clean_rows', 0):,}")
        c3.metric("Duplicates removed", f"{pipeline.get('duplicate_rows_removed', 0):,}")
        c4.metric("Rows retained", f"{pipeline.get('rows_retained_pct', 0)}%")

        rules = {key: value for key, value in pipeline.items() if isinstance(value, (int, float))}
        st.plotly_chart(
            px.bar(x=list(rules.keys()), y=list(rules.values()), title="Rows touched by each cleaning rule",
                   color_discrete_sequence=["#df5b42"])
            .update_layout(height=360, xaxis_title="", yaxis_title="rows"),
            use_container_width=True,
        )
        columns = pd.DataFrame(quality.get("columns", []))
        if not columns.empty:
            st.dataframe(columns, use_container_width=True, hide_index=True)
        md_path = REPORTS / "quality_report.md"
        if md_path.exists():
            with st.expander("Full data quality report"):
                st.markdown(md_path.read_text())
