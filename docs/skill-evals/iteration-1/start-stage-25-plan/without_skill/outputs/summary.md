# Final message (saved by the coordinator from the run's report)

## Stage 25: MSG91 real SMS is built but not switched on

Built and tested against a fake MSG91; cannot send a real SMS yet (TRAI: commercial SMS must match a DLT-registered template; none registered; no MSG91 account or key). Nothing committed.

What it does now:
- Real SMS only for subscribers added with a new, separate `--real-sms` opt-in, and only with SMS_PROVIDER=msg91 in .env (default simulated). Stage 18 consent not reused (given while SMS was simulated; demo numbers +919000000xxx may be real). Opt-in stored in new subscribers.real_sms_at (added by init_db); re-subscribing without --real-sms withdraws; unsubscribe or 90-day purge clears.
- DLT check: delivery/msg91.py matches each text to registered templates per language; on a match sends template id + variables so MSG91 rebuilds the simulated text; no match -> not sent, logged.
- Safety: MSG91 address fixed in code; number and key never logged; errors/timeouts count as failures, retried under the 3-attempt rule; demo and scripts.e2e force SMS_PROVIDER=simulated.
- Helpers: `python -m delivery.msg91 --drafts` prints templates to register (ward name, area, expiry as variables, each <= 30 chars); `--check` shows coverage of the 24 wards.

--drafts: 24 kinds of message (TEST and live; alert/update/cancel; 3 languages) need 28 templates; hi/mr sometimes need two (long ward names push out the emergency number within 3 segments).

Tests: 14 new in tests/test_msg91.py pass with 128 other non-database tests; ruff clean; one new database test test_real_sms_only_for_those_who_opted_in in tests/test_delivery.py not run (no database).

Before the first real SMS:
1. DLT registration needs an organisation and sender ID: main blocker.
2. Template wording: register as is (28), or shorten (changes hi/mr wording, needs review again).
3. MSG91 account, MSG91_AUTH_KEY in .env, templates registered on DLT and MSG91 with ##var1##..., listed in delivery/msg91_templates.toml until --check passes.
4. One trial TEST message to your own phone (request format POST https://control.msg91.com/api/v5/flow written from memory).

Not built: delivery reports ("sent" = accepted); timeout after acceptance can duplicate on retry; hi/mr billed as 3 SMS.

Files: new delivery/msg91.py, delivery/msg91_templates.toml, tests/test_msg91.py; changed delivery/send.py, delivery/subscribers.py, api/db.py, scripts/demo.py, scripts/e2e.py, tests/test_delivery.py, .env.example, README.md, docs/delivery.md.
