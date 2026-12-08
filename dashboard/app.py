"""Dash dashboard: answers the question from the DuckDB warehouse (read-only).

    python dashboard/app.py          then open http://127.0.0.1:8050

How far did electricity generation per person fall in Lebanon after 2019, how much of the
gap did solar fill, and how does Lebanon compare with Jordan, Egypt, Turkey and Cyprus?
"""
import sys
from pathlib import Path

import plotly.graph_objects as go
from dash import Dash, Input, Output, dash_table, dcc, html

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import config  # noqa: E402
from src.load.warehouse import read_sql  # noqa: E402

DB = config.DB_PATH

# Colours follow the entity, never its rank (validated for colour-vision deficiency).
COUNTRY_COLORS = {"Lebanon": "#257de0", "Jordan": "#f47230", "Egypt": "#00b894",
                  "Turkey": "#f2a600", "Cyprus": "#ee7fac"}
MIX_ORDER = ["Coal", "Oil", "Gas", "Hydro", "Wind", "Solar", "Other"]
MIX_COLORS = {"Coal": "#6a4ce2", "Oil": "#f47230", "Gas": "#257de0", "Hydro": "#00b894",
              "Wind": "#008a17", "Solar": "#f2a600", "Other": "#ee7fac"}
TEXT, MUTED, GRID = "#191919", "#666666", "#ececec"
FONT = "Inter, Segoe UI, Helvetica, Arial, sans-serif"


def load_data():
    cy = read_sql(DB, """
        SELECT c.country_name, c.iso3, y.year, y.period, f.*
        FROM fact_country_year f
        JOIN dim_country c USING (country_key)
        JOIN dim_year y USING (year_key)
        ORDER BY c.country_name, y.year""")
    mix = read_sql(DB, """
        SELECT c.country_name, y.year,
               CASE WHEN s.source_code IN ('nuclear', 'biofuel', 'other_renewable')
                    THEN 'Other' ELSE s.source_name END AS source,
               SUM(g.generation_twh) AS twh,
               SUM(g.share_of_generation_pct) AS share
        FROM fact_generation g
        JOIN dim_country c USING (country_key)
        JOIN dim_year y USING (year_key)
        JOIN dim_energy_source s USING (source_key)
        GROUP BY ALL ORDER BY 1, 2""")
    runs = read_sql(DB, "SELECT * FROM run_log WHERE status = 'success' "
                        "ORDER BY finished_at DESC LIMIT 1")
    return cy, mix, runs


CY, MIX, RUNS = load_data()
COUNTRIES = list(COUNTRY_COLORS)
YEARS = sorted(CY["year"].unique())
MIN_YEAR, MAX_YEAR = int(min(YEARS)), int(max(YEARS))


def base_layout(fig, title, y_title, height=360):
    fig.update_layout(
        title={"text": title, "x": 0, "font": {"size": 15, "color": TEXT}},
        font={"family": FONT, "color": MUTED, "size": 12},
        plot_bgcolor="white", paper_bgcolor="white", height=height,
        margin={"l": 56, "r": 24, "t": 56, "b": 40},
        legend={"orientation": "h", "y": -0.18, "x": 0},
        hovermode="x unified",
    )
    fig.update_xaxes(showgrid=False, linecolor="#cccccc", ticks="outside", tickcolor="#cccccc")
    fig.update_yaxes(title=y_title, gridcolor=GRID, zeroline=True, zerolinecolor="#cccccc")
    return fig


def kpi(label, value, note):
    return html.Div(className="kpi", children=[
        html.Div(label, className="kpi-label"),
        html.Div(value, className="kpi-value"),
        html.Div(note, className="kpi-note"),
    ])


def lebanon_kpis():
    lb = CY[CY["iso3"] == config.FOCUS_COUNTRY].set_index("year")
    latest = int(lb["generation_per_capita_kwh"].dropna().index.max())
    base = config.BASELINE_YEAR
    lmix = MIX[(MIX["country_name"] == "Lebanon") & (MIX["year"] == latest)].set_index("source")
    solar_share = lmix["share"].get("Solar", 0.0)
    return [
        kpi(f"Lebanon, kWh per person {base}", f"{lb.at[base, 'generation_per_capita_kwh']:,.0f}",
            "last year before the crisis"),
        kpi(f"Lebanon, kWh per person {latest}", f"{lb.at[latest, 'generation_per_capita_kwh']:,.0f}",
            f"{lb.at[latest, 'change_vs_baseline_pct']:+.0f}% vs {base}"),
        kpi(f"Solar share of generation {latest}", f"{solar_share:.0f}%",
            f"{lmix['twh'].get('Solar', 0):.2f} TWh of {lmix['twh'].sum():.2f} TWh"),
        kpi("Lost generation replaced by solar", f"{lb.at[latest, 'solar_gap_fill_pct']:.0f}%",
            f"new solar since {base} / generation lost since {base}"),
    ]


