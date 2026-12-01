"""NASA GPM IMERG Early Run daily rainfall, V07 (GPM_3IMERGDE.07), 0.1 degree. Earthdata account.

What    Satellite rain estimate (multi-satellite microwave plus infrared). The Early Run is the
        quick-look run: it uses only data available a few hours after observation, with no
        gauge correction, so it is less accurate than the Late and Final runs. We want it for
        its latency (for the nowcast work), not as ground truth.
Grid    0.1 degree cells; centres at x.x5 in both lon and lat. With the default PILOT_BBOX the
        pilot lats line up with IMERG and the pilot lons sit half a cell off, so bilinear
        regridding gives the mean of the two IMERG cells either side.
Day     One file per UTC day, 00:00:00 to 23:59:59 UTC. No IST conversion is needed.
Latency The daily Early file is made from the half-hourly Early files (about 4 h behind real
        time), so a day appears some time on the following UTC day. Today is never fetched.
Account Earthdata login (EARTHDATA_USERNAME / EARTHDATA_PASSWORD in .env) and, once, approving
        the "NASA GESDISC DATA ARCHIVE" application in the Earthdata profile. Without that
        approval the server answers with a web page instead of data; fetch refuses to save it.

How     1. Find the file for the day in NASA's CMR granule search (public JSON API, no login).
           Not listed means not published: fetch returns [] and the run says "no data".
        2. Ask the GES DISC OPeNDAP server for the pilot window plus MARGIN only, returned as
           netCDF-4. The saved raw file is that crop (a few KB instead of the global file),
           with values untouched.

Untested live: written without network or an Earthdata account. The CMR query, the OPeNDAP
URL form and the variable layout follow NASA's documentation as we understand it; the test
fixture is synthetic. Replace it with a real crop after the first successful download.

Quirks  - The file version letter (V07A, V07B, ...) changes when NASA reprocesses; the newest
          one listed is taken. A forced re-fetch saves a new file; the newest name wins.
        - precipitation is stored as (time, lon, lat), lon before lat. The OPeNDAP request
          follows that order and harmonize transposes by name.
        - V07 daily precipitation is labelled mm/day (V06 used mm, both mean a daily total);
          a rate in mm/hr is multiplied by 24. Any other unit is an error.
        - Missing cells are -9999.9 (_FillValue); negatives are set to missing.
        - Time is decoded here from its units ("seconds since 1970-01-01"), not by xarray,
          because IMERG files may label their calendar "julian", which xarray would decode
          as Julian-calendar dates.
"""

import os
import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse

import numpy as np
import requests
import xarray as xr

from api.config import settings
from pipelines import store
from pipelines.grid import empty_dataset, regrid

NAME = "imerg"
SHORT_NAME = "GPM_3IMERGDE"
VERSION = "07"
CMR_URL = "https://cmr.earthdata.nasa.gov/search/granules.json"
OPENDAP = "https://gpm1.gesdisc.eosdis.nasa.gov/opendap/GPM_L3/GPM_3IMERGDE.07"
URS_HOST = "urs.earthdata.nasa.gov"
RES = 0.1
N_LON, N_LAT = 3600, 1800  # global grid: lon -179.95..179.95, lat -89.95..89.95
MARGIN = 0.25  # degrees around the pilot box
FILE_RE = re.compile(
    r"3B-DAY-E\.MS\.MRG\.3IMERG\.(?P<day>\d{8})-S000000-E235959\.(?P<version>V07[A-Z])\.nc4"
)
PATTERN = "3B-DAY-E.*.pilot.*.nc4"
LOGIN_HINT = (
    "Earthdata refused the login. Check EARTHDATA_USERNAME and EARTHDATA_PASSWORD in .env, and "
    "approve the 'NASA GESDISC DATA ARCHIVE' application in your Earthdata profile "
    "(https://urs.earthdata.nasa.gov)."
)
NETCDF_MAGIC = (b"\x89HDF\r\n\x1a\n", b"CDF\x01", b"CDF\x02", b"CDF\x05")
PER_DAY = {"mm": 1.0, "mm/day": 1.0, "mm/d": 1.0, "mm day-1": 1.0, "mm d-1": 1.0}
PER_HOUR = {"mm/hr": 24.0, "mm/h": 24.0, "mm hr-1": 24.0, "mm h-1": 24.0}


class EarthdataSession(requests.Session):
    """Sends the Earthdata login to urs.earthdata.nasa.gov over HTTPS, and nowhere else.

    GES DISC redirects a data request to URS; URS checks the login and redirects back, and
    GES DISC then sets a cookie. requests drops credentials on a redirect to another host, so
    the login is added back here for URS only. The data server never sees the password.
    """

    def __init__(self, username: str, password: str):
        super().__init__()
        self._login = (username, password)

    def rebuild_auth(self, prepared_request, response):
        prepared_request.headers.pop("Authorization", None)
        url = urlparse(prepared_request.url)
        if url.scheme == "https" and url.hostname == URS_HOST:
            prepared_request.prepare_auth(self._login)


def _session() -> EarthdataSession:
    username = os.getenv("EARTHDATA_USERNAME", "").strip()
    password = os.getenv("EARTHDATA_PASSWORD", "")
    if not username or not password:
        raise RuntimeError(
            "IMERG needs an Earthdata login: set EARTHDATA_USERNAME and EARTHDATA_PASSWORD "
            "in .env (free account at https://urs.earthdata.nasa.gov)."
        )
    return EarthdataSession(username, password)


