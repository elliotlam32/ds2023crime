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
# keep the time of day for the hour x weekday heatmap, then trim Date to MM/DD/YYYY
_dt = pd.to_datetime(df['Date'], format='%m/%d/%Y %I:%M:%S %p')
df['hour'] = _dt.dt.hour
df['weekday'] = _dt.dt.dayofweek   # 0 = Monday
del _dt
df['Date'] = df['Date'].str[:10]
df['month'] = df['Date'].str[:2]
df['month'] = df['month'].astype("str")

# the data stops partway through its last month (it was downloaded mid-month),
# so the line chart leaves that month off instead of showing a fake drop
last_date = pd.to_datetime(df['Date'], format='%m/%d/%Y').max()
PARTIAL_MONTH = (last_date.year, last_date.month)
LAST_DATE_TEXT = f"{last_date:%B} {last_date.day}, {last_date.year}"
# month*100 + day, so the partial year can be compared to the SAME stretch of the year before
df['md'] = df['Date'].str[:2].astype(int) * 100 + df['Date'].str[3:5].astype(int)
LAST_MD = last_date.month * 100 + last_date.day

# yearly arrest and domestic rates (%), city-wide and per district, for "highest/lowest since" notes
YEARLY_CITY = df.groupby("Year")[["Arrest", "Domestic"]].mean() * 100
YEARLY_DISTRICT = df.groupby(["District", "Year"])[["Arrest", "Domestic"]].mean() * 100

import threading, time
import calendar, math
import uvicorn
from IPython.display import IFrame
from matplotlib.figure import Figure   # build figures without pyplot (safe inside the server thread)
from shiny import App, ui, render, reactive
from shinywidgets import output_widget, render_plotly
from plotly.subplots import make_subplots
from faicons import icon_svg as icon

# ---------------------------------------------------------------- color palette
# each color means ONE thing everywhere on the dashboard:
ARREST = "crimson"     # an arrest was made
BASE = "#bdbdbd"       # everything else / the comparison: no arrest, other districts
REF = "#555555"        # city-wide reference values (dotted lines)
SELECT = "#1f4e79"     # whatever the user selected (district line, chosen crime type)
CATEGORY_SCALE = "Purples_r"   # crime-type slices in the pie chart
COUNT = "#6a51a3"              # how many incidents (bars of counts), same purple family as the pie
COUNT_SCALE = [[0, "#f2f0f7"], [1, COUNT]]   # shaded district map and heatmap of incident counts

# ---------------------------------------------------------------- lookups
# Chicago police district names, so the dropdown means something to non-locals
DISTRICT_NAMES = {
    1: "Central", 2: "Wentworth", 3: "Grand Crossing", 4: "South Chicago", 5: "Calumet",
    6: "Gresham", 7: "Englewood", 8: "Chicago Lawn", 9: "Deering", 10: "Ogden",
    11: "Harrison", 12: "Near West", 14: "Shakespeare", 15: "Austin", 16: "Jefferson Park",
    17: "Albany Park", 18: "Near North", 19: "Town Hall", 20: "Lincoln", 22: "Morgan Park",
    24: "Rogers Park", 25: "Grand Central",
}
# districts 31 and 61 have very few incidents (tens to a few hundred a year vs. thousands),
# so they are left out of the dropdown and the district averages; city totals still include them
EXCLUDED_DISTRICTS = [31, 61]
REAL_DISTRICTS = [d for d in sorted(df["District"].dropna().unique().astype(int))
                  if d not in EXCLUDED_DISTRICTS]

WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
WEEKDAYS_FULL = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
HOUR_LABELS = (["12am"] + [f"{h}am" for h in range(1, 12)] + ["12pm"] + [f"{h}pm" for h in range(1, 12)])

YEARS = {str(y): str(y) for y in range(2019, 2027)}
YEARS[str(PARTIAL_MONTH[0])] = f"{PARTIAL_MONTH[0]} (partial: through {last_date:%b} {last_date.day})"
CRIMES = sorted(df["Primary Type"].dropna().unique())
ALL_CRIMES = "ALL"
CRIME_CHOICES = {ALL_CRIMES: "All crime types", **{c: c.title() for c in CRIMES}}
DISTRICTS = {"All": "All of Chicago"}
DISTRICTS.update({str(d): f"District {d} – {DISTRICT_NAMES.get(d, 'Unnamed')}" for d in REAL_DISTRICTS})
MONTHS = ["January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December"]
DEFAULTS = dict(year="2026", n=8, crime="THEFT", district="All")

# plain-English definitions for the terms used on the dashboard
GLOSSARY = {
    "Arrest": "Someone was arrested for the incident. It does not mean they were charged or convicted.",
    "Domestic": "Police flagged the incident as involving family or household members, "
                "or current or former partners.",
    "Theft": "Taking property without force and without breaking in (e.g. shoplifting, pickpocketing).",
    "Battery": "Physically hurting someone, or insulting or provoking physical contact.",
    "Assault": "Threatening someone so they fear being hurt, without physical contact.",
    "Criminal Damage": "Vandalism: deliberately damaging or destroying property such as cars or buildings.",
    "Motor Vehicle Theft": "Stealing, or trying to steal, a car, truck or motorcycle.",
    "Deceptive Practice": "Fraud and scams, such as identity theft, credit card fraud and bad checks.",
    "Other Offense": "A police catch-all category, e.g. phone harassment or violating an order of protection.",
    "Burglary": "Entering a building, home or garage without permission to commit a crime inside.",
    "Robbery": "Taking property directly from a person by force or threat of force.",
    "Weapons Violation": "Illegally carrying, owning or using a gun or other weapon.",
    "Narcotics": "Possessing, selling or making illegal drugs.",
    "Criminal Trespass": "Entering or staying on property after being told not to.",
    "Public Peace Violation": "Disturbing the peace, e.g. disorderly conduct or making threats.",
    "Interference With Public Officer": "Resisting, obstructing or lying to a police officer.",
}


# small helper: card header with a title on the left and an info popover on the right
def header_with_info(title, info, new=False):
    return ui.card_header(
        ui.span(title, ui.span("New", class_="badge bg-warning text-dark ms-2") if new else None),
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

# small helper: one KPI value box: the number, its change vs. last year, and one line of context
def kpi_box(title, name, showcase):
    return ui.value_box(
        kpi_title(title, f"info_{name}"),
        ui.output_text(f"kpi_{name}"),
        ui.p(ui.output_text(f"chg_{name}", inline=True), class_="small mb-0 fw-semibold"),
        ui.p(ui.output_text(f"ctx_{name}", inline=True), class_="small mb-0"),
        showcase=icon(showcase, height="0.9em"),
        # no max height, so the change and context lines are never cut off;
        # the min height keeps all four boxes the same size
        min_height="220px",
    )

# small helper: "▲ 3.2% vs. 2025" style change text
def change_text(new, old, label, kind="pct"):
    if old is None or (kind == "pct" and old == 0):
        return "No earlier year to compare"
    # rates change in percentage points; counts change in percent
    diff = round(new - old, 1) if kind == "pts" else round((new - old) / old * 100, 1)
    if diff == 0:
        return f"No change vs. {label}"
    arrow = "▲" if diff > 0 else "▼"
    return f"{arrow} {abs(diff):.1f}{' pts' if kind == 'pts' else '%'} vs. {label}"

# small helper: "Lowest since 2019" style note from a yearly series (index = year)
def rank_note(series, year, what):
    s = series.loc[:year]
    if len(s) < 2:
        return f"{what}: first year in the data"
    if s[year] == s.max():
        return f"Highest {what} since {s.index.min()}"
    if s[year] == s.min():
        return f"Lowest {what} since {s.index.min()}"
    return f"{s.index.min()}–{year} range: {s.min():.1f}%–{s.max():.1f}%"

# small helper: "1st", "2nd", "23rd"
def ordinal(n):
    return f"{n}{'th' if 11 <= n % 100 <= 13 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"

# small helper: a section heading on the dashboard (one per research question)
def section(title):
    return ui.h3(title, class_="mt-4 mb-1")

# small helper: "A, B and C"
def join_names(names):
    names = list(names)
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]

