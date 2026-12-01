#import packages
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import geopandas as gpd
import contextily as ctx
from matplotlib.figure import Figure   # build figures without pyplot (safe inside the server thread)
from shiny import App, ui, render, reactive
from shinywidgets import output_widget, render_plotly
from faicons import icon_svg as icon

#pull api key
with open('carto_key.txt') as f:
    CARTO_KEY = f.read().strip()
carto_light = f"https://basemaps.cartocdn.com/light_all/{{z}}/{{x}}/{{y}}.png?key={CARTO_KEY}"
district_gdf = gpd.read_file('PoliceDistrictDec2012_20261112.geojson')  # read geojson file

#data cleaning
df = pd.read_csv('Crimes_-_2001_to_Present_20261110.csv')
df['Date'] = df['Date'].str[:10]
df['month'] = df['Date'].str[:2]

# the data stops partway through its last month (it was downloaded mid-month),
# so the line chart leaves that month off instead of showing a fake drop
last_date = pd.to_datetime(df['Date'], format='%m/%d/%Y').max()
PARTIAL_MONTH = (last_date.year, last_date.month)
LAST_DATE_TEXT = f"{last_date:%B} {last_date.day}, {last_date.year}"
# month*100 + day, so the partial year can be compared to the SAME stretch of the year before
df['md'] = df['Date'].str[:2].astype(int) * 100 + df['Date'].str[3:5].astype(int)
LAST_MD = last_date.month * 100 + last_date.day

# yearly arrest and domestic rates (%), city-wide and per district, for the KPI context lines
YEARLY_CITY = df.groupby("Year")[["Arrest", "Domestic"]].mean() * 100
YEARLY_DISTRICT = df.groupby(["District", "Year"])[["Arrest", "Domestic"]].mean() * 100

# ---------------------------------------------------------------- color palette
# each color means ONE thing everywhere on the dashboard:
ARREST = "crimson"     # an arrest was made
BASE = "#bdbdbd"       # everything else / the comparison: no arrest, other districts
REF = "#555555"        # city-wide reference values (dotted lines)
SELECT = "#1f4e79"     # whatever the user selected (district line, chosen crime type)
CATEGORY_SCALE = "Purples_r"   # crime-type slices in the pie chart
COUNT = "#6a51a3"              # how many incidents (bars of counts), same purple family as the pie

# ---------------------------------------------------------------- lookups
# Chicago police district names, so the dropdown means something to non-locals
DISTRICT_NAMES = {
    1: "Central", 2: "Wentworth", 3: "Grand Crossing", 4: "South Chicago", 5: "Calumet",
    6: "Gresham", 7: "Englewood", 8: "Chicago Lawn", 9: "Deering", 10: "Ogden",
    11: "Harrison", 12: "Near West", 14: "Shakespeare", 15: "Austin", 16: "Jefferson Park",
    17: "Albany Park", 18: "Near North", 19: "Town Hall", 20: "Lincoln", 22: "Morgan Park",
    24: "Rogers Park", 25: "Grand Central",
}

# district name, e.g. dname(7) -> "Englewood"
def dname(d):
    return DISTRICT_NAMES.get(d, "Unnamed")

# districts 31 and 61 have very few incidents (tens to a few hundred a year vs. thousands),
# so they are left out of the dropdown and the district averages; city totals still include them
EXCLUDED_DISTRICTS = [31, 61]
REAL_DISTRICTS = [d for d in sorted(df["District"].dropna().unique().astype(int))
                  if d not in EXCLUDED_DISTRICTS]


YEARS = {str(y): str(y) for y in range(2019, 2027)}
YEARS[str(PARTIAL_MONTH[0])] = f"{PARTIAL_MONTH[0]} (partial: through {last_date:%b} {last_date.day})"
CRIMES = sorted(df["Primary Type"].dropna().unique())
ALL_CRIMES = "ALL"
CRIME_CHOICES = {ALL_CRIMES: "All crime types", **{c: c.title() for c in CRIMES}}
DISTRICTS = {"All": "All of Chicago"}
DISTRICTS.update({str(d): f"District {d} – {dname(d)}" for d in REAL_DISTRICTS})
MONTHS = ["January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December"]
DEFAULTS = dict(year="2026", n=8, crime="THEFT", district="All")

