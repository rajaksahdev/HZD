"""Time machine (Stage 29a): run HazardLens per cell as if it were a past moment.

python -m replay --region mumbai --at 2025-08-19T00:00+05:30
python -m replay --region uttarakhand_alaknanda --at 2024-07-31T00:00+05:30 --scale 1.5
python -m replay --region mumbai --at 2005-07-26T00:00+05:30 --mode observed_as_forecast
python -m replay --events --report docs/replay_cells.md

Only data that existed at the issue time is used (replay/rain.py). Results go to the separate
replay database (replay/db.py), never to live tables; every replay is TEST and none produces,
approves or sends an alert. The rule is the baseline in replay/baseline.py.
"""
