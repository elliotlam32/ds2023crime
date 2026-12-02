#import packages
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
import seaborn as sns
import plotly.express as px
from ipywidgets import interact, Layout
import ipywidgets as widgets
from IPython.display import display, HTML
import plotly.graph_objects as go
import geopandas as gpd
import contextily as ctx

#pull api key
with open('carto_key.txt') as f:
    CARTO_KEY = f.read().strip()
carto_light = f"https://basemaps.cartocdn.com/light_all/{{z}}/{{x}}/{{y}}.png?key={CARTO_KEY}"
district_gdf = gpd.read_file('PoliceDistrictDec2012_20261112.geojson')  # read geojson file

#data cleaning
df = pd.read_csv('Crimes_-_2001_to_Present_20261110.csv')
df['Date'] = df['Date'].str[:10]
df['crimecol'] = df['Primary Type'].astype("category")
top_categories = df['Primary Type'].value_counts().nlargest(10).index
df.loc[~df['Primary Type'].isin(top_categories), "crimecol"] = "OTHER OFFENSE"
df.loc[df['Primary Type'].isin(top_categories), "crimecol"] = df['Primary Type']
df['month'] = df['Date'].str[:2]
df['month'] = df['month'].astype("str")
monthdict = {'01':'January','02':'February', '03':'March', '04':'April', '05':'May','06':'June', '07':'July', '08':'August','09':'September', '10':'October','11':'November','12':'December'}
df['month_name'] = df['month'].map(monthdict)

# the data stops partway through its last month (it was downloaded mid-month),
# so the line chart leaves that month off instead of showing a fake drop
last_date = pd.to_datetime(df['Date'], format='%m/%d/%Y').max()
PARTIAL_MONTH = (last_date.year, last_date.month)

import threading, time
import uvicorn
from IPython.display import IFrame
from matplotlib.figure import Figure   # build figures without pyplot (safe inside the server thread)
from shiny import App, ui, render, reactive
from shinywidgets import output_widget, render_plotly
from plotly.subplots import make_subplots
from faicons import icon_svg as icon

YEARS = [str(y) for y in range(2019, 2027)]
CRIMES = sorted(df["Primary Type"].dropna().unique())
DISTRICTS = ["All"] + [str(int(d)) for d in sorted(df["District"].dropna().unique())]
MONTHS = ["January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December"]
DEFAULTS = dict(year="2026", n=8, crime="THEFT", district="All")

# small helper: card header with a title on the left and an info popover on the right
def header_with_info(title, info):
    return ui.card_header(
        title,
        ui.popover(icon("circle-info"), info, title=title, placement="left"),
        class_="d-flex justify-content-between align-items-center",
    )

# small helper: KPI title with a clickable info icon; the popover text comes from the server
# (info_id is the name of a @render.text function, so the text can follow the dropdowns)
def kpi_title(title, info_id):
    return ui.span(
        title, " ",
        ui.popover(icon("circle-info"), ui.output_text(info_id), title=title, placement="bottom"),
    )

