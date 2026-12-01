# Chicago Crime Dashboard (Binder)

[![Binder](https://mybinder.org/badge_logo.svg)](https://mybinder.org/v2/gh/elliotlam32/ds2023crime/HEAD?urlpath=voila%2Frender%2Fbinder%2Fvoila_playground.ipynb)

Click the badge to open the dashboard as a Voilà page. The first launch after a push can take several minutes while Binder builds the environment.

## What's in this folder

| File | What it is |
|---|---|
| `voila_playground.ipynb` | The dashboard notebook (the Voilà version of `shiny_playground.py`) |
| `chicago_crimes_2019_2026.csv.gz` | Every row of the Chicago Data Portal download (2019 to Nov 2, 2026), keeping only the 9 columns the dashboard uses |
| `PoliceDistrictDec2012_20261112.geojson` | Police district boundaries for the map |
| `requirements.txt`, `runtime.txt` | The Python packages and version Binder installs |

Because this folder is named `binder/`, Binder takes its setup from here and ignores the `requirements.txt` at the repo root.

## Run it locally

```
cd binder
pip install -r requirements.txt
voila voila_playground.ipynb --show_tracebacks=True
```

Then open http://localhost:8866.

## Notes

- The map uses CARTO's light basemap when a `carto_key.txt` file is in this folder. Otherwise it falls back to Esri's light grey basemap, which needs no key. `carto_key.txt` is git-ignored, so it is never pushed.
- The badge opens the repo's default branch (`main`), so changes have to be merged into `main` before Binder shows them.
- Binder is a free service: sessions end after about 10 minutes idle, and it can be slow or down, so keep a local copy for live demos.
