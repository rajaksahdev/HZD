# Final message (saved by the coordinator: the run could not write report files)

I haven't built anything for Stage 25. Following the stage process, I made a plan and stopped for your approval, and I changed no files in the repo.

# Stage 25 plan: real SMS through MSG91 for subscribers who opted in

## What I found
- Git: the working tree is clean. HEAD is cf97482 (the map redesign), the commit before it d5e602c (Stage 23). No commit is called Stage 24.
- Missing files: docs/ROADMAP.md, docs/stages/ and CLAUDE.md are not in this checkout. Started from the limits in docs/delivery.md for Stage 18: SMS is simulated; real sending needs a provider account, a sender ID and DLT-registered templates.
- How SMS works today: SimulatedSMS in delivery/channels.py writes to data/delivery/sms_outbox.jsonl; sms_text() builds free text of up to 3 segments; Service() uses the simulated gateway by default (CLI, console deliver_now, scripts/demo.py, scripts/e2e.py); SMS subscribers only via CLI.
- Baseline: tests/test_delivery.py 10 passed, 7 skipped (need the database) in 1.35 s.

## 1. Goal and done-when
Subscribers who explicitly opted in get real SMS through MSG91 from DLT-registered templates in en, hi, mr; everyone else stays simulated. Done when:
1. Switch: SMS_GATEWAY=msg91 turns real SMS on, default stays simulated; missing key or template ID -> refuses to start, no silent fallback.
2. Opt-in only: only subscribers with a recorded real-SMS opt-in (real_sms_at) reach MSG91; existing and demo subscribers are not opted in.
3. Signature check: Ed25519 signature checked against alert_keys before any real send; unsigned or changed messages are not sent, and the log says why.
4. TEST stays TEST: every TEST template's registered text says TEST; ALERTS_LIVE untouched.
5. Demo, e2e and tests never reach MSG91 (SimulatedSMS explicitly; a test checks this).
6. Each send logged with MSG91's request ID; no phone number in clear.
7. Full suite passes with Docker up; ruff clean.
8. Real phone (needs your account): one TEST alert reaches your phone in each language.

## 2. Files to touch
- delivery/channels.py: new Msg91SMS (Flow API via httpx with swappable transport; refusal -> failed; timeout -> unknown, not retried, so no double SMS; no auth key or number in reasons).
- delivery/sms_templates.toml (new): registered DLT texts by language, kind, action code.
- delivery/sms_dlt.py (new): alert -> template variables; <= 30 chars per variable; filled text must match the registered text.
- delivery/send.py: gateway per subscriber; signature check before real send; SMS_DAILY_CAP; unknown is final.
- delivery/subscribers.py: --real-sms --consent records real_sms_at; --no-real-sms withdraws; --list shows it; 90-day purge clears it.
- api/db.py: Subscriber.real_sms_at via ADD_REAL_SMS (ALTER TABLE ... ADD COLUMN IF NOT EXISTS). DB change only; api/schemas.py and SCHEMA_VERSION unchanged.
- console/app.py: shows gateway in use and real-SMS count; approval and 2FA unchanged.
- scripts/demo.py, scripts/e2e.py: pass SimulatedSMS explicitly.
- .env.example: SMS_GATEWAY=simulated, empty MSG91_AUTH_KEY, MSG91_SENDER_ID, MSG91_DLT_ENTITY_ID, SMS_DAILY_CAP, template IDs.
- Docs: docs/delivery.md, README section, docs/stages/stage-25.md, docs/ROADMAP.md.

## 3. Tests to add (tests/test_sms_msg91.py; offline, fake keys, MSG91 mocked)
test_msg91_request_shape; test_msg91_refusal_is_failed_and_reason_has_no_secret; test_msg91_timeout_is_unknown_and_not_retried; test_gateway_defaults_to_simulated; test_msg91_without_key_refuses_to_start; test_dlt_templates_fill_and_fit[en|hi|mr]; test_only_opted_in_subscribers_reach_msg91 (db); test_real_sms_needs_a_valid_signature (db); test_daily_cap_holds_real_sms_but_not_cancels (db); test_demo_and_e2e_never_use_the_real_gateway; test_purge_and_withdraw_clear_real_sms_opt_in (db). Possibly affected: test_delivery, test_console, test_demo, test_e2e (should pass unchanged). No test loosened or skipped.

## 4. What you need to supply
- MSG91 account: auth key (.env only), approved 6-character sender ID, credit (hi/mr up to 3 segments).
- DLT registration: Principal Entity ID, header, ~30 TEST templates approved and linked in MSG91 (days); I'll draft the texts.
- API shape not confirmed (no internet): planned against POST https://control.msg91.com/api/v5/flow with authkey header; confirm before first real send.
- No new packages (httpx installed).

## 5. Questions for you
1. What was Stage 24? Does the Stage 25 row in hzd.pdf match? Create docs/ROADMAP.md and docs/stages/stage-25.md?
2. Separate opt-in (--real-sms --consent) rather than all SMS subscribers; demo numbers +919000000201/202/301 may be real people. Confirm numbers with a one-time code first?
3. TRAI category: Service Explicit (consent on DLT) or government?
4. DLT fixed text, 30-char variables: sms_text() free text can't be sent; instruction becomes fixed text per action code; templates can include the emergency number (fixes the Stage 18 hi/mr limit).
5. Timeouts logged unknown, not retried: accept occasional missed SMS rather than duplicates?
6. SMS_DAILY_CAP value? Cancels exempt.
7. TEST templates only for now; live templates wait for go-live.
8. Out of scope: delivery-report webhooks, STOP replies, Telegram, subscription rate limit (listed as limits).

Once you approve, I'll build in this order: channel + template module with tests; opt-in column and routing; signature check and daily cap; demo/e2e/console; docs. Full suite with Docker up at the end.
