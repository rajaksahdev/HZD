"""Writes the IMERG test fixtures. SYNTHETIC: made without network or an Earthdata account.

The netCDF file has the shape we expect from the GES DISC OPeNDAP crop of GPM_3IMERGDE V07 for
the default pilot box plus 0.25 degree: precipitation (time, lon, lat) in mm/day, _FillValue
-9999.9, time in seconds since 1970-01-01 with calendar "julian". The rain values are made up.
cmr_granules.json has the shape of a CMR granule search answer, trimmed to the fields we read.

Replace both with real ones cut from the first successful download, keeping values as they are:
python tests/fixtures/imerg/make_fixture.py
"""

import json
from datetime import date
from pathlib import Path

import netCDF4
import numpy as np

HERE = Path(__file__).parent
DAY = date(2025, 7, 20)
NAME = f"3B-DAY-E.MS.MRG.3IMERG.{DAY:%Y%m%d}-S000000-E235959.V07B.nc4"
LON_IDX = np.arange(2524, 2534)  # 72.45 .. 73.35
LAT_IDX = np.arange(1086, 1097)  # 18.65 .. 19.65


def write_netcdf(path: Path) -> None:
    lons = np.round(-179.95 + 0.1 * LON_IDX, 2).astype("float32")
    lats = np.round(-89.95 + 0.1 * LAT_IDX, 2).astype("float32")
    i, j = np.meshgrid(np.arange(lons.size), np.arange(lats.size), indexing="ij")
    rain = (40 + 9 * j + 4 * i + 15 * np.sin(i * j / 7)).astype("float32")  # (lon, lat)
    rain[0, 0] = -9999.9  # a missing cell in the margin
    with netCDF4.Dataset(path, "w", format="NETCDF4") as nc:
        nc.comment = "SYNTHETIC test fixture shaped like a GPM_3IMERGDE V07 OPeNDAP crop"
        nc.createDimension("time", 1)
        nc.createDimension("lon", lons.size)
        nc.createDimension("lat", lats.size)
        t = nc.createVariable("time", "i4", ("time",))
        t.units = "seconds since 1970-01-01 00:00:00 UTC"
        t.calendar = "julian"
        t[:] = [(DAY - date(1970, 1, 1)).days * 86400]
        x = nc.createVariable("lon", "f4", ("lon",))
        x.units = "degrees_east"
        x[:] = lons
        y = nc.createVariable("lat", "f4", ("lat",))
        y.units = "degrees_north"
        y[:] = lats
        p = nc.createVariable(
            "precipitation", "f4", ("time", "lon", "lat"), zlib=True, fill_value=np.float32(-9999.9)
        )
        p.units = "mm/day"
        p.long_name = "Daily mean precipitation rate (combined microwave-IR) estimate"
        p[:] = rain[None, :, :]


def write_cmr(path: Path) -> None:
    month = f"{DAY:%Y}/{DAY:%m}"
    answer = {
        "feed": {
            "title": "ECHO granule metadata",
            "entry": [
                {
                    "title": f"GPM_3IMERGDE.07:{NAME}",
                    "producer_granule_id": NAME,
                    "time_start": f"{DAY}T00:00:00.000Z",
                    "time_end": f"{DAY}T23:59:59.999Z",
                    "links": [
                        {
                            "rel": "http://esipfed.org/ns/fedsearch/1.1/data#",
                            "href": "https://data.gesdisc.earthdata.nasa.gov/data/GPM_L3/"
                            f"GPM_3IMERGDE.07/{month}/{NAME}",
                        },
                        {
                            "rel": "http://esipfed.org/ns/fedsearch/1.1/service#",
                            "href": "https://gpm1.gesdisc.eosdis.nasa.gov/opendap/GPM_L3/"
                            f"GPM_3IMERGDE.07/{month}/{NAME}",
                        },
                    ],
                }
            ],
        }
    }
    path.write_text(json.dumps(answer, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    write_netcdf(HERE / NAME.replace(".nc4", ".pilot.nc4"))
    write_cmr(HERE / "cmr_granules.json")
