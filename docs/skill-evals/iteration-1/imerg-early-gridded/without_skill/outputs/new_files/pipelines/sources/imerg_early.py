"""NASA GPM IMERG Early Run daily rainfall, V07, 0.1 degree (GES DISC product GPM_3IMERGDE).

Needs a free NASA Earthdata login: set EARTHDATA_USERNAME and EARTHDATA_PASSWORD (or
EARTHDATA_TOKEN) in .env, and authorise the "NASA GESDISC DATA ARCHIVE" application in the
Earthdata profile, or every download is refused with 401/403. Without a login, fetching is skipped
(not an error) and existing raw files are still harmonised.

The granule is found through NASA's CMR search (earthaccess), so a new letter in the file version
(V07B, V07C, ...) is picked up without code changes. The global file is about 30 MB, so it is
downloaded, cut to the pilot window plus a margin, and only the crop is kept in the raw zone. The
crop holds every variable of the original with its values, types and attributes untouched.

The Early run is the satellite-only estimate made about 4 hours after observation; the daily file
appears about a day after the date. It is not gauge-corrected (that is the Final run, months
later), so it suits near-real-time use, not training labels. The day is 00:00-23:59:59 UTC.
"""

import os
import re
import time
from datetime import date
from pathlib import Path

import numpy as np
import requests
import xarray as xr

from api.config import settings
from pipelines import store
from pipelines.grid import empty_dataset, regrid

NAME = "imerg_early"
SHORT_NAME = "GPM_3IMERGDE"  # IMERG Early Run, daily, 0.1 degree
VERSION = "07"
MARGIN = 1.0  # degrees kept around the pilot box
TRIES = 4  # download attempts; backoff waits 10, 20, 40 s
MIN_SAMPLES = 24  # a daily value built from fewer of the 48 half-hours is treated as missing
DAILY_UNITS = {"mm", "mm/day", "mm day-1", "mm d-1", "mm/d"}  # one day of rain, in mm
HDF5_SIGNATURE = b"\x89HDF\r\n\x1a\n"  # every netCDF-4 file starts with this

_session_cache: requests.Session | None = None


def _pattern(day: date) -> re.Pattern:
    return re.compile(
        rf"^3B-DAY-E\.MS\.MRG\.3IMERG\.{day:%Y%m%d}-S000000-E235959\.V{VERSION}[A-Z]*\.nc4$"
    )


def _raw_path(day: date) -> Path | None:
    return store.latest_raw(NAME, day, f"3B-DAY-E.MS.MRG.3IMERG.{day:%Y%m%d}-*.pilot.nc4")


def pick_url(links: list[str], day: date) -> str | None:
    """The download link for `day`. None when there is none (not published yet).

    Several matches mean several file versions: the latest letter wins. Raises when CMR returned
    links but none has the expected name, because then the product has changed.
    """
    pattern = _pattern(day)
    https = [link for link in links if link.startswith("https://")]
    matches = sorted(
        (link for link in https if pattern.match(link.rsplit("/", 1)[-1])),
        key=lambda link: link.rsplit("/", 1)[-1],
    )
    if matches:
        return matches[-1]
    if https:
        raise ValueError(f"No {SHORT_NAME} file for {day} among the links CMR returned: {https}")
    return None


def _search(day: date) -> list[str]:
    """Download links of the granules covering `day`. CMR search needs no login."""
    import earthaccess  # imported here: it is slow to import and only fetch needs it

    granules = earthaccess.search_data(
        short_name=SHORT_NAME,
        version=VERSION,
        temporal=(f"{day.isoformat()}T00:00:00Z", f"{day.isoformat()}T23:59:59Z"),
    )
    return [link for g in granules for link in g.data_links(access="external")]


def has_login() -> bool:
    token = os.getenv("EARTHDATA_TOKEN")
    return bool(token or (os.getenv("EARTHDATA_USERNAME") and os.getenv("EARTHDATA_PASSWORD")))


def _session() -> requests.Session:
    """An Earthdata-authorised session, made once per process. Never prompts for a password."""
    global _session_cache
    if _session_cache is None:
        if not has_login():
            raise store.MissingCredentials(
                "set EARTHDATA_USERNAME and EARTHDATA_PASSWORD (or EARTHDATA_TOKEN) in .env"
            )
        import earthaccess

        auth = earthaccess.login(strategy="environment")  # only .env: cron must never prompt
        if not getattr(auth, "authenticated", False):
            raise RuntimeError("Earthdata login failed: check the credentials in .env")
        _session_cache = earthaccess.get_requests_https_session()
    return _session_cache