def _find(day: date) -> tuple[str, str] | None:
    """(file name, OPeNDAP URL) of the newest file for the day in CMR, or None if not listed."""
    resp = store.http_get(
        CMR_URL,
        params={
            "short_name": SHORT_NAME,
            "version": VERSION,
            "temporal": f"{day:%Y-%m-%d}T00:00:00Z,{day:%Y-%m-%d}T23:59:59Z",
            "page_size": 20,
        },
    )
    found: dict[str, list[str]] = {}
    for entry in resp.json().get("feed", {}).get("entry", []):
        hrefs = [link.get("href", "") for link in entry.get("links", [])]
        for text in (entry.get("title", ""), *hrefs):
            match = FILE_RE.search(text)
            if match and match["day"] == f"{day:%Y%m%d}":
                found.setdefault(match.group(0), []).extend(hrefs)
    if not found:
        return None
    name = max(found, key=lambda n: FILE_RE.search(n)["version"])
    listed = [h for h in found[name] if "/opendap/" in h and h.endswith(name)]
    return name, listed[0] if listed else f"{OPENDAP}/{day:%Y}/{day:%m}/{name}"


def _window() -> tuple[int, int, int, int]:
    """Index ranges (lon first, lon last, lat first, lat last) of the pilot box plus MARGIN."""
    min_lon, min_lat, max_lon, max_lat = settings.pilot_bbox

    def index(value: float, west_or_south_edge: float, n: int) -> int:
        return int(np.clip(np.floor((value - west_or_south_edge) / RES + 1e-6), 0, n - 1))

    return (
        index(min_lon - MARGIN, -180, N_LON),
        index(max_lon + MARGIN, -180, N_LON),
        index(min_lat - MARGIN, -90, N_LAT),
        index(max_lat + MARGIN, -90, N_LAT),
    )


def subset_url(opendap_url: str) -> str:
    """OPeNDAP request for the pilot window as netCDF-4. Dimension order is (time, lon, lat)."""
    i0, i1, j0, j1 = _window()
    constraint = f"precipitation[0:0][{i0}:{i1}][{j0}:{j1}],time,lon[{i0}:{i1}],lat[{j0}:{j1}]"
    return f"{opendap_url}.nc4?{constraint}"


def fetch(day: date, force: bool = False) -> list[Path]:
    if store.latest_raw(NAME, day, PATTERN) and not force:
        return []
    if day >= datetime.now(UTC).date():
        return []  # the UTC day is not over, so its daily file cannot exist yet
    session = _session()
    found = _find(day)
    if found is None:
        return []  # not published yet
    name, opendap_url = found
    url = subset_url(opendap_url)
    try:
        resp = store.http_get(url, timeout=180, session=session)
    except requests.HTTPError as exc:
        status = exc.response.status_code if exc.response is not None else None
        if status == 404:
            return []  # listed in CMR but not on the server yet
        if status in (401, 403):
            raise RuntimeError(LOGIN_HINT) from exc
        raise
    if not resp.content.startswith(NETCDF_MAGIC):
        raise RuntimeError(f"Expected netCDF from {url}, got something else. {LOGIN_HINT}")
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    raw_name = f"{name.removesuffix('.nc4')}.pilot.{stamp}.nc4"
    return [store.write_raw(NAME, day, raw_name, resp.content, url)]


def _file_day(src: xr.Dataset) -> date | None:
    """The day the file says it holds, from undecoded time; None if it cannot tell."""
    if "time" not in src.variables:
        return None
    units = str(src["time"].attrs.get("units", ""))
    match = re.match(r"(seconds|days) since 1970-01-01", units)
    if not match:
        return None
    value = float(np.asarray(src["time"].values).ravel()[0])
    seconds = value if match[1] == "seconds" else value * 86400
    return (datetime(1970, 1, 1, tzinfo=UTC) + timedelta(seconds=seconds)).date()


def harmonize(day: date) -> xr.Dataset | None:
    path = store.latest_raw(NAME, day, PATTERN)
    if path is None:
        return None
    with xr.open_dataset(path, engine="netcdf4", decode_times=False) as src:
        src.load()
    held = _file_day(src)
    if held is not None and held != day:
        raise ValueError(f"{path.name} holds {held}, not {day}")

    rain = src["precipitation"]
    units = str(rain.attrs.get("units", "")).strip()
    if units in PER_DAY:
        factor = PER_DAY[units]
    elif units in PER_HOUR:
        factor = PER_HOUR[units]
    else:
        raise ValueError(f"{path.name}: unexpected precipitation units {units!r}")
    if "time" in rain.dims:
        rain = rain.isel(time=0)
    rain = rain.transpose("lat", "lon")
    lons, lats = rain["lon"].values, rain["lat"].values
    min_lon, min_lat, max_lon, max_lat = settings.pilot_bbox
    if lons.min() > min_lon or lons.max() < max_lon or lats.min() > min_lat or lats.max() < max_lat:
        raise ValueError(f"{path.name} does not cover the pilot box")

    data = rain.values.astype("float32") * factor
    data[data < 0] = np.nan  # fill values that were not caught as _FillValue
    grid = regrid(data, lons, lats, method="bilinear")
    ds = empty_dataset([np.datetime64(day.isoformat())])
    ds["precipitation"] = (
        ("time", "lat", "lon"),
        grid[None, :, :],
        {
            "units": "mm",
            "accumulation": "1 day starting at `time` (UTC)",
            "product": "IMERG Early Run V07 (satellite only, no gauge correction)",
        },
    )
    ds.attrs = {"source": NAME, "raw_file": path.name, "time_zone": "UTC"}
    return ds
