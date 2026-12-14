"""Stage 8: the demo builds every input the later steps need, in the right order."""

from datetime import date

from scripts import demo


def test_rain_jobs_cover_every_label_year_and_both_forecast_seasons():
    jobs = demo.rain_jobs()
    imd_years = {int(args[1][:4]) for args, _ in jobs if args[-1] == "imd"}
    openmeteo_years = {int(args[1][:4]) for args, _ in jobs if args[-1] == "openmeteo"}
    assert set(demo.label_years()) <= imd_years
    assert set(demo.FORECAST_SEASONS) <= imd_years
    assert set(range(demo.BLEND_YEARS[0], demo.BLEND_YEARS[1] + 1)) <= imd_years
    assert openmeteo_years == set(demo.FORECAST_SEASONS)
    for args, done in jobs:  # the done-file is the last day the job builds
        end = date.fromisoformat(args[3])
        assert done == demo.processed(args[-1], end)


def test_steps_run_inputs_before_models_before_runs():
    names = [name for name, _, _ in demo.STEPS]
    assert names == [
        "static",
        "rain",
        "tide",
        "forecast",
        "flood",
        "heat",
        "blend",
        "today",
        "replay",
        "landslide",
        "impact",
        "slides",  # after landslide (levels) and impact (hillsides, roads)
        "alerts",
        "official",
        "voice",  # after alerts: renders one sent alert in three languages
        "assistant",  # after the runs and alerts it answers from
        "delivery",  # after voice: delivers the heat alert it sent
        "reports",  # after delivery: uses the CONTACT_PEPPER it makes
        "feedback",  # after reports: a cycle reads the validated ones
        "relay",  # needs nothing before it; a simulation
        "console",  # after replay (red drafts) and delivery (keys): an operator drill
        "e2e",  # after everything it chains: forecast to alert to report to model
        "e2e2",  # after e2e: the second plan's chain, cells to a phone's call for help
        "registry",  # last: registers whatever the steps above trained
    ]


def test_heat_split_runs_forward_in_time():
    periods = [(date.fromisoformat(a), date.fromisoformat(b)) for _, a, b in demo.HEAT_SPLIT]
    for (_, end), (start, _) in zip(periods, periods[1:], strict=False):
        assert end < start
    assert demo.HEAT_DATA[0] < periods[0][0] and periods[-1][1] <= demo.HEAT_DATA[1]


def test_demo_reports_never_overwrite_committed_docs():
    assert demo.OUT.parts[-2:] == ("data", "demo")
