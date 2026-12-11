"""
regions.py
----------
The paper names three regions -- Bay of Bengal, Arabian Sea, Indian Coast --
but never gives exact coordinates for any of them, only the overall study
box (68-97E, 6-37N). The boundaries below are OUR assumption standing in
for that gap, not a value confirmed from the paper's own methodology.
Treat these as a starting point to visually check, not a settled fact.
"""

REGIONS = {
    "arabian_sea": {
        "lon_min": 68.0, "lon_max": 77.0,
        "lat_min": 8.0, "lat_max": 25.0,
    },
    "bay_of_bengal": {
        "lon_min": 80.0, "lon_max": 95.0,
        "lat_min": 5.0, "lat_max": 22.0,
    },
    "indian_coast": {
        "lon_min": 72.0, "lon_max": 88.0,
        "lat_min": 6.0, "lat_max": 20.0,
    },
}