# UI
# seperate filters in global and 
app_ui = ui.page_sidebar(
    # inputs go in the sidebar
ui.sidebar(
    ui.h4("Global Filters", style="margin: 0;"),
    ui.input_select("year", "Year", YEARS, selected=DEFAULTS["year"]),
    ui.input_select("district", "District", DISTRICTS, selected=DEFAULTS["district"]),
    ui.h4("Specific Filters", style="margin: 0;"),
    ui.hr(style="margin: 0;"),
    ui.input_slider("n", "Top N crime types (pie chart)", 1, 14, DEFAULTS["n"]),
    ui.input_selectize("crime", "Crime type", CRIMES, selected=DEFAULTS["crime"]),
    ui.input_action_button("reset", "Reset filters"),
    open="desktop",
    gap="0.5rem",
),
    # outputs go in the main area
    # row 1: KPI value boxes (filtered by year and district), can we f-string some of this
    ui.layout_columns(
        ui.value_box(
            kpi_title("Arrest rate", "info_arrest"),
            ui.output_text("kpi_arrest"),
            showcase=icon("handcuffs", height = "0.9em"),
            max_height="150px",
        ),
        ui.value_box(kpi_title("Total incidents", "info_total"),
                    ui.output_text("kpi_total"),
                    showcase=icon("triangle-exclamation", height = "0.9em"),
                    max_height = "150px",
                    ),
        ui.value_box(kpi_title("Avg incidents / month", "info_month"), 
                     ui.output_text("kpi_month"),
                     showcase=icon("calendar-days", height = "0.9em"),
                    max_height = "150px",
                     ),
        ui.value_box(kpi_title("Domestic share", "info_domestic"), 
                     ui.output_text("kpi_domestic"),
                     showcase=icon("house", height = "0.9em"),
                     max_height = "150px",),
        fill=False,
    ),
    # row 2: pie + bar (6/12 and 6/12 of the width)
    ui.layout_columns(
        ui.card(
            header_with_info("Crime type breakdown",
                             "Top: the top N crime types for the selected year and district. Bottom: what's inside 'Other'. "
                             "Slices under 8% aren't labeled; hover over them to see the crime type."),
            output_widget("pie"),
            full_screen=True,
        ),
        ui.card(
            header_with_info("Arrest rate by crime type",
                             "Each bar is 100% of that crime type's incidents: red = ended in an arrest, "
                             "grey = no arrest. The number to the right is the total incident count. "
                             "Uses the selected year and district. Only crime types with at least 500 incidents "
                             "(50 when a single district is selected), sorted by arrest rate."),
            output_widget("bar"),
            full_screen=True,
        ),
        col_widths=[6, 6],
    ),
    # row 3: alluvial
    ui.card(
        header_with_info("Alluvial Diagram of Crimes",
                         "How incidents in the selected year and district flow from crime type to arrest "
                          "outcome to domestic status. Red = arrest made."),
        output_widget("alluvial"),
        full_screen=True,
    ),
    # row 4: map
    ui.card(
        header_with_info("Where it happened",
                         "Left: the whole city, with the selected district outlined. "
                         "Right: zoomed into the selected district."),
        ui.output_plot("map", height="600px"),
        full_screen=True,
    ),
    # row 5: heatmap table + line chart
    ui.layout_columns(
        ui.card(
            header_with_info("Monthly incidents by year",
                             "Incident counts for the selected crime type. Darker means more incidents."),
            ui.output_table("matrix"),
            full_screen=True,
        ),
        ui.card(
            header_with_info("Monthly trend",
                             "Incidents per month for the selected crime type, year and district."),
            output_widget("line"),
            full_screen=True,
        ),
        col_widths=[5, 7],
    ),

    title="Chicago Crime Dashboard",
    fillable=False,
)

