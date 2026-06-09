"""SalaryScope TW dashboard.

Run:
    streamlit run dashboard/app.py
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pandas as pd
import plotly.express as px
import streamlit as st

DB_PATH = Path("data/processed/salary.db")

st.set_page_config(
    page_title="SalaryScope TW",
    page_icon="📊",
    layout="wide",
)


@st.cache_data(ttl=300)
def load_records() -> pd.DataFrame:
    if not DB_PATH.exists():
        return pd.DataFrame()
    with sqlite3.connect(DB_PATH) as conn:
        df = pd.read_sql_query(
            "SELECT source, role, company, location, yoe, skills, "
            "annual_low, annual_high, annual_mid, raw_text, posted_at, ref_url "
            "FROM salary_records WHERE annual_mid IS NOT NULL",
            conn,
        )
    return df


@st.cache_data(ttl=300)
def load_agg() -> pd.DataFrame:
    if not DB_PATH.exists():
        return pd.DataFrame()
    with sqlite3.connect(DB_PATH) as conn:
        return pd.read_sql_query("SELECT * FROM agg_by_role_yoe", conn)


def fmt_twd(v: float | int | None) -> str:
    if v is None or pd.isna(v):
        return "—"
    return f"NT$ {int(v):,}"


def page_overview(df: pd.DataFrame) -> None:
    st.header("Overview")
    st.caption("Aggregated salary signal from PTT Soft_Job + 104 software job postings.")

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Records", f"{len(df):,}")
    c2.metric("Median (annual)", fmt_twd(df["annual_mid"].median()))
    c3.metric("P25 / P75", f"{fmt_twd(df['annual_mid'].quantile(0.25))} / {fmt_twd(df['annual_mid'].quantile(0.75))}")
    c4.metric("Sources", " / ".join(sorted(df["source"].unique())))

    st.subheader("Salary distribution by role")
    sub = df[df["role"] != "other"].copy()
    fig = px.box(
        sub, x="role", y="annual_mid", points="suspectedoutliers",
        color="source",
        labels={"annual_mid": "Annual TWD", "role": "Role"},
    )
    fig.update_layout(yaxis_tickformat=",")
    st.plotly_chart(fig, use_container_width=True)

    st.subheader("Record counts")
    cc1, cc2 = st.columns(2)
    with cc1:
        st.bar_chart(df["role"].value_counts())
    with cc2:
        st.bar_chart(df["source"].value_counts())


def page_role_drilldown(df: pd.DataFrame) -> None:
    st.header("Role drill-down")
    roles = sorted(df["role"].unique())
    role = st.selectbox("Role", roles, index=roles.index("backend") if "backend" in roles else 0)
    yoe_range = st.slider("Years of experience (when disclosed)", 0, 15, (0, 15))
    sources = st.multiselect("Sources", sorted(df["source"].unique()),
                             default=list(sorted(df["source"].unique())))

    sub = df[df["role"] == role].copy()
    if sources:
        sub = sub[sub["source"].isin(sources)]
    yoe_mask = sub["yoe"].between(yoe_range[0], yoe_range[1])
    yoe_filtered = sub[yoe_mask | sub["yoe"].isna()]

    c1, c2, c3 = st.columns(3)
    c1.metric("Records", f"{len(yoe_filtered):,}")
    c2.metric("P50", fmt_twd(yoe_filtered["annual_mid"].median()))
    c3.metric("P25 / P75",
              f"{fmt_twd(yoe_filtered['annual_mid'].quantile(0.25))} / "
              f"{fmt_twd(yoe_filtered['annual_mid'].quantile(0.75))}")

    st.subheader("Annual TWD histogram")
    fig = px.histogram(yoe_filtered, x="annual_mid", nbins=30,
                       labels={"annual_mid": "Annual TWD"})
    fig.update_layout(xaxis_tickformat=",")
    st.plotly_chart(fig, use_container_width=True)

    st.subheader("Top companies (within filter)")
    by_co = (
        yoe_filtered.dropna(subset=["company"])
        .groupby("company")
        .agg(n=("annual_mid", "size"), median=("annual_mid", "median"))
        .sort_values("n", ascending=False)
        .head(15)
    )
    st.dataframe(by_co.style.format({"median": "{:,.0f}"}), use_container_width=True)

    st.subheader("Sample postings")
    show = yoe_filtered[["company", "raw_text", "annual_mid", "yoe", "source", "ref_url"]].head(30)
    st.dataframe(show.style.format({"annual_mid": "{:,.0f}"}), use_container_width=True)


def page_skills(df: pd.DataFrame) -> None:
    st.header("Skill demand & salary lift")
    rows = []
    for _, r in df.iterrows():
        if not r["skills"]:
            continue
        for s in str(r["skills"]).split(","):
            s = s.strip()
            if s:
                rows.append({"skill": s, "annual_mid": r["annual_mid"], "role": r["role"]})
    if not rows:
        st.info("No skill data parsed yet. Run `python -m processor.etl` after crawling.")
        return
    skills_df = pd.DataFrame(rows)
    agg = (
        skills_df.groupby("skill")
        .agg(mentions=("skill", "size"),
             median_annual=("annual_mid", "median"))
        .sort_values("mentions", ascending=False)
        .head(25)
        .reset_index()
    )

    fig = px.bar(agg, x="skill", y="mentions",
                 hover_data={"median_annual": ":,.0f"},
                 labels={"mentions": "Postings mentioning skill"})
    st.plotly_chart(fig, use_container_width=True)

    st.subheader("Median annual TWD by skill (top 25 by mentions)")
    fig2 = px.bar(agg.sort_values("median_annual", ascending=False),
                  x="skill", y="median_annual",
                  labels={"median_annual": "Median annual TWD"})
    fig2.update_layout(yaxis_tickformat=",")
    st.plotly_chart(fig2, use_container_width=True)

    st.dataframe(agg.style.format({"median_annual": "{:,.0f}"}), use_container_width=True)


def main() -> None:
    df = load_records()
    if df.empty:
        st.error(
            "No data found at `data/processed/salary.db`. "
            "Run the crawlers and ETL first:\n\n"
            "```\npython -m crawler.ptt_softjob --pages 30\n"
            "python -m crawler.job104 --pages 3\n"
            "python -m processor.etl\n```"
        )
        st.stop()

    st.sidebar.title("SalaryScope TW")
    st.sidebar.markdown(
        "Taiwan software-engineer salary intelligence.\n\n"
        "Sources: PTT Soft_Job · 104.com.tw"
    )
    page = st.sidebar.radio("Page", ["Overview", "Role drill-down", "Skill demand"])

    if page == "Overview":
        page_overview(df)
    elif page == "Role drill-down":
        page_role_drilldown(df)
    else:
        page_skills(df)

    st.sidebar.markdown("---")
    st.sidebar.caption(
        "MVP for BDA Final · noisy data flagged via cross-source comparison · "
        "salaries normalized to annual TWD."
    )


if __name__ == "__main__":
    main()