app = Dash(__name__, title="Lebanon electricity collapse")
app.index_string = app.index_string.replace("</head>", """<style>
body{margin:0;background:#f7f7f7;font-family:Inter,Segoe UI,Helvetica,Arial,sans-serif;color:#191919}
.wrap{max-width:1200px;margin:0 auto;padding:24px}
h1{font-size:24px;margin:0 0 4px} .sub{color:#666;margin:0 0 18px;font-size:14px;line-height:1.45}
.kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:16px}
.kpi{background:#fff;border:1px solid #e5e5e5;border-radius:8px;padding:14px 16px}
.kpi-label{font-size:12px;color:#666} .kpi-value{font-size:28px;font-weight:600;margin:4px 0}
.kpi-note{font-size:12px;color:#666}
.filters{display:flex;gap:28px;align-items:flex-end;background:#fff;border:1px solid #e5e5e5;
 border-radius:8px;padding:12px 16px;margin-bottom:16px;flex-wrap:wrap}
.filters label{font-size:12px;color:#666;display:block;margin-bottom:4px}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:16px}
.card{background:#fff;border:1px solid #e5e5e5;border-radius:8px;padding:8px}
.foot{color:#666;font-size:12px;margin-top:16px;line-height:1.5}
</style></head>""")

app.layout = html.Div(className="wrap", children=[
    html.H1("Lebanon's electricity collapse and the shift to solar"),
    html.P("How far did electricity generation per person fall in Lebanon after the 2019 crisis, "
           "how much of the gap did solar fill, and how does Lebanon compare with its neighbours? "
           "Sources: Our World in Data energy dataset (Ember, Energy Institute) and World Bank "
           "Indicators API. CC BY 4.0.", className="sub"),
    html.Div(lebanon_kpis(), className="kpis"),
    html.Div(className="filters", children=[
        html.Div([html.Label("Countries"),
                  dcc.Checklist(id="countries", options=COUNTRIES, value=COUNTRIES, inline=True,
                                inputStyle={"marginRight": "4px", "marginLeft": "10px"})]),
        html.Div(style={"width": "380px"}, children=[
            html.Label("Years (the last year also drives the comparison bar chart)"),
            dcc.RangeSlider(id="years", min=MIN_YEAR, max=MAX_YEAR, step=1,
                            value=[MIN_YEAR, MAX_YEAR],
                            marks={y: str(y) for y in range(MIN_YEAR, MAX_YEAR + 1, 5)},
                            tooltip={"placement": "bottom"})]),
        html.Div(style={"width": "170px"}, children=[
            html.Label("Country for the mix charts"),
            dcc.Dropdown(id="mix-country", options=COUNTRIES, value="Lebanon", clearable=False)]),
        html.Div([html.Label("Energy mix as"),
                  dcc.RadioItems(id="mix-unit", options=["TWh", "% of generation"], value="TWh",
                                 inline=True, inputStyle={"marginRight": "4px", "marginLeft": "10px"})]),
    ]),
    html.Div(className="grid", children=[
        html.Div(dcc.Graph(id="per-capita", config={"displaylogo": False}), className="card"),
        html.Div(dcc.Graph(id="change", config={"displaylogo": False}), className="card"),
        html.Div(dcc.Graph(id="mix", config={"displaylogo": False}), className="card"),
        html.Div(dcc.Graph(id="access", config={"displaylogo": False}), className="card"),
    ]),
    html.H3("Data table (fact_country_year)", style={"fontSize": "15px", "marginTop": "20px"}),
    dash_table.DataTable(id="table", page_size=10, sort_action="native",
                         style_cell={"fontFamily": FONT, "fontSize": 12, "padding": "4px 8px"},
                         style_header={"fontWeight": "600", "backgroundColor": "#f2f2f2"}),
    html.Div(className="foot", children=[
        f"Warehouse: {Path(DB).name}. ",
        (f"Last successful pipeline run: {RUNS['finished_at'].iloc[0]:%Y-%m-%d %H:%M}. "
         if len(RUNS) else ""),
        "kWh per person = generation (TWh) x 1e9 / World Bank population. "
        "Generation covers what Ember and the Energy Institute report for each country; "
        "Lebanon's private diesel generators are largely not measured.",
    ]),
])


@app.callback(Output("per-capita", "figure"), Output("change", "figure"), Output("table", "data"),
              Output("table", "columns"), Input("countries", "value"), Input("years", "value"))
