import datetime as dt
import io
import json
import sys
import zipfile
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "src" / "ingest"))

import ausgrid  # noqa: E402
import cer  # noqa: E402
import common  # noqa: E402
import datavic  # noqa: E402
import osm  # noqa: E402
import silo  # noqa: E402

BBOX = "-38.55,144.10,-37.80,145.35"
ARGV = ["task", "--catalog", "c", f"--bbox={BBOX}", "--history-end", "2026-10-31"]


def test_parse_args_accepts_a_bbox_starting_with_a_minus_sign(monkeypatch):
    monkeypatch.setattr(sys, "argv", ARGV)
    args = common.parse_args()
    assert args.bbox == common.Bbox(-38.55, 144.10, -37.80, 145.35)
    assert args.raw_dir == "/Volumes/c/bronze/raw_files"


def make_args(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "argv", ARGV)
    args = common.parse_args()
    monkeypatch.setattr(common.Args, "raw_dir", property(lambda _: str(tmp_path)))
    return args


def test_fetch_raw_saves_the_download(monkeypatch, tmp_path):
    args = make_args(monkeypatch, tmp_path)
    assert common.fetch_raw(args, "a/b.bin", lambda: b"new") == b"new"
    assert (tmp_path / "a" / "b.bin").read_bytes() == b"new"


def failing_download():
    raise ConnectionError("offline")


def test_fetch_raw_falls_back_to_the_saved_copy(monkeypatch, tmp_path):
    args = make_args(monkeypatch, tmp_path)
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "b.bin").write_bytes(b"saved")
    assert common.fetch_raw(args, "a/b.bin", failing_download) == b"saved"


def test_fetch_raw_raises_when_there_is_no_saved_copy(monkeypatch, tmp_path):
    args = make_args(monkeypatch, tmp_path)
    with pytest.raises(ConnectionError):
        common.fetch_raw(args, "a/b.bin", failing_download)


def test_silo_combine_clips_dates_drops_sea_cells_and_rounds():
    times = pd.to_datetime(["2026-10-31", "2026-11-01"])
    land = pd.DataFrame({"time": times, "lat": -38.0000001, "lon": 145.05, "max_temp": [17.900000000000002, 20.0]})
    sea = pd.DataFrame({"time": times, "lat": -38.5, "lon": 145.0, "max_temp": [float("nan"), float("nan")]})
    combined = silo.combine({"max_temp": [land, sea]}, dt.date(2026, 10, 31))

    assert combined["grid_cell"].tolist() == ["-38.00_145.05"]
    assert combined["date"].tolist() == [dt.date(2026, 10, 31)]
    assert combined["max_temp"].tolist() == [17.9]


def test_silo_load_clip_falls_back_to_the_saved_current_year(monkeypatch, tmp_path):
    args = make_args(monkeypatch, tmp_path)
    year = dt.date.today().year
    (tmp_path / "silo").mkdir()
    saved = pd.DataFrame({"time": pd.to_datetime([f"{year}-01-01"]), "lat": [-38.0], "lon": [145.0], "max_temp": [20.0]})
    saved.set_index(["time", "lat", "lon"]).to_xarray().to_netcdf(tmp_path / "silo" / f"{year}.max_temp.nc", engine="h5netcdf")
    monkeypatch.setattr(silo, "read_clip", lambda *_: failing_download())

    assert silo.load_clip(args, "max_temp", year)["max_temp"].tolist() == [20.0]


def test_osm_query_substitutes_the_bbox():
    query = osm.build_query(common.Bbox.parse(BBOX))
    assert "{bbox}" not in query
    assert 'node["power"="pole"](-38.55,144.1,-37.8,145.35)' in query
    assert 'way["natural"="coastline"]' in query


def test_osm_parse_separates_points_lines_and_coastline():
    geometry = [{"lat": -38.0, "lon": 145.0}, {"lat": -38.1, "lon": 145.1}]
    content = json.dumps(
        {
            "elements": [
                {"type": "node", "id": 1, "lat": -38.0, "lon": 145.0, "tags": {"power": "pole"}},
                {"type": "node", "id": 2, "lat": -38.0, "lon": 145.0, "tags": {"power": "pole", "transformer": "distribution"}},
                {"type": "way", "id": 3, "tags": {"power": "minor_line", "voltage": "22000"}, "geometry": geometry},
                {"type": "way", "id": 4, "tags": {"natural": "coastline"}, "geometry": geometry},
            ]
        }
    ).encode()
    tables = osm.parse(content)
    assert tables["osm_power_points"]["has_transformer"].tolist() == [False, True]
    assert tables["osm_power_lines"]["voltage"].tolist() == ["22000"]
    assert tables["coastline"]["osm_id"].tolist() == [4]


def test_datavic_rejects_a_truncated_response():
    content = json.dumps({"numberMatched": 2, "numberReturned": 1, "features": []}).encode()
    with pytest.raises(ValueError):
        datavic.parse(content)


def workbook(header_prefix: str, suffix: str) -> bytes:
    rows = [
        ["Title", None, None, None, None],
        ["Data as at 30/09/2026", None, None, None, None],
        [cer.POSTCODE_COLUMN, f"Historic Total {header_prefix}", f"Jan 2011 - {suffix}", f"Sep 2026 - {suffix}", "Total"],
        [3182, 10, 1, 2, 13],
        [2000, 99, 99, 99, 99],
    ]
    buffer = io.BytesIO()
    pd.DataFrame(rows).to_excel(buffer, sheet_name="SGU-Solar", header=False, index=False)
    return buffer.getvalue()


def test_cer_keeps_victorian_months_and_opening_balance_but_not_totals():
    parsed = cer.parse(workbook("Installations", "Installations Quantity"), workbook("kW", "Rated Power Output In kW"))
    assert set(parsed["postcode"]) == {"3182"}
    assert parsed["installations"].sum() == 13
    assert [str(month) for month in parsed["month"]] == ["2010-12-01", "2011-01-01", "2026-09-01"]


def test_ausgrid_slots_run_from_half_past_midnight_to_midnight():
    csv = (
        "Note\n"
        "Customer,Generator Capacity,Postcode,Consumption Category,date,0:30,1:00,0:00,Row Quality\n"
        "1,3.78,2076,GC,2/07/2012,1,2,4,\n"  # Monday
        "1,3.78,2076,GC,9/07/2012,3,4,6,\n"  # Monday
        "1,3.78,2076,GG,7/07/2012,5,6,8,\n"  # Saturday
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("data.csv", csv)
    shapes = ausgrid.parse(buffer.getvalue())

    weekday = shapes[(shapes["category"] == "general_consumption") & (shapes["day_type"] == "weekday")]
    assert weekday.set_index("half_hour")["mean_kwh"].to_dict() == {0: 2.0, 1: 3.0, 2: 5.0}
    assert set(shapes[shapes["category"] == "gross_generation"]["day_type"]) == {"weekend"}
    assert set(shapes["month"]) == {7}