# plain-English definitions used in the KPI info popovers
GLOSSARY = {
    "Arrest": "Someone was arrested for the incident. It does not mean they were charged or convicted.",
    "Domestic": "Police flagged the incident as involving family or household members, "
                "or current or former partners.",
}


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

# small helper: one KPI value box: the number, its change vs. last year, and one line of context
def kpi_box(title, name, showcase):
    return ui.value_box(
        kpi_title(title, f"info_{name}"),
        ui.output_text(f"kpi_{name}"),
        ui.p(ui.output_text(f"chg_{name}", inline=True), class_="small mb-0 fw-semibold"),
        ui.p(ui.output_text(f"ctx_{name}", inline=True), class_="small mb-0"),
        showcase=icon(showcase, height="0.9em"),
        # no max height, so the change and context lines are never cut off
        min_height="150px",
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
    return ui.h5(title, class_="mt-3 mb-1 fw-semibold")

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
    "the district averages, but they are still counted in city-wide totals. "
    "Counts are not adjusted for population or exposure, so they should not be read as individual risk "
    "or used alone to rank neighborhood safety. This analysis is exploratory and does not establish causation.",
    class_="small text-muted mt-2 mb-0",
)

# ---------------------------------------------------------------- Key insights (static)
# fixed snapshot of the full years 2023–2025; these charts ignore the filters
INSIGHT_YEARS = "2023–2025"
insight_df = df[df["Year"].between(2023, 2025)]
INSIGHT_TOP = insight_df["Primary Type"].value_counts().head(10)
INSIGHT_MONTHLY = (insight_df.assign(ym=pd.to_datetime(insight_df["Date"], format="%m/%d/%Y")
                                     .dt.to_period("M"))
                   .groupby("ym").size())
INSIGHT_ARREST = (insight_df[insight_df["Primary Type"].isin(INSIGHT_TOP.index)]
                  .groupby("Primary Type")["Arrest"].mean().sort_values(ascending=False))

top_name, top_n = INSIGHT_TOP.index[0].title(), INSIGHT_TOP.iloc[0]
top_share = top_n / len(insight_df)
peak, low = INSIGHT_MONTHLY.idxmax().to_timestamp(), INSIGHT_MONTHLY.idxmin().to_timestamp()
hi_arrest, lo_arrest = INSIGHT_ARREST.index[0].title(), INSIGHT_ARREST.index[-1].title()

INSIGHTS = [
    dict(id="insight_top",
         title=f"{top_name} is the most reported crime",
         text=f"{top_n:,} incidents, {top_share:.0%} of everything reported in {INSIGHT_YEARS}. "
              "The citywide total hides very different kinds of crime."),
    dict(id="insight_month",
         title="Crime rises every summer and dips every winter",
         text=f"The busiest month was {peak:%B %Y} ({INSIGHT_MONTHLY.max():,} incidents); "
              f"the quietest was {low:%B %Y} ({INSIGHT_MONTHLY.min():,})."),
    dict(id="insight_arrest",
         title="Arrest rates depend heavily on the crime",
         text=f"Of the 10 most common crimes, {hi_arrest} ends in an arrest most often "
              f"({INSIGHT_ARREST.iloc[0]:.0%}) and {lo_arrest} least often ({INSIGHT_ARREST.iloc[-1]:.0%}). "
              "This reflects the offense and how it's policed, not police effectiveness."),
]

# small helper: a small matplotlib figure with the shared static-chart style
def small_fig():
    fig = Figure(figsize=(4.2, 2.4), dpi=110)
    ax = fig.add_subplot()
    ax.tick_params(labelsize=7)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    return fig, ax

# small helper: a horizontal bar chart of the top crime types, biggest on top
def small_barh(series, color, fmt, xlabel):
    fig, ax = small_fig()
    ax.barh([n.title() for n in series.index[::-1]], series.values[::-1], color=color)
    ax.bar_label(ax.containers[0], labels=[fmt(v) for v in series.values[::-1]], fontsize=6, padding=2)
    ax.set_xlim(0, series.max() * 1.25)
    ax.set_xticks([])
    ax.spines["bottom"].set_visible(False)
    ax.set_xlabel(xlabel, fontsize=7)
    fig.tight_layout(pad=0.4)
    return fig