def update_comparison(countries, years):
    countries = countries or []
    lo, hi = years
    d = CY[CY["country_name"].isin(countries) & CY["year"].between(lo, hi)]

    fig1 = go.Figure()
    for name in COUNTRIES:  # fixed order: colours never repaint when the filter changes
        s = d[d["country_name"] == name]
        if s.empty:
            continue
        fig1.add_trace(go.Scatter(
            x=s["year"], y=s["generation_per_capita_kwh"], name=name, mode="lines",
            line={"color": COUNTRY_COLORS[name], "width": 3 if name == "Lebanon" else 2},
            hovertemplate=f"{name}: %{{y:,.0f}} kWh<extra></extra>"))
    if lo <= config.BASELINE_YEAR <= hi:
        fig1.add_vline(x=config.BASELINE_YEAR, line_dash="dot", line_color="#999999",
                       annotation_text="2019: crisis begins", annotation_position="top left",
                       annotation_font_color=MUTED)
    base_layout(fig1, "Electricity generation per person", "kWh per person")

    # each country's latest year up to the slider's end (Lebanon has no 2025 row yet)
    last = (d.dropna(subset=["change_vs_baseline_pct"]).sort_values("year")
            .groupby("iso3").tail(1).sort_values("change_vs_baseline_pct"))
    fig2 = go.Figure(go.Bar(
        x=last["change_vs_baseline_pct"], y=last["country_name"] + " (" + last["year"].astype(str) + ")",
        orientation="h", marker={"color": [COUNTRY_COLORS[c] for c in last["country_name"]],
                                 "cornerradius": 4},
        text=[f"{v:+.0f}%" for v in last["change_vs_baseline_pct"]], textposition="outside",
        textfont={"color": TEXT}, cliponaxis=False,
        hovertemplate="%{y}: %{x:+.1f}% vs 2019<extra></extra>"))
    base_layout(fig2, f"Change in kWh per person since 2019 (latest year up to {hi})",
                None).update_xaxes(title="% change vs 2019", gridcolor=GRID, showgrid=True,
                                   zeroline=True, zerolinecolor="#999999")
    fig2.update_yaxes(gridcolor="rgba(0,0,0,0)")
    if not last.empty:  # room for the value labels on both sides of zero
        lo_x, hi_x = last["change_vs_baseline_pct"].min(), last["change_vs_baseline_pct"].max()
        span = max(hi_x, 0) - min(lo_x, 0)
        fig2.update_xaxes(range=[min(lo_x, 0) - 0.18 * span, max(hi_x, 0) + 0.12 * span])
    fig2.update_layout(hovermode="closest", showlegend=False, margin={"l": 120, "r": 48})

    table = d[["country_name", "year", "period", "total_generation_twh", "population",
               "generation_per_capita_kwh", "change_vs_baseline_pct", "solar_gap_fill_pct",
               "electricity_access_pct", "gdp_growth_pct"]].round(2)
    columns = [{"name": c, "id": c} for c in table.columns]
    return fig1, fig2, table.to_dict("records"), columns


@app.callback(Output("mix", "figure"), Output("access", "figure"),
              Input("mix-country", "value"), Input("mix-unit", "value"), Input("years", "value"))
def update_mix(country, unit, years):
    lo, hi = years
    m = MIX[(MIX["country_name"] == country) & MIX["year"].between(lo, hi)]
    col = "twh" if unit == "TWh" else "share"
    fig3 = go.Figure()
    for src in MIX_ORDER:
        s = m[m["source"] == src]
        if s.empty or s[col].fillna(0).abs().sum() == 0:
            continue
        fig3.add_trace(go.Scatter(
            x=s["year"], y=s[col], name=src, mode="lines", stackgroup="one",
            line={"width": 0.5, "color": "white"}, fillcolor=MIX_COLORS[src],
            hovertemplate=f"{src}: %{{y:.2f}}{' TWh' if col == 'twh' else '%'}<extra></extra>"))
    base_layout(fig3, f"Energy mix of electricity generation, {country}",
                "TWh" if col == "twh" else "% of generation")

    c = CY[(CY["country_name"] == country) & CY["year"].between(lo, hi)].set_index("year")
    fig4 = go.Figure()
    base = config.BASELINE_YEAR
    if base in c.index:
        supply = c["generation_per_capita_kwh"] / c.at[base, "generation_per_capita_kwh"] * 100
        access = c["electricity_access_pct"] / c.at[base, "electricity_access_pct"] * 100
        fig4.add_trace(go.Scatter(x=c.index, y=access, name="Access to electricity (World Bank)",
                                  mode="lines", line={"color": "#6a4ce2", "width": 2, "dash": "dash"},
                                  hovertemplate="Access: %{y:.0f}<extra></extra>"))
        fig4.add_trace(go.Scatter(x=c.index, y=supply, name="Generation per person (OWID)",
                                  mode="lines", line={"color": COUNTRY_COLORS[country], "width": 3},
                                  hovertemplate="Generation per person: %{y:.0f}<extra></extra>"))
    base_layout(fig4, f"Access says connected, supply says otherwise: {country} (2019 = 100)",
                "index, 2019 = 100")
    return fig3, fig4


if __name__ == "__main__":
    app.run(debug=False, host="127.0.0.1", port=8050)