def _download(session: requests.Session, url: str, dest: Path) -> None:
    """Stream `url` to `dest`. Retries network errors, 429 and 5xx; a broken file is removed."""
    for attempt in range(TRIES):
        try:
            with session.get(url, stream=True, timeout=(30, 300)) as resp:
                if resp.status_code in (401, 403):
                    raise PermissionError(
                        f"{resp.status_code} from {url}: Earthdata refused the login. Check the "
                        "credentials and that the 'NASA GESDISC DATA ARCHIVE' application is "
                        "authorised in your Earthdata profile."
                    )
                if resp.status_code == 429 or resp.status_code >= 500:
                    raise requests.HTTPError(f"{resp.status_code} from {url}", response=resp)
                resp.raise_for_status()
                with dest.open("wb") as f:
                    for chunk in resp.iter_content(chunk_size=1 << 20):
                        f.write(chunk)
        except requests.RequestException as exc:
            dest.unlink(missing_ok=True)
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status is not None and status != 429 and status < 500:
                raise  # a 4xx will not fix itself
            if attempt == TRIES - 1:
                raise
            time.sleep(10 * 2**attempt)
            continue
        except BaseException:
            dest.unlink(missing_ok=True)
            raise
        with dest.open("rb") as f:
            head = f.read(len(HDF5_SIGNATURE))
        if head != HDF5_SIGNATURE:
            dest.unlink()
            raise ValueError(
                f"{url} did not return a netCDF-4 file (an Earthdata login page?). "
                "Check the Earthdata credentials."
            )
        return


def _open(path: Path, **kwargs) -> xr.Dataset:
    """Daily files keep the variables at the root; HDF5 IMERG files keep them in group 'Grid'."""
    ds = xr.open_dataset(path, **kwargs)
    if "precipitation" in ds.data_vars:
        return ds
    ds.close()
    return xr.open_dataset(path, group="Grid", **kwargs)


def crop(full: Path, out: Path) -> None:
    """Write the pilot window (plus MARGIN) of a global IMERG file. Values are not decoded."""
    min_lon, min_lat, max_lon, max_lat = settings.pilot_bbox
    with _open(full, mask_and_scale=False, decode_times=False) as src:
        lon_up = bool(src["lon"][-1] > src["lon"][0])
        lat_up = bool(src["lat"][-1] > src["lat"][0])
        lon_lo, lon_hi = min_lon - MARGIN, max_lon + MARGIN
        lat_lo, lat_hi = min_lat - MARGIN, max_lat + MARGIN
        part = src.sel(
            lon=slice(lon_lo, lon_hi) if lon_up else slice(lon_hi, lon_lo),
            lat=slice(lat_lo, lat_hi) if lat_up else slice(lat_hi, lat_lo),
        ).load()
    if part.sizes["lon"] == 0 or part.sizes["lat"] == 0:
        raise ValueError(f"{full.name} does not cover the pilot box")
    for var in part.variables.values():
        var.encoding = {}  # drop chunk sizes etc. of the global file
    part.attrs["hazardlens_crop"] = (
        f"cut from {full.name} to lon {lon_lo:g}..{lon_hi:g}, lat {lat_lo:g}..{lat_hi:g}; "
        "values unchanged"
    )
    tmp = out.with_name(out.name + ".part")
    part.to_netcdf(tmp, encoding={v: {"zlib": True} for v in part.data_vars})
    tmp.replace(out)


def fetch(day: date, force: bool = False) -> list[Path]:
    """Early-run files are not revised once published, so `force` changes nothing here."""
    if _raw_path(day) is not None:
        return []
    session = _session()  # check the login first, so a missing one is reported, not hidden
    url = pick_url(_search(day), day)
    if url is None:
        return []  # not published yet
    name = url.rsplit("/", 1)[-1]
    folder = store.raw_dir(NAME, day)
    folder.mkdir(parents=True, exist_ok=True)
    full = folder / (name + ".download")
    path = folder / name.replace(".nc4", ".pilot.nc4")
    try:
        _download(session, url, full)
        crop(full, path)
    finally:
        full.unlink(missing_ok=True)
    store.log_download(NAME, day, path, url)
    return [path]


def harmonize(day: date) -> xr.Dataset | None:
    path = _raw_path(day)
    if path is None:
        return None
    with _open(path, decode_times=False) as src:
        rain = src["precipitation"]
        units = rain.attrs.get("units")
        if units not in DAILY_UNITS:
            raise ValueError(f"{path.name}: precipitation units {units!r}, expected mm per day")
        if "time" in rain.dims:
            rain = rain.squeeze("time", drop=True)  # fails if the file holds more than one day
        rain = rain.transpose("lat", "lon")  # IMERG stores (lon, lat)
        data = rain.values.astype("float32")
        lons, lats = rain["lon"].values, rain["lat"].values
        few = np.zeros(data.shape, dtype=bool)
        if "precipitation_cnt" in src:
            count = src["precipitation_cnt"]
            if "time" in count.dims:
                count = count.squeeze("time", drop=True)
            few = count.transpose("lat", "lon").values < MIN_SAMPLES
    data[data < 0] = np.nan
    data[few] = np.nan
    ds = empty_dataset([np.datetime64(day.isoformat())])
    grid = regrid(data, lons, lats, method="average")  # same 0.1 deg, cells offset by half
    ds["precipitation"] = (
        ("time", "lat", "lon"),
        grid[None, :, :],
        {"units": "mm", "accumulation": "1 day starting at `time` (UTC)"},
    )
    ds.attrs = {
        "source": NAME,
        "product": f"{SHORT_NAME} V{VERSION} (IMERG Early Run, daily)",
        "raw_file": path.name,
        "time_zone": "UTC",
        "cells_with_few_samples": int(few.sum()),
    }
    return ds
