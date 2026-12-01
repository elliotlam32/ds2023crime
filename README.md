# ds2023crime
public repo for group project. 

binder url

[https://hub.gesis.mybinder.org/user/elliotlam32-ds2023_crime_binder-tft3hq94/voila/render/voila_playground.ipynb?token=DWA1W5xCRQOWbKbrL8chbA
](https://mybinder.org/v2/gh/elliotlam32/ds2023_crime_binder/HEAD?urlpath=voila%2Frender%2Fvoila_playground.ipynb)

# instructions

use "pip install -r requirements.txt" to install required packages
install git lfs in directory with repo

# to do list
- polish dashboard
- add descriptions throughout dashboard
- go through checklist
- make sure the visualizations answer questions
- fix or change the bottom left matrix plot/wide table
- Replace Graph titles with better naming schemes


**Download Instructions for Data**
The Chicago Crime dataset is simply too large to be stored on GitHub. To download the version we're using for this project, go to 

https://data.cityofchicago.org/Public-Safety/Crimes-2001-to-Present/ijzp-q8t2/explore/query/SELECT%0A%20%20%60date%60%2C%0A%20%20%60block%60%2C%0A%20%20%60primary_type%60%2C%0A%20%20%60description%60%2C%0A%20%20%60location_description%60%2C%0A%20%20%60arrest%60%2C%0A%20%20%60domestic%60%2C%0A%20%20%60district%60%2C%0A%20%20%60fbi_code%60%2C%0A%20%20%60x_coordinate%60%2C%0A%20%20%60y_coordinate%60%2C%0A%20%20%60year%60%2C%0A%20%20%60latitude%60%2C%0A%20%20%60longitude%60%2C%0A%20%20%60id%60%2C%0A%20%20%60updated_on%60%0AWHERE%20%60year%60%20%3E%202018%0AORDER%20BY%20%60date%60%20DESC%20NULL%20FIRST/page/filter

and export the data with the preset query

code to run in anaconda prompt cause im a lazy bum

conda activate base
cd Documents/Courses/ds2023crime
python shiny_dashboard_draft.py