# small helper: drop the month the data stops partway through
def full_months(d, year):
    return d[d["month"].astype(int) < PARTIAL_MONTH[1]] if year == PARTIAL_MONTH[0] else d

data_note = ui.p(
    ui.tags.b("About the data: "),
    "City of Chicago Data Portal, “Crimes – 2001 to Present”, 2019 onward, downloaded November 10, 2026. "
    "These are incidents reported to the Chicago Police Department, not every crime that happens, "
    "and records can be revised after the fact. "
    f"The latest year is incomplete: the data ends on {LAST_DATE_TEXT}. "
    "Districts 31 and 61 have very few incidents, so they are left out of the district list and "
    "the district averages, but they are still counted in city-wide totals.",
    class_="small text-muted",
)

# ---------------------------------------------------------------- About page
# TEMPORARY placeholder blocks: replace the grey dashed boxes with real content.
PLACEHOLDER_STYLE = ("border: 2px dashed #bdbdbd; border-radius: 6px; padding: 0.75rem 1rem; "
                     "color: #666; background: #fafafa;")

def placeholder(label, *hints):
    return ui.div(
        ui.tags.b(f"PLACEHOLDER: {label}"),
        ui.tags.ul(*[ui.tags.li(h) for h in hints], class_="small mb-0 mt-1") if hints else None,
        style=PLACEHOLDER_STYLE,
    )

# header at the top of the page: title, intro, dataset, goals and research questions
about_header = ui.div(
    ui.h1("Chicago Crime Dashboard", class_="mb-0"),
    ui.p("Reported crime in Chicago, 2019–2026", class_="lead text-muted mb-3"),
    placeholder("one-paragraph introduction", "What this dashboard is for and who it's for"),
    ui.layout_columns(
        ui.card(
            ui.card_header("About the dataset"),
            placeholder("dataset overview",
                        "Source: City of Chicago Data Portal, 'Crimes – 2001 to Present' "
                        "(filtered to 2019 onward, downloaded Nov 10, 2026)",
                        "What it contains: one row per incident reported to Chicago Police "
                        f"(about {len(df):,} rows, ending {LAST_DATE_TEXT})",
                        "Key variables: date, crime type, arrest, domestic, police district, "
                        "location (latitude/longitude)",
                        "Limitations: reported crime only; 2026 is a partial year"),
        ),
        ui.card(
            ui.card_header("Project goals and research questions"),
            placeholder("project goal statement", "One or two sentences on what you set out to learn"),
            ui.tags.ol(
                ui.tags.li("Which types of crime are committed most?"),
                ui.tags.li("Which types of crime are most likely to end in an arrest?"),
                ui.tags.li("Where does crime happen in Chicago?"),
                ui.tags.li("How do crime counts change throughout the year?"),
                class_="mt-3 mb-0",
            ),
        ),
        col_widths=[6, 6],
    ),
    class_="about-header",
)

# ---------------------------------------------------------------- Dashboard (under the header)
dashboard_page = ui.layout_sidebar(
    # filters sit next to the charts they control, below the header
    ui.sidebar(
        ui.h4("Global Filters", style="margin: 0;"),
        ui.input_select("year", "Year", YEARS, selected=DEFAULTS["year"]),
        ui.input_select("district", "District", DISTRICTS, selected=DEFAULTS["district"]),
        # police district key, right under the control it explains (collapsed to save space)
        ui.accordion(
            ui.accordion_panel("Police district key", ui.output_ui("district_key")),
            open=False,
        ),
        ui.h4("Specific Filters", style="margin: 0;"),
        ui.hr(style="margin: 0;"),
        ui.input_slider("n", "Number of crime types", 1, 14, DEFAULTS["n"]),
        ui.input_selectize("crime", "Crime type", CRIME_CHOICES, selected=DEFAULTS["crime"]),
        ui.input_action_button("reset", "Reset filters"),
        open="desktop",
        gap="0.5rem",
        width=300,
    ),
    # outputs go in the main area
    # row 1: KPI value boxes (filtered by year and district), each with a comparison underneath
    ui.layout_columns(
        kpi_box("Arrest rate", "arrest", "handcuffs"),
        kpi_box("Total incidents", "total", "triangle-exclamation"),
        kpi_box("Avg incidents / month", "month", "calendar-days"),
        kpi_box("Domestic share", "domestic", "house"),
        fill=False,
    ),
    # ================= Q1
    section("1. Which types of crime are committed most?"),
    ui.layout_columns(
        ui.card(
            header_with_info("Which crimes are most common?",
                             "Top: the top N crime types for the selected year and district. Bottom: what's inside 'Other'. "
                             "Slices under 8% aren't labeled; hover over them to see the crime type. "
                             "The crime type picked in the sidebar is pulled out and outlined in blue."),
            output_widget("pie"),
            full_screen=True,
        ),
        ui.card(
            header_with_info("Which crimes are most common? (bar version)",
                             "The same top N crime types as the pie, as a sorted bar chart so sizes are easy to "
                             "compare. The number is the incident count; ▲/▼ is the change vs. last year "
                             "(vs. the same stretch of last year for the partial year). The crime type picked "
                             "in the sidebar is blue.", new=True),
            output_widget("count_bar"),
            full_screen=True,
        ),
        col_widths=[6, 6],
    ),
    # ================= Q2
    section("2. Which types of crime are most likely to end in an arrest?"),
    ui.layout_columns(
        ui.card(
            header_with_info("Which crimes most often end in an arrest?",
                             "Each bar is 100% of that crime type's incidents: red = an arrest was made, "
                             "grey = no arrest. The number to the right is the total incident count. "
                             "The bold rows at the top show all crimes combined, for all of Chicago and "
                             "(when a district is selected) for that district, as a baseline. "
                             "Uses the selected year and district. Only crime types with at least 500 incidents "
                             "(50 when a single district is selected), sorted by arrest rate. "
                             "The crime type picked in the sidebar is shown in bold blue."),
            output_widget("bar"),
            full_screen=True,
        ),
        ui.card(
            header_with_info("Do arrest rates differ by district?",
                             "Share of incidents of the selected crime type that ended in an arrest, in each "
                             "police district, for the selected year. The selected district is outlined in blue. "
                             "Hover for the district name and counts.", new=True),
            output_widget("district_arrest"),
            full_screen=True,
        ),
        col_widths=[6, 6],
    ),
    ui.card(
        header_with_info("Are arrests becoming more or less common?",
                         "Red: arrest rate for the selected crime type in each year, for the selected district "
                         "(or all of Chicago). Grey dashed: all crime types combined. The selected year has a "
                         "larger marker. 2026 is a partial year.", new=True),
        output_widget("arrest_trend"),
        full_screen=True,
    ),
    # ================= Q3
    section("3. Where does crime happen in Chicago?"),
    ui.card(
        header_with_info("Where it happened",
                         "Left: the whole city, with the selected district outlined. "
                         "Right: zoomed into the selected district."),
        ui.output_plot("map", height="600px"),
        full_screen=True,
    ),
    ui.layout_columns(
        ui.card(
            header_with_info("Which districts have the most incidents?",
                             "Number of incidents of the selected crime type in each police district for the "
                             "selected year, busiest at the top. ▲/▼ is the change vs. last year (vs. the same "
                             "stretch of last year for the partial year). The selected district is blue. "
                             "These are counts, not rates: districts differ in size and population.", new=True),
            output_widget("district_bar"),
            full_screen=True,
        ),
        ui.card(
            header_with_info("What kinds of places?",
                             "The 10 most common types of place (as recorded by police) for the selected crime "
                             "type, year and district, as a share of all those incidents.", new=True),
            output_widget("places"),
            full_screen=True,
        ),
        col_widths=[6, 6],
    ),
    # ================= Q4
    section("4. How do crime counts change throughout the year?"),
    ui.card(
        header_with_info("Is this crime more or less common here than in other districts?",
                         "Blue: incidents per month of the selected crime type in the selected district "
                         "(or all of Chicago). Grey dashed: the average for a single district, across "
                         "all the other districts. The box on the right adds up the months shown and compares "
                         "the total to the other-district average. Districts 31 and 61 are left out of the average "
                         f"because they have very few incidents. The data ends on {LAST_DATE_TEXT}, "
                         "so that month and later ones aren't shown."),
        output_widget("line"),
        full_screen=True,
    ),
    ui.card(
        header_with_info("Does the same seasonal pattern repeat every year?",
                         "Incidents per month of the selected crime type for every year since 2019, in the "
                         "selected district (or all of Chicago). The selected year is blue; other years are grey. "
                         f"2026 stops at the last full month (the data ends on {LAST_DATE_TEXT}).", new=True),
        output_widget("years_line"),
        full_screen=True,
    ),
    ui.card(
        header_with_info("What time of day and day of week?",
                         "Incidents of the selected crime type by hour of day and day of week, for the selected "
                         "year and district: darker = more. Note: about 3% of all incidents are logged at exactly "
                         "12:00 AM, often because the real time is unknown, so the 12am column is inflated. "
                         "The title ignores the 12am column for that reason.", new=True),
        output_widget("hour_heatmap"),
        full_screen=True,
    ),
    ui.card(
        header_with_info("Which crime types are most seasonal?",
                         "For the 8 most common crime types (plus the one picked in the sidebar, in blue): how much "
                         "busier or quieter each calendar month is than that crime's average month, using "
                         "incidents per day so shorter months don't look quieter. Uses all full years "
                         "(2019–2025) in the selected district; the Year filter doesn't apply here.", new=True),
        output_widget("seasonality"),
        full_screen=True,
    ),
    data_note,
    fillable=False,
)

