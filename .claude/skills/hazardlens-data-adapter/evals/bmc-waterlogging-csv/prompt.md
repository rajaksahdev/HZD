---
tags: [skill-creator]
max_turns: 40
timeout_seconds: 1200
allowed_tools: [Read, Glob, Grep, Skill, Write, Edit, Bash]
---

BMC's disaster cell sent us their 2025 monsoon waterlogging hotspot list as a CSV (sample attached: bmc_hotspots_sample.csv in the repo root). They say they'll put an updated copy at https://portal.mcgm.gov.in/irj/go/km/docs/waterlogging_hotspots.csv every season. Add it to HazardLens as a proper data source so we can pull it each year and use the spots later for routes and report checks. No internet here, so work from the sample.

Input files: bmc_hotspots_sample.csv
