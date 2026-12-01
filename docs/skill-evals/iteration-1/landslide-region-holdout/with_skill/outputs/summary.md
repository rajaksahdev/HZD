# Final message (saved by the coordinator from the run's report)

Added the region holdout to the Stage 10 landslide evaluation, with tests and a model card skeleton. Not run on real data (no data/), so no new scores. All 19 tests in tests/test_landslide.py pass (11 new); test_landslide_risk.py still passes; lint clean.

Regions: no district boundary file in the repo, so the area is split at latitude 18.80 N, which falls on an edge of the existing 0.25 degree blocks (no block cut). North: Mumbai, Thane, Navi Mumbai, Panvel, Karjat. South: most of Raigad (Alibag, Pen, Roha, Mahad) plus the Khandala-Lonavala ghat. Train on one, score the other, both directions, each beside the existing block-split score for the same cells.

What the real run writes into docs/model_cards/landslide.md (all by code):
- Counts per region: land cells, blocks, landslide cells, base rate.
- Scores: existing block-split table, then the region holdout table, with slope alone and a random ranking beside the model.
- Final model vs slope alone: 90% range on the difference; verdict "beats" / "worse than" / "does not clearly beat" first.
- Small samples: < 10 landslide cells flagged; a side with none marked "not scored".
- Famous events: 26 Jul 2005 (Saki Naka), 18 Jul 2021 (Chembur, Vikhroli): percentile of each ward's most susceptible cell under both splits (all north, so holdout column from a south-only model).

Things to know: 25 landslide cells in total, mostly Mumbai/Thane, so south numbers may be too thin; no reliability plot (score is a ranking; training up-weights landslide cells); no time split (static map, 2007-2017 inventory too small); Taliye and Irshalwadi left out (no coordinates in the repo); not registered (nothing run); no docs/ROADMAP.md in this copy.

Decision: is the 18.80 N line acceptable for "MMR vs Raigad"? It is not the district boundary (Panvel, Uran, Karjat, Khalapur in Raigad fall north; Khandala-Lonavala in Pune falls south). Must be settled before anyone sees scores. A Raigad district boundary file would be cleaner.

Run: `python -m models.landslide --report docs/landslide.md --card docs/model_cards/landslide.md`

Nothing committed. Files: models/landslide.py, tests/test_landslide.py, docs/model_cards/landslide.md, README.md.