def insight_card(item):
    return ui.card(
        ui.card_header(item["title"]),
        ui.output_plot(item["id"], height="230px"),
        ui.p(item["text"], class_="small mb-0"),
    )

# ---------------------------------------------------------------- About header
DATASET_URL = "https://data.cityofchicago.org/Public-Safety/Crimes-2001-to-Present/ijzp-q8t2"

# header at the top of the page: title, intro, dataset, goals and research questions
about_header = ui.div(
    ui.h2("Chicago Crime Dashboard", class_="mb-0"),
    ui.p("Reported crime in Chicago, 2019–2026", class_="text-muted mb-2"),
    ui.p("Crime affects residents, businesses, and communities across Chicago. However, a citywide "
         "total alone cannot explain which offenses are most common, when incidents occur, or how "
         "recorded arrests differ between categories. Our dashboard makes these patterns easier to "
         "understand through accessible data visualizations."),
    ui.p(ui.tags.b("Intended audience: "),
         "residents and citizens of the City of Chicago who want to understand what kinds of crime are "
         "reported in their city, where and when they happen, and how often they lead to an arrest."),
    ui.layout_columns(
        ui.card(
            ui.card_header("About the dataset"),
            ui.p("Our data comes from the City of Chicago's ",
                 ui.a("Crimes – 2001 to Present dataset", href=DATASET_URL, target="_blank"),
                 ", which contains reported incidents recorded by the Chicago Police Department. "
                 "Our dashboard focuses on 2019–2026. Each record includes information such as the date, "
                 "primary crime type, offense description, location description, arrest status, domestic "
                 "classification, and approximate geographic coordinates.", class_="mb-0"),
            data_note,
        ),
        ui.card(
            ui.card_header("Project goals and research questions"),
            ui.p("Our goal is to understand how reported crime varies across categories, time, and "
                 "locations, and how recorded arrests differ among offenses. Specifically, we ask:",
                 class_="mb-1"),
            ui.tags.ol(
                ui.tags.li("Which types of crime are committed most?"),
                ui.tags.li("Which types of crime are most likely to end in an arrest?"),
                ui.tags.li("Where does crime happen in Chicago?"),
                ui.tags.li("How do crime counts change throughout the year?"),
                class_="mb-0",
            ),
        ),
        col_widths=[6, 6],
        gap="0.75rem",
    ),
    ui.h5(f"Key insights ({INSIGHT_YEARS}, full years only)", class_="mt-2 mb-1 fw-semibold"),
    ui.layout_columns(*[insight_card(i) for i in INSIGHTS], col_widths=[4, 4, 4], gap="0.75rem"),
    class_="about-header",
)