# ---------------------------------------------------------------- server
def server(input, output, session):

    # reactive calcs: filtered data is computed once and shared by every output that uses it
    @reactive.calc
    def year_df():
        return df[df["Year"] == int(input.year())]

    @reactive.calc
    def district():
        d = input.district()
        return d if d == "All" else int(d)

    # year AND district filter: used by the KPIs, pie, bar and alluvial
    @reactive.calc
    def filtered_df():
        d = year_df()
        return d if district() == "All" else d[d["District"] == district()]

    # text like "2025" or "District 7, 2025" for chart titles
    @reactive.calc
    def where():
        return input.year() if district() == "All" else f"District {district()}, {input.year()}"

    # KPI value boxes
    @render.text
    def kpi_arrest():
        return f"{filtered_df()['Arrest'].mean() * 100:.1f}%"

    @render.text
    def kpi_total():
        return f"{len(filtered_df()):,}"

    # full months only: leave out the month the data stops partway through
    @reactive.calc
    def full_months_df():
        d = filtered_df()
        if int(input.year()) == PARTIAL_MONTH[0]:
            d = d[d["month"].astype(int) < PARTIAL_MONTH[1]]
        return d

    @render.text
    def kpi_month():
        d = full_months_df()
        return f"{len(d) / max(d['month'].nunique(), 1):,.0f}"

    @render.text
    def kpi_domestic():
        return f"{filtered_df()['Domestic'].mean() * 100:.1f}%"

    # KPI info popovers (f-strings, so they show the selected year and district)
    @reactive.calc
    def place():
        return "Chicago" if district() == "All" else f"District {district()}"

    @render.text
    def info_arrest():
        d = filtered_df()
        return (f"{int(d['Arrest'].sum()):,} of {len(d):,} incidents in {place()} during "
                f"{input.year()} ended in an arrest.")

    @render.text
    def info_total():
        return (f"Every reported incident in {place()} during {input.year()}, "
                f"all crime types combined.")

    @render.text
    def info_month():
        d = full_months_df()
        months = d["month"].nunique()
        text = (f"{len(d):,} incidents in {place()} over {months} months of {input.year()}, "
                f"divided by {months}.")
        if int(input.year()) == PARTIAL_MONTH[0]:
            text += (f" The data ends on {last_date:%B} {last_date.day}, {last_date.year}, so {MONTHS[PARTIAL_MONTH[1] - 1]} "
                     f"is left out because it isn't complete.")
        return text

    @render.text
    def info_domestic():
        d = filtered_df()
        return (f"{int(d['Domestic'].sum()):,} of {len(d):,} incidents in {place()} during "
                f"{input.year()} were flagged as domestic-related.")

    # pie charts
    @render_plotly
    def pie():
        year, n = input.year(), input.n()
        counts = filtered_df()["Primary Type"].value_counts()
        top, rest = counts.head(n).copy(), counts.iloc[n:]
        top["Other (combined)"] = rest.sum()

        # two pies stacked top/bottom
        fig = make_subplots(rows=2, cols=1, specs=[[{"type": "domain"}], [{"type": "domain"}]],
                            subplot_titles=[f"Top {n} types of crime ({where()})",
                                            f'Breakdown of "Other" ({where()})'],
                            vertical_spacing=0.08)
        for row, data in [(1, top), (2, rest)]:
            if not len(data):
                continue
            pct = data / data.sum() * 100
            # label slices of 8% or more; smaller slices get no text, but still show on hover
            text = [f"{name.title()}<br>{p:.1f}%" if p >= 8 else ""
                    for name, p in zip(data.index, pct)]
            colors = px.colors.sample_colorscale("RdPu_r", [i / max(len(data) - 1, 1) * 0.85
                                                            for i in range(len(data))])
            fig.add_trace(go.Pie(
                labels=[s.title() for s in data.index], values=data.values,
                text=text, textinfo="text", textposition="inside",
                insidetextorientation="horizontal",
                hovertemplate="<b>%{label}</b><br>%{value:,} incidents<br>%{percent}<extra></extra>",
                marker=dict(colors=colors, line=dict(color="white", width=1)),
                sort=False, direction="clockwise",
            ), row=row, col=1)
        fig.update_layout(height=650, showlegend=False, margin=dict(l=10, r=10, t=40, b=10))
        return fig

    # 100% stacked bar: arrest rate per crime type, with total counts to the right
    @render_plotly
    def bar():
        # a single district has far fewer incidents, so use a lower cutoff there
        min_total = 500 if district() == "All" else 50
        g = (filtered_df().groupby("Primary Type")["Arrest"]
                          .agg(total="size", arrests="sum")
                          .query("total >= @min_total"))
        g["rate"] = g["arrests"] / g["total"]
        g = g.sort_values("rate")   # Plotly draws the first row at the bottom, so highest rate ends up on top
        names = [s.title() for s in g.index]

        # put the % label inside whichever segment is bigger, so it always fits
        arrest_text = [f"{r:.0%}" if r >= 0.5 else "" for r in g["rate"]]
        other_text = [f"{r:.0%} arrested" if r < 0.5 else "" for r in g["rate"]]
        hover = [f"<b>{nm}</b><br>{a:,} of {t:,} incidents ended in an arrest ({r:.1%})"
                 for nm, a, t, r in zip(names, g["arrests"], g["total"], g["rate"])]

        fig = go.Figure([
            go.Bar(y=names, x=g["rate"], name="Arrest", orientation="h",
                   marker_color="crimson", text=arrest_text, textposition="inside",
                   insidetextanchor="end", textfont_color="white",
                   hovertext=hover, hoverinfo="text"),
            go.Bar(y=names, x=1 - g["rate"], name="No arrest", orientation="h",
                   marker_color="#d9d9d9", text=other_text, textposition="inside",
                   insidetextanchor="start", textfont_color="#333",
                   hovertext=hover, hoverinfo="text"),
        ])
        # total incident counts just to the right of each bar
        for nm, t in zip(names, g["total"]):
            fig.add_annotation(x=1.01, y=nm, text=f"{t:,}", showarrow=False,
                               xanchor="left", font=dict(size=11, color="#555"))
        fig.add_annotation(x=1.01, y=1.0, yref="paper", yanchor="bottom", text="<b>Incidents</b>",
                           showarrow=False, xanchor="left", font=dict(size=11, color="#555"))
        fig.update_layout(
            barmode="stack", height=max(400, 28 * len(g) + 120), bargap=0.25,
            xaxis=dict(range=[0, 1.15], tickvals=[0, 0.25, 0.5, 0.75, 1],
                       tickformat=".0%", title="Share of incidents"),
            legend=dict(orientation="h", y=1.02, yanchor="bottom", x=0),
            margin=dict(l=10, r=10, t=50, b=40),
            yaxis=dict(tickfont=dict(size=10)),
        )
        fig.update_traces(textfont_size=11, cliponaxis=False)
        return fig

    # two-panel map
    @render.plot
    def map():
        year, crime, dist = input.year(), input.crime(), district()
        city = year_df()[year_df()["Primary Type"] == crime]
        if dist == "All":
            local, selected = city, district_gdf
        else:
            local = city[city["District"] == dist]
            selected = district_gdf[district_gdf["dist_num"].astype(int) == dist]

        fig = Figure(figsize=(14, 7))
        ax0, ax1 = fig.subplots(1, 2)
        for ax, pts, frame, size, alpha in [(ax0, city, district_gdf, 0.7, 0.08),
                                            (ax1, local, selected, 1.2, 0.5)]:
            district_gdf.boundary.plot(ax=ax, color="grey", linewidth=0.5)
            selected.boundary.plot(ax=ax, color="black", linewidth=2)
            ax.scatter(pts["Longitude"], pts["Latitude"], s=size, alpha=alpha, color="crimson")
            minx, miny, maxx, maxy = frame.total_bounds
            ax.set_xlim(minx - 0.01, maxx + 0.01)
            ax.set_ylim(miny - 0.01, maxy + 0.01)
            ctx.add_basemap(ax, crs="EPSG:4326", source=carto_light,
                            attribution="© OpenStreetMap contributors © CARTO")
            ax.set_axis_off()
        ax0.set_title(f"{crime.title()} in Chicago, {year}")
        ax1.set_title(f"{crime.title()} in all districts, {year}" if dist == "All"
                      else f"{crime.title()} in District {dist}, {year}")
        fig.tight_layout()
        return fig

    # month x year heatmap table (a styled DataFrame)
    @render.table
    def matrix():
        wide = (df[df["Primary Type"] == input.crime()]
                  .pivot_table(index="month_name", columns="Year", values="ID", aggfunc="count")
                  .reindex(MONTHS))
        wide.index.name = None
        wide.columns = wide.columns.astype(str)
        past = [c for c in wide.columns if c != "2026"]
        styled = (wide.style
                      .format("{:,.0f}", na_rep="–")
                      .background_gradient(cmap="PuRd", subset=past, axis=None))
        if "2026" in wide.columns:   # 2026 is a partial year, so give it its own color scale
            styled = styled.background_gradient(cmap="PuRd", subset=["2026"])
        return styled

    # line chart
    @render_plotly
    def line():
        crime, year = input.crime(), int(input.year())
        d = filtered_df()   # already filtered to the selected year and district
        counts = (d[d["Primary Type"] == crime]["month"].astype(int)
                    .value_counts()
                    .reindex(range(1, 13), fill_value=0))   # months with no incidents show as 0
        if year == PARTIAL_MONTH[0]:                         # drop the partial month and anything after it
            counts = counts[counts.index < PARTIAL_MONTH[1]]
        counts = counts.rename_axis("month").reset_index(name="count")

        fig = px.line(counts, x="month", y="count", markers=True,
                      title=f"{crime.title()} per month ({where()})")
        fig.update_traces(line_color="crimson")
        fig.update_xaxes(tickmode="array", tickvals=list(range(1, 13)),
                         ticktext=[m[:3] for m in MONTHS], title="Month", range=[0.5, 12.5])
        fig.update_yaxes(title="Number of incidents", rangemode="tozero")
        return fig

    # alluvial
    @render_plotly
    def alluvial():
        agg = (filtered_df().groupby(["crimecol", "Arrest", "Domestic"], observed=True)
                        .size().reset_index(name="count"))
        fig = go.Figure(go.Parcats(
            dimensions=[
                {"label": "Crime",    "values": agg["crimecol"]},
                {"label": "Arrest",   "values": agg["Arrest"]},
                {"label": "Domestic", "values": agg["Domestic"]},
            ],
            counts=agg["count"],
            line={"color": agg["Arrest"].astype(int),
                  "colorscale": [[0, "steelblue"], [1, "crimson"]],
                  "shape": "hspline"},
        ))
        fig.update_layout(height=450, margin=dict(l=150, r=40, t=30, b=20))
        return fig

    # reset button puts every input back to its default
    @reactive.effect
    @reactive.event(input.reset)
    def _reset():
        ui.update_select("year", selected=DEFAULTS["year"])
        ui.update_slider("n", value=DEFAULTS["n"])
        ui.update_selectize("crime", selected=DEFAULTS["crime"])
        ui.update_select("district", selected=DEFAULTS["district"])

app = App(app_ui, server)

if __name__ == "__main__":
    from shiny import run_app
    PORT = 8000
    print(f"Dashboard running at http://127.0.0.1:{PORT}")
    run_app(app, port=PORT, launch_browser=True)