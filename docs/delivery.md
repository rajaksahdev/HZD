# Delivery (Stage 18)

Plan: "Telegram bot, web push, CAP file, simulated SMS gateway; delivery log by channel."
Done when: "One alert reaches three channels and is logged."

**Status: met without Telegram.** The demo's 23 October 2025 heat alert for F/North reaches the
CAP feed, two simulated SMS subscribers and a web push subscriber, and every delivery is in the
log. Web push was also checked in a real Chrome: subscribed through the map, sent through
Google's push service (fcm.googleapis.com), and shown by the service worker in Marathi.
Telegram is left for when a bot token is in `.env`.

## Channels

| Channel | What it does | State |
|---|---|---|
| CAP feed | Writes each signed message as a CAP 1.2 file (en, hi, mr `<info>` blocks, Stage 16) and lists it in an Atom feed at `/v1/feed/cap.atom`, the way SACHET publishes its own. Other alerting systems can poll it. | Working |
| Web push | Browser notifications through the browser's own push service (RFC 8030), payload encrypted for that browser (RFC 8291), signed with our VAPID key (RFC 8292). `web/public/sw.js` shows them; an update or cancel replaces the earlier notification for the same alert, and an older message is dropped. | Working, checked in Chrome |
| App (Stage 37) | Firebase data messages to the HazardLens Android app (`fcm`): the signed alert as issued plus the wording; the app checks it and rings for red (`docs/alarm.md`). | Built, tested on a fake Firebase; BLOCKED on a Firebase project |
| SMS | A simulated gateway: what would be handed to a provider goes to `data/delivery/sms_outbox.jsonl`, number masked. The text is built to fit 3 SMS segments: the headline always, then validity, instruction (or its first sentence) and the emergency number while they fit. English stays in GSM-7 (160 characters a segment); Hindi and Marathi need UCS-2 (70). | Simulated |
| Telegram | | Waits for a bot token |

## Rules (delivery/send.py)

- **Once each:** each message goes once per subscriber and channel, enforced by a unique index
  on the delivery log.
- **Order:** messages go in sequence order, so an update never arrives before its alert.
- **Retries:** a failed delivery is retried on the next run, at most 3 attempts in all.
- **Not sent:** expired messages; TEST messages to subscribers who take live alerts only.
- **Rate limit:** at most 10 messages an hour per subscriber, counted per subscriber, not per
  IP address. Cancels are never held back.
- **Language:** each subscriber gets the text in their own language (Stage 16). A live message
  in a language no native speaker has signed off goes out in English, and the log says so.
- **Dead subscriptions:** a push subscription the browser has dropped (404 or 410) is ended.

## Privacy and security

- **Sealed contacts:** phone numbers and push subscriptions are sealed with the contact public
  key (X25519, HKDF, AES-256-GCM; `delivery/seal.py`) before they are stored:
  - the API, which takes subscriptions, can lock a contact but cannot open it;
  - only the delivery service, which reads `secrets/contact_key.pem`, can;
  - subscribers are found again by a keyed hash (`CONTACT_PEPPER` in `.env`), so the database
    holds no contact in clear: lists and logs show `+91 •••••• 0201`.
- **Consent:** consent is required and recorded. After 90 days a subscription lapses and its
  contact is wiped (`python -m delivery.subscribers --purge`, to run daily).
- **No arbitrary addresses:** the delivery service POSTs only to known browser push services
  (Google, Mozilla, Microsoft, Apple), so a crafted subscription cannot make it call other
  addresses (server-side request forgery). The local stand-in is allowed only when
  `DELIVERY_ALLOW_LOCAL_PUSH=1`, for the demo and tests.
- **Private keys:** the VAPID and contact private keys are in `secrets/` (not in git), like the
  alert signing key (Stage 13). The API reads only their public halves from the database.
- **TEST marking:** every demo alert is marked TEST in the SMS text, the push title and the CAP
  status.

## Commands

```bash
python -m delivery.keys --new                       # VAPID and contact keys, CONTACT_PEPPER
python -m delivery.subscribers --add-sms +919876543210 --wards K-W,L --lang mr --consent
python -m delivery.subscribers --list               # contacts masked
python -m delivery.send                             # deliver every message in force
python -m delivery.send --alert ID --at 2025-10-22T19:00+05:30   # a hindcast
python -m delivery.send --report                    # deliveries by channel and status
python -m delivery.subscribers --purge              # end subscriptions past 90 days
```

On the map, "Alerts in this browser" subscribes the browser for a ward, after consent, in the
page's language. API: `GET /v1/push/key`, `POST /v1/push/subscribe`, `POST /v1/push/unsubscribe`,
`GET /v1/feed/cap.atom`, `GET /v1/deliveries?alert_id=` (no contact details).

`delivery.send` should run right after the alert engine, for example every 5 minutes from cron
or Task Scheduler.

## Checked

- **17 tests** (`tests/test_delivery.py`):
  - sealing, including a wrong key and a changed byte;
  - SMS encodings and segments for every kind of message in three languages;
  - phone validation; the push-service allowlist;
  - web push to the local stand-in, decrypted again;
  - one alert to three channels;
  - no double sends, retries, expiry, TEST-only subscribers, the rate limit sparing cancels;
  - consent, the 90-day purge;
  - the subscribe, feed and log endpoints.
- **Demo step `delivery`:** the heat alert to CAP, 2 SMS and web push; the check needs three
  channels with a delivery in the log.
- **Real Chrome:** subscribe through the map's control, delivery through fcm.googleapis.com, and
  the notification shown with the Marathi title "TEST · ऑरेंज अलर्ट · एफ/उत्तर विभाग (माटुंगा)".

## Limits

- **SMS is simulated.** Real sending needs a provider account (with a sender ID). In India,
  every commercial SMS template must be registered on a DLT platform under TRAI rules before it
  can be sent, so the three-language templates would need registering.
- **SMS drops the emergency number in Hindi and Marathi.** Three UCS-2 segments hold about 200
  characters: the headline, validity and first instruction fit, the emergency number does not.
  Four segments, or a shorter TEST note, would make room.
- **Web push needs the browser to be running.**
  - Push services hold messages for the time to live (until the alert expires) and drop them
    after it.
  - iPhones get web push only from a site added to the home screen (iOS 16.4 and later).
- **No subscription rate limit yet.** The subscribe endpoint has no limit on how often one
  device can call it; the delivery limit is per subscriber.
- **Telegram is not built.** It needs `TELEGRAM_BOT_TOKEN`.