# page styles: the header gets a light band; the filters stay in view while scrolling the charts
PAGE_CSS = """
.about-header { background: #f4f6fa; border-radius: 8px; padding: 1.5rem 1.75rem; margin: 1rem 0 1.5rem; }
.about-header .card { background: white; }
.bslib-sidebar-layout > .sidebar > .sidebar-content { position: sticky; top: 0.5rem;
    max-height: calc(100vh - 1rem); overflow-y: auto; }
"""

# UI: one scrolling page, the About header on top and the interactive dashboard under it
app_ui = ui.page_fluid(
    ui.tags.style(PAGE_CSS),
    about_header,
    ui.h2("Crime in Chicago Dashboard", id="dashboard", class_="mb-2"),
    dashboard_page,
    title="Chicago Crime Dashboard",
)

# ---------------------------------------------------------------- server
def server(input, output, session):

    # reactive calcs: filtered data is computed once and shared by every output that uses it
    @reactive.calc
    def year_df():
        return df[df["Year"] == int(input.year())]

    @reactive.calc
    def prev_year_df():
        return df[df["Year"] == int(input.year()) - 1]

    @reactive.calc
    def district():
        d = input.district()
        return d if d == "All" else int(d)

    # year AND district filter: used by the KPIs and most charts
    @reactive.calc
    def filtered_df():
        d = year_df()
        return d if district() == "All" else d[d["District"] == district()]

    # crime type filter ("ALL" = every crime type)
    def by_crime(d):
        return d if input.crime() == ALL_CRIMES else d[d["Primary Type"] == input.crime()]

    # "Theft" / "Crime" at the start of a title, "theft" / "all crimes" mid-sentence
    @reactive.calc
    def crime_label():
        return "Crime" if input.crime() == ALL_CRIMES else input.crime().title()

    @reactive.calc
    def crime_phrase():
        return "all crimes" if input.crime() == ALL_CRIMES else input.crime().lower()

    # every year, for the selected district (used by the multi-year charts)
    @reactive.calc
    def district_all_years():
        return df if district() == "All" else df[df["District"] == district()]

    # text like "2025" or "District 7, 2025" for chart titles
    @reactive.calc
    def where():
        return input.year() if district() == "All" else f"District {district()}, {input.year()}"

    # "Chicago" or "District 7 (Englewood)" for sentences
    @reactive.calc
    def place():
        d = district()
        return "Chicago" if d == "All" else f"District {d} ({DISTRICT_NAMES.get(d, 'Unnamed')})"

    # comparisons only make sense against an earlier year that exists in the data
    @reactive.calc
    def has_prev_year():
        return int(input.year()) - 1 >= int(min(YEARS))

    @reactive.calc
    def is_partial():
        return int(input.year()) == PARTIAL_MONTH[0]

    # full months only: leave out the month the data stops partway through
    @reactive.calc
    def full_months_df():
        return full_months(filtered_df(), int(input.year()))

    # last year's incidents for the same district (all of last year)
    @reactive.calc
    def prev_sel_df():
        d = prev_year_df()
        return d if district() == "All" else d[d["District"] == district()]

    # what this year is compared against: last year, or, for the partial year,
    # only the same stretch of last year (Jan 1 to the last date in the data) so it's a fair comparison
    @reactive.calc
    def compare_df():
        d = prev_sel_df()
        return d[d["md"] <= LAST_MD] if is_partial() else d

    @reactive.calc
    def compare_label():
        prev = int(input.year()) - 1
        return f"same period {prev}" if is_partial() else str(prev)

    # where the selected district ranks among the 22 districts, e.g. "4th highest" or "2nd lowest"
    def district_rank(values, high="highest", low="lowest"):
        n = len(REAL_DISTRICTS)
        rank = int(values.reindex(REAL_DISTRICTS).rank(ascending=False, method="min")[district()])
        if rank <= (n + 1) // 2:
            return f"{ordinal(rank)} {high} of {n} districts"
        return f"{ordinal(n - rank + 1)} {low} of {n} districts"

    # shared logic for the two rate KPIs (arrest rate, domestic share)
    def rate_change(col):
        if not has_prev_year():
            return "First year in the data"
        return change_text(filtered_df()[col].mean() * 100, compare_df()[col].mean() * 100,
                           compare_label(), kind="pts")

    def rate_context(col, what):
        year = int(input.year())
        if district() != "All":
            by_district = YEARLY_DISTRICT.xs(year, level="Year")[col]
            return f"City-wide: {year_df()[col].mean() * 100:.1f}% · {district_rank(by_district)}"
        return rank_note(YEARLY_CITY[col], year, what)

    # ---------------- KPI value boxes
    @render.text
    def kpi_arrest():
        return f"{filtered_df()['Arrest'].mean() * 100:.1f}%"

    @render.text
    def chg_arrest():
        return rate_change("Arrest")

    @render.text
    def ctx_arrest():
        return rate_context("Arrest", "arrest rate")

    @render.text
    def kpi_total():
        return f"{len(filtered_df()):,}"

    @render.text
    def chg_total():
        if not has_prev_year():
            return "First year in the data"
        new, old = len(filtered_df()), len(compare_df())
        return f"{change_text(new, old, compare_label())} ({new - old:+,})"

    @render.text
    def ctx_total():
        if district() != "All":
            share = len(filtered_df()) / max(len(year_df()), 1) * 100
            return f"{share:.1f}% of Chicago's total · {district_rank(year_df().groupby('District').size(), 'busiest', 'quietest')}"
        if is_partial():
            return f"Partial year: data ends {last_date:%b} {last_date.day}"
        return f"{int(input.year()) - 1}: {len(prev_year_df()):,}" if has_prev_year() else "2019 onward only"

    @render.text
    def kpi_month():
        d = full_months_df()
        return f"{len(d) / max(d['month'].nunique(), 1):,.0f}"

    @render.text
    def chg_month():
        if not has_prev_year():
            return "First year in the data"
        d = full_months_df()
        prev = full_months(prev_sel_df(), int(input.year()))   # same months of last year
        return change_text(len(d) / max(d["month"].nunique(), 1),
                           len(prev) / max(prev["month"].nunique(), 1), str(int(input.year()) - 1))

    @render.text
    def ctx_month():
        year = int(input.year())
        if district() != "All":
            d = full_months(year_df()[year_df()["District"].isin(REAL_DISTRICTS)], year)
            per_district = len(d) / max(d["month"].nunique(), 1) / len(REAL_DISTRICTS)
            return f"Average district: {per_district:,.0f}"
        counts = full_months_df()["month"].astype(int).value_counts()
        if not len(counts):
            return ""
        return f"Busiest month: {MONTHS[counts.idxmax() - 1]} ({counts.max():,})"

    @render.text
    def kpi_domestic():
        return f"{filtered_df()['Domestic'].mean() * 100:.1f}%"

    @render.text
    def chg_domestic():
        return rate_change("Domestic")

    @render.text
    def ctx_domestic():
        # city-wide view: no "highest/lowest since" note, just the number and its change
        if district() == "All":
            return ""
        return rate_context("Domestic", "domestic share")

    # KPI info popovers (f-strings, so they show the selected year and district)
    @reactive.calc
    def same_period_note():
        return (f" (the same stretch of {int(input.year()) - 1}, Jan 1 to {last_date:%b} {last_date.day}, "
                f"because {input.year()} is incomplete)") if is_partial() else ""

    @render.text
    def info_arrest():
        d = filtered_df()
        return (f"{int(d['Arrest'].sum()):,} of {len(d):,} incidents in {place()} during "
                f"{input.year()} led to an arrest. {GLOSSARY['Arrest']} "
                f"The change is in percentage points (pts) vs. last year{same_period_note()}.")

    @render.text
    def info_total():
        text = (f"Every incident reported to police in {place()} during {input.year()}, "
                f"all crime types combined.")
        if int(input.year()) == PARTIAL_MONTH[0]:
            text += (f" {input.year()} is incomplete (the data ends on {LAST_DATE_TEXT}), so the change "
                     f"compares it to the same stretch of {int(input.year()) - 1} (January 1 to "
                     f"{last_date:%B} {last_date.day}), not the full year.")
        return text

    @render.text
    def info_month():
        d = full_months_df()
        months = d["month"].nunique()
        text = (f"{len(d):,} incidents in {place()} over {months} months of {input.year()}, "
                f"divided by {months}.")
        if district() != "All":
            text += " 'Average district' is the same figure for a typical district (excluding 31 and 61)."
        text += " The change compares it to the same months of last year."
        if int(input.year()) == PARTIAL_MONTH[0]:
            text += (f" The data ends on {LAST_DATE_TEXT}, so {MONTHS[PARTIAL_MONTH[1] - 1]} "
                     f"is left out because it isn't complete.")
        return text

    @render.text
    def info_domestic():
        d = filtered_df()
        return (f"{int(d['Domestic'].sum()):,} of {len(d):,} incidents in {place()} during "
                f"{input.year()} were flagged as domestic. {GLOSSARY['Domestic']} "
                f"The change is in percentage points (pts) vs. last year{same_period_note()}.")

    # ---------------- pie charts
    @render_plotly
    def pie():
        n, crime = input.n(), input.crime()
        counts = filtered_df()["Primary Type"].value_counts()
        top, rest = counts.head(n).copy(), counts.iloc[n:]
        top["Other (combined)"] = rest.sum()

        # finding title: how much of the total the biggest few crime types account for
        k = min(3, n, len(counts))
        share = counts.head(k).sum() / max(counts.sum(), 1)
        leaders = join_names(s.title() for s in counts.index[:k])
        title = f"{leaders} make up {share:.0%} of incidents ({where()})" if k > 1 else \
                f"{leaders} makes up {share:.0%} of incidents ({where()})"

        # two pies stacked top/bottom
        fig = make_subplots(rows=2, cols=1, specs=[[{"type": "domain"}], [{"type": "domain"}]],
                            subplot_titles=[title, f'What\'s inside "Other" ({where()})'],
                            vertical_spacing=0.08)
        for row, data in [(1, top), (2, rest)]:
            if not len(data):
                continue
            pct = data / data.sum() * 100
            # label slices of 8% or more; smaller slices get no text, but still show on hover
            text = [f"{name.title()}<br>{p:.1f}%" if p >= 8 else ""
                    for name, p in zip(data.index, pct)]
            colors = px.colors.sample_colorscale(CATEGORY_SCALE, [i / max(len(data) - 1, 1) * 0.75
                                                                  for i in range(len(data))])
            # the crime type chosen in the sidebar is pulled out and outlined in the selection color
            chosen = [name == crime for name in data.index]
            fig.add_trace(go.Pie(
                labels=[s.title() for s in data.index], values=data.values,
                text=text, textinfo="text", textposition="inside",
                insidetextorientation="horizontal",
                hovertemplate="<b>%{label}</b><br>%{value:,} incidents<br>%{percent}<extra></extra>",
                marker=dict(colors=colors,
                            line=dict(color=[SELECT if c else "white" for c in chosen],
                                      width=[3 if c else 1 for c in chosen])),
                pull=[0.08 if c else 0 for c in chosen],
                sort=False, direction="clockwise",
            ), row=row, col=1)
        fig.update_layout(height=650, showlegend=False, margin=dict(l=10, r=10, t=40, b=10))
        fig.update_annotations(font_size=13)
        return fig

    # ---------------- 100% stacked bar: arrest rate per crime type, with total counts to the right
    @render_plotly
    def bar():
        crime = input.crime()
        # a single district has far fewer incidents, so use a lower cutoff there
        min_total = 500 if district() == "All" else 50
        g = (filtered_df().groupby("Primary Type")["Arrest"]
                          .agg(total="size", arrests="sum")
                          .query("total >= @min_total"))
        g["rate"] = g["arrests"] / g["total"]
        g = g.sort_values("rate")   # Plotly draws the first row at the bottom, so highest rate ends up on top

        # summary rows at the top of the chart: all crimes combined for the selection
        # (plus all of Chicago when a district is picked), as a baseline for the rows below
        summary = [("All crimes – Chicago", year_df())]
        if district() != "All":
            summary.append((f"All crimes – District {district()}", filtered_df()))
        s = pd.DataFrame([{"total": len(d), "arrests": int(d["Arrest"].sum())} for _, d in summary],
                         index=[label for label, _ in summary])
        s["rate"] = s["arrests"] / s["total"].clip(lower=1)
        rows = pd.concat([g, s])

        names = [c.title() for c in g.index] + list(s.index)
        # the crime type chosen in the sidebar gets a bold blue label; summary rows are bold
        tick_text = ([f"<b><span style='color:{SELECT}'>{nm}</span></b>" if raw == crime else nm
                      for raw, nm in zip(g.index, names)]
                     + [f"<b>{label}</b>" for label in s.index])

        # put the % label inside whichever segment is bigger, so it always fits
        arrest_text = [f"{r:.0%}" if r >= 0.5 else "" for r in rows["rate"]]
        other_text = [f"{r:.0%} arrested" if r < 0.5 else "" for r in rows["rate"]]
        hover = [f"<b>{nm}</b><br>{a:,} of {t:,} incidents led to an arrest ({r:.1%})"
                 for nm, a, t, r in zip(names, rows["arrests"], rows["total"], rows["rate"])]

        fig = go.Figure([
            go.Bar(y=names, x=rows["rate"], name="Arrest", orientation="h",
                   marker_color=ARREST, text=arrest_text, textposition="inside",
                   insidetextanchor="end", textfont_color="white",
                   hovertext=hover, hoverinfo="text"),
            go.Bar(y=names, x=1 - rows["rate"], name="No arrest", orientation="h",
                   marker_color=BASE, text=other_text, textposition="inside",
                   insidetextanchor="start", textfont_color="#333",
                   hovertext=hover, hoverinfo="text"),
        ])
        # total incident counts just to the right of each bar
        for nm, t in zip(names, rows["total"]):
            fig.add_annotation(x=1.01, y=nm, text=f"{t:,}", showarrow=False,
                               xanchor="left", font=dict(size=11, color="#555"))
        fig.add_annotation(x=1.01, y=1.0, yref="paper", yanchor="bottom", text="<b>Incidents</b>",
                           showarrow=False, xanchor="left", font=dict(size=11, color="#555"))
        # thin divider between the crime types and the summary rows
        if len(g):
            fig.add_shape(type="line", xref="paper", x0=-0.3, x1=1, yref="y",
                          y0=len(g) - 0.5, y1=len(g) - 0.5, line=dict(color=REF, width=1))

        # finding title: which crime types end in arrest most and least often
        if len(g) >= 2:
            title = (f"{names[-1]} ends in arrest most often ({g['rate'].iloc[-1]:.0%}); "
                     f"{names[0]} least often ({g['rate'].iloc[0]:.0%})")
        else:
            title = f"Arrest rates by crime type ({where()})"

        fig.update_layout(
            title=dict(text=title, font_size=14),
            barmode="stack", height=max(450, 28 * len(rows) + 170), bargap=0.25,
            xaxis=dict(range=[0, 1.15], tickvals=[0, 0.25, 0.5, 0.75, 1],
                       tickformat=".0%", title="Share of incidents (%)"),
            yaxis=dict(tickfont=dict(size=10), tickmode="array", tickvals=names, ticktext=tick_text,
                       title="Crime type"),
            legend=dict(orientation="h", y=-0.12, yanchor="top", x=0),
            margin=dict(l=10, r=10, t=70, b=90),
        )
        fig.update_traces(textfont_size=11, cliponaxis=False)
        return fig

    # two-panel map
    @render.plot
    def map():
        year, crime, dist = input.year(), input.crime(), district()
        city = by_crime(year_df())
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
        ax0.set_title(f"{crime_label()} in Chicago, {year}")
        ax1.set_title(f"{crime_label()} in all districts, {year}" if dist == "All"
                      else f"{crime_label()} in District {dist}, {year}")
        fig.tight_layout()
        return fig

    # ---------------- police district key: a grid of district tiles, selected one highlighted
    @render.ui
    def district_key():
        rows = []
        for d in REAL_DISTRICTS:
            chosen = d == district()
            style = (f"border-left: 4px solid {SELECT}; padding: 0.1rem 0.4rem; "
                     + (f"background: {SELECT}; color: white; font-weight: 700;" if chosen else ""))
            rows.append(ui.div(ui.tags.b(f"{ordinal(d)} "), DISTRICT_NAMES.get(d, "Unnamed"), style=style))
        return ui.div(
            *rows,
            ui.p("Districts 31 and 61 aren't listed: they have very few incidents.",
                 class_="text-muted mt-1 mb-0"),
            style="display: grid; gap: 0.25rem; font-size: 0.8rem;",
        )

    # ---------------- line chart: selected district vs. the average of the other districts
    @render_plotly
    def line():
        crime, year, dist = input.crime(), int(input.year()), district()
        months = list(range(1, 13))
        if year == PARTIAL_MONTH[0]:   # drop the partial month and anything after it
            months = [m for m in months if m < PARTIAL_MONTH[1]]

        # incidents of this crime per month for every district in the selected year
        yd = year_df()
        crime_df = by_crime(yd).assign(month=lambda x: x["month"].astype(int))
        by_district = (crime_df.groupby(["District", "month"]).size()
                               .unstack(fill_value=0)
                               # every real district counts, even one with none of this crime
                               .reindex(index=REAL_DISTRICTS, columns=months, fill_value=0))

        if dist == "All":
            # city total includes every incident (also districts 31 and 61), like the KPIs
            selected = crime_df["month"].value_counts().reindex(months, fill_value=0)
            others = by_district
            sel_name, avg_name = "All of Chicago (total)", "Average per district"
        else:
            selected = by_district.loc[dist]
            others = by_district.drop(index=dist)
            sel_name, avg_name = f"District {dist}", "Average of other districts"
        average = others.mean()

        # finding title
        n_months = len(months)
        if selected.sum() == 0:
            title = f"No {crime_label()} incidents reported ({where()})"
        elif dist == "All":
            peak = selected.idxmax()
            title = (f"{crime_label()} in Chicago peaked in {MONTHS[peak - 1]} {year} "
                     f"({selected.max():,} incidents)")
        else:
            above = int((selected > average).sum())
            if above == n_months:
                comparison = f"above the other-district average in all {n_months} months"
            elif above == 0:
                comparison = f"below the other-district average in all {n_months} months"
            else:
                comparison = f"above the other-district average in {above} of {n_months} months"
            title = f"{crime_label()} in District {dist} was {comparison} of {year}"

        fig = go.Figure([
            go.Scatter(x=months, y=selected.values, name=sel_name, mode="lines+markers",
                       line=dict(color=SELECT, width=3),
                       hovertemplate="%{y:,} incidents<extra>" + sel_name + "</extra>"),
            go.Scatter(x=months, y=average.values, name=avg_name, mode="lines+markers",
                       line=dict(color=BASE, width=2, dash="dash"),
                       hovertemplate="%{y:,.1f} incidents<extra>" + avg_name + "</extra>"),
        ])
        # label the busiest month of the selected line
        if selected.sum() > 0:
            peak = selected.idxmax()
            fig.add_annotation(x=peak, y=selected.max(), text=f"Peak: {selected.max():,}",
                               showarrow=True, arrowhead=0, ay=-30,
                               font=dict(size=11, color=SELECT))

        # summary box to the right of the chart: total for the period shown vs. the average district
        # (the average only uses the real districts, so 31 and 61 are left out)
        sel_total = int(selected.sum())
        avg_total = float(others.sum(axis=1).mean()) if len(others) else 0.0
        period = (f"{MONTHS[months[0] - 1][:3]}–{MONTHS[months[-1] - 1][:3]} {year}"
                  if len(months) > 1 else f"{MONTHS[months[0] - 1][:3]} {year}")
        box = [f"<b>Total {crime_label()}</b>",
               f"<span style='color:#666'>{period}</span>",
               "",
               f"<span style='color:{SELECT}'><b>{sel_name}: {sel_total:,}</b></span>",
               f"<span style='color:#666'>{avg_name}: {avg_total:,.0f}</span>"]
        if dist != "All" and avg_total > 0:
            pct = (sel_total / avg_total - 1) * 100
            if round(pct) == 0:
                box += ["", "About the same as the<br>other-district average"]
            else:
                box += ["", f"<b>{'▲' if pct > 0 else '▼'} {abs(pct):.0f}% {'above' if pct > 0 else 'below'}</b>"
                            "<br>the other-district average"]
        fig.add_annotation(xref="paper", yref="paper", x=1.02, y=0.5, xanchor="left", yanchor="middle",
                           text="<br>".join(box), showarrow=False, align="left",
                           font=dict(size=12, color="#333"), bgcolor="white",
                           bordercolor=BASE, borderwidth=1, borderpad=10)

        fig.update_layout(title=dict(text=title, font_size=15),
                          hovermode="x unified", height=450,
                          legend=dict(orientation="h", y=1.02, yanchor="bottom", x=1, xanchor="right"),
                          margin=dict(l=10, r=240, t=90, b=40))
        fig.update_xaxes(tickmode="array", tickvals=list(range(1, 13)),
                         ticktext=[m[:3] for m in MONTHS], title="Month", range=[0.5, 12.5])
        fig.update_yaxes(title="Incidents per month (count)", rangemode="tozero")
        return fig

    # ================================================================ candidate charts ("New" badge)

    # ---------------- Q1: sorted bar of the most common crime types (alternative to the pie)
    @render_plotly
    def count_bar():
        n, crime = input.n(), input.crime()
        d = filtered_df()
        total = max(len(d), 1)
        counts = d["Primary Type"].value_counts().head(n)
        prev = compare_df()["Primary Type"].value_counts() if has_prev_year() else pd.Series(dtype=int)
        rows = counts.iloc[::-1]   # Plotly draws the first row at the bottom, so the biggest ends up on top
        names = [c.title() for c in rows.index]
        changes = [(v / prev[c] - 1) * 100 if prev.get(c, 0) else None for c, v in rows.items()]

        def short_change(x):
            if x is None or round(x) == 0:
                return ""
            return f"  {'▲' if x > 0 else '▼'}{abs(x):.0f}%"

        text = [f"{v:,}{short_change(x)}" for v, x in zip(rows.values, changes)]
        hover = [f"<b>{nm}</b><br>{v:,} incidents ({v / total:.1%} of all)"
                 + (f"<br>{'▲' if x > 0 else '▼'} {abs(x):.1f}% vs. {compare_label()}" if x is not None else "")
                 for nm, v, x in zip(names, rows.values, changes)]
        fig = go.Figure(go.Bar(
            x=rows.values, y=names, orientation="h",
            marker_color=[SELECT if c == crime else COUNT for c in rows.index],
            text=text, textposition="outside", cliponaxis=False,
            hovertext=hover, hoverinfo="text"))
        title = (f"{names[-1]} is the most common crime type: {rows.iloc[-1] / total:.0%} of incidents ({where()})"
                 if len(rows) else f"No incidents ({where()})")
        fig.update_layout(
            title=dict(text=title, font_size=14),
            height=max(400, 34 * len(rows) + 150),
            xaxis=dict(title="Number of incidents (count)",
                       range=[0, (rows.max() if len(rows) else 1) * 1.35]),
            yaxis=dict(title="Crime type", tickfont=dict(size=11)),
            margin=dict(l=10, r=20, t=60, b=50))
        return fig

    # ---------------- Q2: arrest rate in each district
    @render_plotly
    def district_arrest():
        d = by_crime(year_df())
        g = (d[d["District"].isin(REAL_DISTRICTS)].groupby("District")["Arrest"]
               .agg(rate="mean", arrests="sum", total="size")
               .sort_values("rate", ascending=False))   # districts with none of this crime are left out
        labels = [str(int(i)) for i in g.index]
        chosen = [int(i) == district() for i in g.index]
        hover = [f"<b>District {int(i)} – {DISTRICT_NAMES.get(int(i), 'Unnamed')}</b><br>"
                 f"{r:.1%} ended in an arrest ({int(a):,} of {int(t):,})"
                 for i, r, a, t in zip(g.index, g["rate"], g["arrests"], g["total"])]
        fig = go.Figure(go.Bar(
            x=labels, y=g["rate"], marker_color=ARREST,
            marker_line=dict(color=[SELECT if c else ARREST for c in chosen],
                             width=[4 if c else 0 for c in chosen]),
            text=[f"{r:.0%}" for r in g["rate"]], textposition="outside", cliponaxis=False,
            textfont_size=10, hovertext=hover, hoverinfo="text"))
        city = d["Arrest"].mean() if len(d) else 0
        if len(g) >= 2:
            title = (f"Arrest rates for {crime_phrase()} range from {g['rate'].iloc[-1]:.0%} "
                     f"(District {labels[-1]}) to {g['rate'].iloc[0]:.0%} (District {labels[0]}); "
                     f"city-wide {city:.0%} ({input.year()})")
        else:
            title = f"Too few {crime_phrase()} incidents to compare districts ({input.year()})"
        tick_text = [f"<b><span style='color:{SELECT}'>{lab}</span></b>" if c else lab
                     for lab, c in zip(labels, chosen)]
        fig.update_layout(
            title=dict(text=title, font_size=14), height=450,
            xaxis=dict(title="Police district (sorted by arrest rate)", type="category",
                       tickmode="array", tickvals=labels, ticktext=tick_text),
            yaxis=dict(title="Arrest rate (% of incidents)", tickformat=".0%",
                       range=[0, max(g["rate"].max() if len(g) else 0, 0.01) * 1.2]),
            margin=dict(l=10, r=10, t=60, b=50))
        return fig

    # ---------------- Q2: arrest rate over the years
    @render_plotly
    def arrest_trend():
        area = district_all_years()
        years = list(range(int(min(YEARS)), PARTIAL_MONTH[0] + 1))
        rate = by_crime(area).groupby("Year")["Arrest"].mean().reindex(years)
        sel_year = int(input.year())
        fig = go.Figure()
        base = None
        if input.crime() != ALL_CRIMES:
            # baseline: all crime types in the same area (darker grey so it's visible on white)
            base = area.groupby("Year")["Arrest"].mean().reindex(years)
            fig.add_trace(go.Scatter(x=years, y=base, name="All crime types", mode="lines+markers",
                                     line=dict(color=REF, width=2.5, dash="dash"),
                                     marker=dict(size=6, color=REF),
                                     hovertemplate="%{y:.1%}<extra>All crime types</extra>"))
        fig.add_trace(go.Scatter(
            x=years, y=rate, name=crime_label() if input.crime() != ALL_CRIMES else "All crime types",
            mode="lines+markers", line=dict(color=ARREST, width=3),
            marker=dict(size=[14 if y == sel_year else 7 for y in years],
                        line=dict(color=SELECT, width=[3 if y == sel_year else 0 for y in years])),
            hovertemplate="%{y:.1%}<extra>" + crime_label() + "</extra>"))

        valid = rate.dropna()
        # label both lines at their right end, so it's clear which is which without the legend
        for series, label, color in [(rate, crime_label() if input.crime() != ALL_CRIMES else "All crime types", ARREST),
                                     (base, "All crime types", REF)]:
            if series is None or series.dropna().empty or (series is base and input.crime() == ALL_CRIMES):
                continue
            last_year = series.dropna().index[-1]
            fig.add_annotation(x=last_year, y=series[last_year], text=f"<b>{label}</b> {series[last_year]:.0%}",
                               showarrow=False, xanchor="left", xshift=10,
                               font=dict(size=11, color=color))

        if len(valid) >= 2:
            first, last = valid.iloc[0], valid.iloc[-1]
            verb = "held steady" if abs(last - first) < 0.005 else ("rose" if last > first else "fell")
            title = (f"The arrest rate for {crime_phrase()} {verb} from {first:.0%} in {valid.index[0]} "
                     f"to {last:.0%} in {valid.index[-1]} in {place()}")
        else:
            title = f"Arrest rate for {crime_phrase()} by year in {place()}"
        fig.add_annotation(xref="paper", yref="paper", x=1, y=-0.22, xanchor="right", showarrow=False,
                           text=f"*{PARTIAL_MONTH[0]} is a partial year (through {last_date:%b} {last_date.day})",
                           font=dict(size=10, color="#666"))
        fig.update_layout(
            title=dict(text=title, font_size=15), height=420, hovermode="x unified",
            legend=dict(orientation="h", y=1.02, yanchor="bottom", x=1, xanchor="right"),
            xaxis=dict(title="Year", tickmode="array", tickvals=years,
                       ticktext=[f"{y}*" if y == PARTIAL_MONTH[0] else str(y) for y in years]),
            yaxis=dict(title="Arrest rate (% of incidents)", tickformat=".0%",
                       # scale to whichever line is higher, so neither gets cut off (and never past 100%)
                       range=[0, min(max(rate.max() if len(valid) else 0,
                                         base.max() if base is not None and base.notna().any() else 0,
                                         0.01) * 1.2, 1.05)]),
            margin=dict(l=10, r=150, t=90, b=70))
        return fig

    # ---------------- Q3: incidents per district, sorted
    @render_plotly
    def district_bar():
        counts = (by_crime(year_df()).groupby("District").size()
                    .reindex(REAL_DISTRICTS, fill_value=0).sort_values())   # busiest ends up on top
        # last year (same stretch of the year for the partial year), for the ▲/▼ change
        prev = None
        if has_prev_year():
            p = by_crime(prev_year_df())
            if is_partial():
                p = p[p["md"] <= LAST_MD]
            prev = p.groupby("District").size()

        names = [f"{k} – {DISTRICT_NAMES.get(k, 'Unnamed')}" for k in counts.index]
        changes = [(v / prev[k] - 1) * 100 if prev is not None and prev.get(k, 0) else None
                   for k, v in counts.items()]
        text = [f"{v:,}" + (f"  {'▲' if x > 0 else '▼'}{abs(x):.0f}%" if x is not None and round(x) != 0 else "")
                for v, x in zip(counts.values, changes)]
        hover = [f"<b>District {nm}</b><br>{v:,} incidents ({v / max(counts.sum(), 1):.1%} of the city)"
                 + (f"<br>{'▲' if x > 0 else '▼'} {abs(x):.1f}% vs. {compare_label()}" if x is not None else "")
                 for nm, v, x in zip(names, counts.values, changes)]
        chosen = [k == district() for k in counts.index]
        tick_text = [f"<b><span style='color:{SELECT}'>{nm}</span></b>" if c else nm
                     for nm, c in zip(names, chosen)]

        fig = go.Figure(go.Bar(
            x=counts.values, y=names, orientation="h",
            marker_color=[SELECT if c else COUNT for c in chosen],
            text=text, textposition="outside", cliponaxis=False, textfont_size=10,
            hovertext=hover, hoverinfo="text"))
        if counts.sum() > 0:
            top, low = int(counts.index[-1]), int(counts.index[0])
            ratio = counts.iloc[-1] / counts.iloc[0] if counts.iloc[0] else None
            of_crime = "" if input.crime() == ALL_CRIMES else f" of {crime_phrase()}"
            title = (f"District {top} ({DISTRICT_NAMES.get(top, 'Unnamed')}) had the most incidents{of_crime}"
                     + (f", {ratio:.{1 if ratio < 10 else 0}f}× as many as District {low} ({DISTRICT_NAMES.get(low, 'Unnamed')})"
                        if ratio else "")
                     + f" ({input.year()})")
        else:
            title = f"No {crime_phrase()} incidents in {input.year()}"
        fig.update_layout(
            title=dict(text=title, font_size=14), height=600,
            xaxis=dict(title="Number of incidents (count)", range=[0, max(counts.max(), 1) * 1.3]),
            yaxis=dict(title="Police district", tickmode="array", tickvals=names, ticktext=tick_text,
                       tickfont=dict(size=10)),
            margin=dict(l=10, r=20, t=60, b=50))
        return fig

    # ---------------- Q3: what kinds of places
    @render_plotly
    def places():
        d = by_crime(filtered_df())
        vc = d["Location Description"].fillna("Not recorded").value_counts()
        top = vc.head(10).iloc[::-1]   # biggest on top
        share = top / max(len(d), 1)
        names = [p.title() for p in top.index]
        fig = go.Figure(go.Bar(
            x=share, y=names, orientation="h", marker_color=COUNT,
            text=[f"{v:.0%}" for v in share], textposition="outside", cliponaxis=False,
            hovertext=[f"<b>{nm}</b><br>{c:,} incidents ({v:.1%})" for nm, c, v in zip(names, top, share)],
            hoverinfo="text"))
        title = (f"{names[-1]} is the most common place for {crime_phrase()} "
                 f"({share.iloc[-1]:.0%} of incidents, {where()})" if len(top)
                 else f"No {crime_phrase()} incidents ({where()})")
        fig.update_layout(
            title=dict(text=title, font_size=14), height=600,
            xaxis=dict(title="Share of incidents (%)", tickformat=".0%",
                       range=[0, (share.max() if len(share) else 0.1) * 1.25]),
            yaxis=dict(title="Type of place", tickfont=dict(size=10)),
            margin=dict(l=10, r=20, t=60, b=50))
        return fig

    # ---------------- Q4: every year's monthly counts on one chart
    @render_plotly
    def years_line():
        d = by_crime(district_all_years())
        years = list(range(int(min(YEARS)), PARTIAL_MONTH[0] + 1))
        pv = (d.assign(m=d["month"].astype(int)).groupby(["Year", "m"]).size()
                .unstack(fill_value=0)
                .reindex(index=years, columns=range(1, 13), fill_value=0)
                .astype(float))
        # the partial year stops at its last full month
        pv.loc[PARTIAL_MONTH[0], [m for m in range(1, 13) if m >= PARTIAL_MONTH[1]]] = np.nan
        sel_year = int(input.year())

        fig = go.Figure()
        for y in sorted(years, key=lambda y: y == sel_year):   # selected year drawn last (on top)
            chosen = y == sel_year
            name = f"{y} (COVID-19)" if y == 2020 else (f"{y} (partial)" if y == PARTIAL_MONTH[0] else str(y))
            fig.add_trace(go.Scatter(
                x=list(range(1, 13)), y=pv.loc[y].values, name=name, mode="lines", legendrank=y,
                line=dict(color=SELECT if chosen else BASE, width=3.5 if chosen else 1.5),
                hovertemplate="%{y:,.0f}<extra>" + name + "</extra>"))
        # the spring 2020 dip lines up with Illinois' COVID-19 stay-at-home order
        if 2020 in pv.index and pv.loc[2020, 4] > 0:
            fig.add_annotation(x=4, y=pv.loc[2020, 4], text="2020: COVID-19 stay-at-home order",
                               showarrow=True, arrowhead=0, ay=40, font=dict(size=10, color="#666"))

        full = [y for y in years if y != PARTIAL_MONTH[0] and pv.loc[y].sum() > 0]
        if full:
            peaks = pv.loc[full].idxmax(axis=1)
            mode_month = int(peaks.mode().iloc[0])
            k = int((peaks == mode_month).sum())
            title = (f"{crime_label()} in {place()} peaked in {MONTHS[mode_month - 1]} in {k} of "
                     f"{len(full)} full years")
        else:
            title = f"{crime_label()} per month, every year, in {place()}"
        fig.update_layout(
            title=dict(text=title, font_size=15), height=450, hovermode="x unified",
            xaxis=dict(title="Month", tickmode="array", tickvals=list(range(1, 13)),
                       ticktext=[m[:3] for m in MONTHS], range=[0.7, 12.3]),
            yaxis=dict(title="Incidents per month (count)", rangemode="tozero"),
            margin=dict(l=10, r=10, t=60, b=40))
        return fig

    # ---------------- Q4: hour of day x day of week
    @render_plotly
    def hour_heatmap():
        d = by_crime(filtered_df())
        pt = (d.groupby(["weekday", "hour"]).size().unstack(fill_value=0)
                .reindex(index=range(7), columns=range(24), fill_value=0))
        fig = go.Figure(go.Heatmap(
            z=pt.values, x=HOUR_LABELS, y=WEEKDAYS, colorscale=COUNT_SCALE, xgap=1, ygap=1,
            colorbar=dict(title="Incidents"),
            hovertemplate="%{y} %{x}<br>%{z:,} incidents<extra></extra>"))
        # the 12am column is inflated by reports with unknown times, so leave it out of the finding
        no_midnight = pt.drop(columns=0)
        if no_midnight.values.sum() > 0:
            day, col = np.unravel_index(no_midnight.values.argmax(), no_midnight.shape)
            title = (f"{crime_label()} is most common on {WEEKDAYS_FULL[day]}s around "
                     f"{HOUR_LABELS[no_midnight.columns[col]]} ({where()})")
        else:
            title = f"No {crime_phrase()} incidents ({where()})"
        fig.update_layout(
            title=dict(text=title, font_size=15), height=420,
            xaxis=dict(title="Hour of day", tickmode="array", tickvals=HOUR_LABELS[::2], tickangle=0),
            yaxis=dict(title="Day of week", autorange="reversed"),
            margin=dict(l=10, r=10, t=60, b=50))
        return fig

    # ---------------- Q4: which crime types are most seasonal (small multiples)
    @render_plotly
    def seasonality():
        crime = input.crime()
        d = district_all_years()
        d = d[d["Year"] < PARTIAL_MONTH[0]]   # full years only
        years = sorted(d["Year"].unique())
        top = list(d["Primary Type"].value_counts().head(8).index)
        if crime != ALL_CRIMES and crime not in top:
            top.append(crime)
        # incidents per day in each calendar month, so short February doesn't look like a dip
        days = pd.Series({m: sum(calendar.monthrange(int(y), m)[1] for y in years) for m in range(1, 13)})
        per_day = (d[d["Primary Type"].isin(top)].assign(m=lambda x: x["month"].astype(int))
                     .groupby(["Primary Type", "m"]).size().unstack(fill_value=0)
                     .reindex(index=top, columns=range(1, 13), fill_value=0)
                     .div(days, axis=1))
        # % above/below that crime's average month
        index = per_day.div(per_day.mean(axis=1).replace(0, np.nan), axis=0) * 100 - 100

        cols = 3
        n_rows = math.ceil(len(top) / cols)
        fig = make_subplots(rows=n_rows, cols=cols, shared_xaxes=True, shared_yaxes=True,
                            subplot_titles=[c.title() for c in top],
                            vertical_spacing=0.1, horizontal_spacing=0.04)
        for i, c in enumerate(top):
            r, col = i // cols + 1, i % cols + 1
            fig.add_hline(y=0, line=dict(color=BASE, width=1), row=r, col=col)
            fig.add_trace(go.Scatter(
                x=list(range(1, 13)), y=index.loc[c].values, mode="lines", showlegend=False,
                line=dict(color=SELECT if c == crime else COUNT, width=3 if c == crime else 2),
                hovertemplate="%{y:+.0f}% vs. average month<extra>" + c.title() + "</extra>"),
                row=r, col=col)

        swing = (index.max(axis=1) - index.min(axis=1)).dropna()
        if len(swing) and years:
            most = swing.idxmax()
            peak_m = int(index.loc[most].idxmax())
            title = (f"{most.title()} is the most seasonal: {MONTHS[peak_m - 1]} runs "
                     f"{index.loc[most].max():.0f}% above its average month in {place()} ({years[0]}–{years[-1]})")
        else:
            title = f"Seasonal pattern by crime type in {place()}"
        fig.update_xaxes(tickmode="array", tickvals=[1, 4, 7, 10], ticktext=["Jan", "Apr", "Jul", "Oct"])
        fig.update_yaxes(ticksuffix="%")
        for r in range(1, n_rows + 1):
            fig.update_yaxes(title_text="vs. avg month", row=r, col=1)
        fig.update_annotations(font_size=12)
        fig.update_layout(title=dict(text=title, font_size=15), height=230 * n_rows + 110,
                          margin=dict(l=10, r=10, t=90, b=40))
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