# ---------------------------------------------------------------- Dashboard (under the header)
dashboard_page = ui.layout_sidebar(
    # filters sit next to the charts they control, below the header
    ui.sidebar(
        ui.h6("Global Filters", class_="fw-bold mb-0"),
        ui.input_select("year", "Year", YEARS, selected=DEFAULTS["year"]),
        ui.input_select("district", "District", DISTRICTS, selected=DEFAULTS["district"]),
        # police district key, right under the control it explains (collapsed to save space)
        ui.accordion(
            ui.accordion_panel("Police district key", ui.output_ui("district_key")),
            open=False,
        ),
        ui.h6("Specific Filters", class_="fw-bold mb-0"),
        ui.hr(style="margin: 0;"),
        ui.input_slider("n", "Number of crime types (Pie Chart)", 1, 14, DEFAULTS["n"]),
        ui.input_selectize("crime", "Crime type", CRIME_CHOICES, selected=DEFAULTS["crime"]),
        ui.input_action_button("reset", "Reset filters"),
        open="desktop",
        gap="0.4rem",
        width=250,
    ),
    # outputs go in the main area
    # row 1: KPI value boxes (filtered by year and district), each with a comparison underneath
    ui.layout_columns(
        kpi_box("Arrest rate", "arrest", "handcuffs"),
        kpi_box("Total incidents", "total", "triangle-exclamation"),
        kpi_box("Avg incidents / month", "month", "calendar-days"),
        kpi_box("Domestic share", "domestic", "house"),
        fill=False,
        gap="0.75rem",
    ),
    # ================= Q1
    section("1. Which types of crime are committed most?"),
    ui.card(
        header_with_info("Which crimes are most common?",
                         "Left: the top N crime types for the selected year and district. Right: what's inside 'Other'. "
                         "Slices under 8% aren't labeled; hover over them to see the crime type and count. "
                         "The crime type picked in the sidebar is pulled out and outlined in blue."),
        output_widget("pie"),
        full_screen=True,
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
                             "Hover for the district name and counts."),
            output_widget("district_arrest"),
            full_screen=True,
        ),
        col_widths=[6, 6],
    ),
    ui.card(
        header_with_info("Are arrests becoming more or less common?",
                         "Red: arrest rate for the selected crime type in each year, for the selected district "
                         "(or all of Chicago). Grey dashed: all crime types combined. The selected year has a "
                         "larger marker. 2026 is a partial year."),
        output_widget("arrest_trend"),
        full_screen=True,
    ),
    # ================= Q3
    section("3. Where does crime happen in Chicago?"),
    ui.card(
        header_with_info("Where it happened",
                         "Left: the whole city, with the selected district outlined. "
                         "Right: zoomed into the selected district."),
        ui.output_plot("map", height="440px"),
        full_screen=True,
    ),
    ui.layout_columns(
        ui.card(
            header_with_info("Which districts have the most incidents?",
                             "Number of incidents of the selected crime type in each police district for the "
                             "selected year, busiest at the top. The selected district is blue. "
                             "These are counts, not rates: districts differ in size and population."),
            output_widget("district_bar"),
            full_screen=True,
        ),
        ui.card(
            header_with_info("What kinds of places?",
                             "The 10 most common types of place (as recorded by police) for the selected crime "
                             "type, year and district, as a share of all those incidents."),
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
    fillable=False,
)

# page styles: the header gets a light band; the filters stay in view while scrolling the charts
PAGE_CSS = """
html { font-size: 14px; }   /* smaller base text, closer to a notebook */
.about-header { background: #f4f6fa; border-radius: 8px; padding: 0.9rem 1.1rem; margin: 0.5rem 0 0.75rem; }
.about-header .card { background: white; }
.card { margin-bottom: 0.75rem; }
.card-header { padding: 0.35rem 0.75rem; font-weight: 600; }
.card-body { padding: 0.4rem 0.6rem; }
.bslib-value-box .value-box-value { font-size: 1.6rem; }
.bslib-sidebar-layout > .sidebar > .sidebar-content { position: sticky; top: 0.5rem;
    max-height: calc(100vh - 1rem); overflow-y: auto; }
"""

# UI: one scrolling page, the About header on top and the interactive dashboard under it
app_ui = ui.page_fluid(
    ui.tags.style(PAGE_CSS),
    about_header,
    dashboard_page,
    title="Chicago Crime Dashboard",
)

# ---------------------------------------------------------------- server
def server(input, output, session):
    # ---------------- Key insights: static, they don't use any inputs
    @render.plot
    def insight_top():
        return small_barh(INSIGHT_TOP, COUNT, lambda v: f"{v:,.0f}", "Reported incidents")

    @render.plot
    def insight_month():
        fig, ax = small_fig()
        x = INSIGHT_MONTHLY.index.to_timestamp()
        ax.plot(x, INSIGHT_MONTHLY.values, color=COUNT, linewidth=1.5)
        ax.scatter([peak], [INSIGHT_MONTHLY.max()], color=COUNT, s=12, zorder=3)
        ax.set_ylim(0, INSIGHT_MONTHLY.max() * 1.15)
        years = [pd.Timestamp(y, 7, 1) for y in (2023, 2024, 2025)]   # one label per year, mid-year
        ax.set_xticks(years, [str(y.year) for y in years])
        ax.yaxis.set_major_formatter(lambda v, _: f"{v / 1000:.0f}k")
        ax.set_ylabel("Incidents per month", fontsize=7)
        ax.grid(axis="y", alpha=0.25)
        fig.tight_layout(pad=0.4)
        return fig

    @render.plot
    def insight_arrest():
        return small_barh(INSIGHT_ARREST, ARREST, lambda v: f"{v:.0%}", "Share ending in an arrest")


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
        return "Chicago" if d == "All" else f"District {d} ({dname(d)})"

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

    # e.g. "Ranks 4th of 22 Chicago districts" (1st = highest; the info popovers say so)
    def district_rank(values):
        n = len(REAL_DISTRICTS)
        rank = int(values.reindex(REAL_DISTRICTS).rank(ascending=False, method="min")[district()])
        return f"Ranks {ordinal(rank)} of {n} Chicago districts"

    # popover sentence explaining what the rank means (only when a district is selected)
    def rank_note_text(what):
        if district() == "All":
            return ""
        return (f" Rank: 1st = {what} among Chicago's {len(REAL_DISTRICTS)} police districts "
                f"(districts 31 and 61 are left out).")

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
            return f"{share:.1f}% of Chicago's total · {district_rank(year_df().groupby('District').size())}"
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
                f"The change is in percentage points (pts) vs. last year{same_period_note()}."
                + rank_note_text("the highest arrest rate"))

    @render.text
    def info_total():
        text = (f"Every incident reported to police in {place()} during {input.year()}, "
                f"all crime types combined.")
        if is_partial():
            text += (f" {input.year()} is incomplete (the data ends on {LAST_DATE_TEXT}), so the change "
                     f"compares it to the same stretch of {int(input.year()) - 1} (January 1 to "
                     f"{last_date:%B} {last_date.day}), not the full year.")
        return text + rank_note_text("the most incidents")

    @render.text
    def info_month():
        d = full_months_df()
        months = d["month"].nunique()
        text = (f"{len(d):,} incidents in {place()} over {months} months of {input.year()}, "
                f"divided by {months}.")
        if district() != "All":
            text += " 'Average district' is the same figure for a typical district (excluding 31 and 61)."
        text += " The change compares it to the same months of last year."
        if is_partial():
            text += (f" The data ends on {LAST_DATE_TEXT}, so {MONTHS[PARTIAL_MONTH[1] - 1]} "
                     f"is left out because it isn't complete.")
        return text

    @render.text
    def info_domestic():
        d = filtered_df()
        return (f"{int(d['Domestic'].sum()):,} of {len(d):,} incidents in {place()} during "
                f"{input.year()} were flagged as domestic. {GLOSSARY['Domestic']} "
                f"The change is in percentage points (pts) vs. last year{same_period_note()}."
                + rank_note_text("the highest domestic share"))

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

        # two pies side by side: top N on the left, what's inside "Other" on the right
        fig = make_subplots(rows=1, cols=2, specs=[[{"type": "domain"}, {"type": "domain"}]],
                            subplot_titles=[f"Top {n} crime types", 'What\'s inside "Other"'],
                            horizontal_spacing=0.06)
        for col, data in [(1, top), (2, rest)]:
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
            ), row=1, col=col)
        fig.update_layout(title=dict(text=title, font_size=15), height=400, showlegend=False,
                          margin=dict(l=10, r=10, t=70, b=10))
        fig.update_annotations(font_size=13, yshift=10)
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

        fig.update_layout(
            barmode="stack", height=max(360, 22 * len(rows) + 110), bargap=0.25,
            xaxis=dict(range=[0, 1.15], tickvals=[0, 0.25, 0.5, 0.75, 1],
                       tickformat=".0%", title="Share of incidents (%)"),
            yaxis=dict(tickfont=dict(size=10), tickmode="array", tickvals=names, ticktext=tick_text,
                       title="Crime type"),
            legend=dict(orientation="h", y=-0.12, yanchor="top", x=0),
            margin=dict(l=10, r=10, t=30, b=70),   # no chart title, just room for the "Incidents" label
        )
        fig.update_traces(textfont_size=11, cliponaxis=False)
        return fig

    # two-panel map
    @render.plot
    def map():
        year, dist = input.year(), district()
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
            district_gdf.boundary.plot(ax=ax, color="grey", linewidth=0.6)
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

    # ---------------- police district key: list of districts, selected one highlighted
    @render.ui
    def district_key():
        rows = []
        for d in REAL_DISTRICTS:
            chosen = d == district()
            style = (f"border-left: 4px solid {SELECT}; padding: 0.1rem 0.4rem; "
                     + (f"background: {SELECT}; color: white; font-weight: 700;" if chosen else ""))
            rows.append(ui.div(ui.tags.b(f"{ordinal(d)} "), dname(d), style=style))
        return ui.div(
            *rows,
            ui.p("Districts 31 and 61 aren't listed: they have very few incidents.",
                 class_="text-muted mt-1 mb-0"),
            style="display: grid; gap: 0.25rem; font-size: 0.8rem;",
        )

    # ---------------- line chart: selected district vs. the average of the other districts
    @render_plotly
    def line():
        year, dist = int(input.year()), district()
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
                          hovermode="x unified", height=360,
                          legend=dict(orientation="h", y=1.02, yanchor="bottom", x=1, xanchor="right"),
                          margin=dict(l=10, r=240, t=70, b=30))
        fig.update_xaxes(tickmode="array", tickvals=list(range(1, 13)),
                         ticktext=[m[:3] for m in MONTHS], title="Month", range=[0.5, 12.5])
        fig.update_yaxes(title="Incidents per month (count)", rangemode="tozero")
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
        hover = [f"<b>District {int(i)} – {dname(int(i))}</b><br>"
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
            title=dict(text=title, font_size=14), height=380,
            xaxis=dict(title="Police district (sorted by arrest rate)", type="category",
                       tickmode="array", tickvals=labels, ticktext=tick_text, tickangle=0),
            yaxis=dict(title="Arrest rate (% of incidents)", tickformat=".0%",
                       range=[0, max(g["rate"].max() if len(g) else 0, 0.01) * 1.2]),
            margin=dict(l=10, r=10, t=50, b=40))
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
            title=dict(text=title, font_size=15), height=340, hovermode="x unified",
            legend=dict(orientation="h", y=1.02, yanchor="bottom", x=1, xanchor="right"),
            xaxis=dict(title="Year", tickmode="array", tickvals=years,
                       ticktext=[f"{y}*" if y == PARTIAL_MONTH[0] else str(y) for y in years]),
            yaxis=dict(title="Arrest rate (% of incidents)", tickformat=".0%",
                       # scale to whichever line is higher, so neither gets cut off (and never past 100%)
                       range=[0, min(max(rate.max() if len(valid) else 0,
                                         base.max() if base is not None and base.notna().any() else 0,
                                         0.01) * 1.2, 1.05)]),
            margin=dict(l=10, r=150, t=70, b=60))
        return fig

    # ---------------- Q3: incidents per district, sorted
    @render_plotly
    def district_bar():
        counts = (by_crime(year_df()).groupby("District").size()
                    .reindex(REAL_DISTRICTS, fill_value=0).sort_values())   # busiest ends up on top
        names = [f"{k} – {dname(k)}" for k in counts.index]
        text = [f"{v:,}" for v in counts.values]
        hover = [f"<b>District {nm}</b><br>{v:,} incidents ({v / max(counts.sum(), 1):.1%} of the city)"
                 for nm, v in zip(names, counts.values)]
        chosen = [k == district() for k in counts.index]
        tick_text = [f"<b><span style='color:{SELECT}'>{nm}</span></b>" if c else nm
                     for nm, c in zip(names, chosen)]

        fig = go.Figure(go.Bar(
            x=counts.values, y=names, orientation="h",
            marker_color=[SELECT if c else COUNT for c in chosen],
            text=text, textposition="outside", cliponaxis=False, textfont_size=10,
            hovertext=hover, hoverinfo="text"))
        fig.update_layout(
            height=440,
            xaxis=dict(title="Number of incidents (count)", range=[0, max(counts.max(), 1) * 1.3]),
            yaxis=dict(title="Police district", tickmode="array", tickvals=names, ticktext=tick_text,
                       tickfont=dict(size=10)),
            margin=dict(l=10, r=20, t=10, b=40))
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
        fig.update_layout(
            height=440,
            xaxis=dict(title="Share of incidents (%)", tickformat=".0%",
                       range=[0, (share.max() if len(share) else 0.1) * 1.25]),
            yaxis=dict(title="Type of place", tickfont=dict(size=10)),
            margin=dict(l=10, r=20, t=10, b=40))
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
