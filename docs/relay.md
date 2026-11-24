# Offline relay simulation (Stage 21)

Plan: "NetworkX or SimPy; vary adoption, spacing, range (10-50 m, 100 m best case) and hop limit;
attack test with fake, old and repeated packets." Done when: "Coverage graphs; zero fake packets
accepted."

**Status: met.**
- **Coverage graphs:** three, in `docs/relay/`, from 320 settings with 5 random layouts each.
- **Attack test:** with real Ed25519 signatures, no phone accepted any of 405 fake packets, nor
  any old or repeated message. The real update still reached every honest phone with up to
  half the phones dropping everything.

**This is a simulation, not a field test.** Radio range is a fixed circle here. Real Bluetooth
and Wi-Fi Direct ranges change with walls, bodies, rain and phone models, and apps on iPhone
and Android are limited in what they may do in the background.

## The scene

- **The patch:** a 500 m by 500 m patch of the city with the mobile network down. A tower, or a
  relief team, still reaches phones within 25 m of its western edge.
- **The people:** they stand on a grid with random jitter, `spacing` metres apart. 5 m is
  about 40,000 people per km², a dense settlement; 40 m is about 625.
- **The phones:** a share of the people have the app (`adoption`), and only they relay. Phones
  within `range` of each other can pass a packet:
  - 10 to 50 m is Bluetooth Low Energy in streets and buildings;
  - 100 m is Wi-Fi Direct in the open, the best case.
- **Hops:** a packet travels at most `hop_limit` hops. At about 5 s a hop (scan and advertise
  intervals), 20 hops is under two minutes.

`relay/coverage.py` counts hops with a breadth-first search (SciPy; a test checks it against
NetworkX). `relay/attack.py` plays the relay message by message on a NetworkX graph, with
1 to 5 s per hop.

## Coverage

Share of app users the alert reaches, with no hop limit, mean of 5 layouts. The hops that 90% of
them needed are in brackets.

| People apart | App users | 10 m | 25 m | 50 m | 100 m |
|---|---|---|---|---|---|
| 5 m | 5% (502) | 5% | 31% | 100% (11 hops) | 100% (5 hops) |
| 5 m | 10% (993) | 5% | 100% (24 hops) | 100% (10 hops) | 100% (5 hops) |
| 5 m | 20% (1996) | 8% | 100% (21 hops) | 100% (10 hops) | 100% (5 hops) |
| 5 m | 40% (4000) | 98% (70 hops) | 100% (19 hops) | 100% (9 hops) | 100% (5 hops) |
| 10 m | 5% (123) | 5% | 6% | 37% | 100% (6 hops) |
| 10 m | 10% (254) | 6% | 12% | 100% (13 hops) | 100% (5 hops) |
| 10 m | 20% (493) | 6% | 36% | 100% (11 hops) | 100% (5 hops) |
| 10 m | 40% (994) | 5% | 100% (24 hops) | 100% (10 hops) | 100% (5 hops) |
| 20 m | 5% (39) | 6% | 6% | 8% | 80% (8 hops) |
| 20 m | 10% (71) | 5% | 6% | 12% | 100% (6 hops) |
| 20 m | 20% (137) | 5% | 7% | 62% (17 hops) | 100% (6 hops) |
| 20 m | 40% (262) | 5% | 9% | 100% (12 hops) | 100% (5 hops) |
| 40 m | 5% (7) | 0% | 0% | 0% | 0% |
| 40 m | 10% (15) | 2% | 4% | 4% | 4% |
| 40 m | 20% (29) | 3% | 4% | 4% | 39% |
| 40 m | 40% (60) | 5% | 6% | 8% | 99% (6 hops) |

![Coverage by range](relay/coverage_by_range.png)
![Coverage by spacing](relay/coverage_by_spacing.png)
![Coverage by hop limit](relay/coverage_by_hop_limit.png)

**What it shows:**

- **All or nothing.** The relay either stays with the 5% of phones the tower reaches, or
  reaches almost everyone. The jump comes when each app phone has, on average, a few other app
  phones in range: roughly when (adoption ÷ spacing²) × π × range² passes about 4 to 5.
  - In between (for example 20% of people 10 m apart at 25 m), coverage swings widely from one
    layout to the next.
- **Range matters most.** In a dense area (5-10 m apart), 50 m of range reaches everyone with
  10% adoption. At 25 m it needs 10 to 40%; at 10 m it fails at any adoption we tried, except
  40% of people 5 m apart.
- **Sparse areas need the best case.** With people 20 m apart, only 100 m of range (Wi-Fi Direct
  in the open) works well.
- **The hop limit sets the reach in metres.** At 50 m range the alert needs about 10 to 17
  hops to cross 500 m, and a limit of 8 stops it at about 70%. A limit of 16 to 32 hops (one
  to three minutes) is enough here.

## Attack test

The rules on every phone (`relay/device.py`) apply the Stage 13 security design:
- **Accept** only a packet that parses as an alert message, is signed by a key the app ships
  with (the signature covers the whole message), has not expired, and is newer than the
  message held for that alert.
- **Relay** each message (alert and sequence) once, and at most 3 times per alert.
- **The hop count is not signed, so it is not trusted:** it only says when to stop. Resetting
  it cannot make any phone send again.

512 phones with the app (20% of people 10 m apart), 50 m range, hop limit 16, 27 reached by the
network. The real orange alert arrives at 0 s, its red update at 300 s. 5 attacker phones drop
everything genuine and send:

| Packet | What it is | Delivered to phones | Accepted | Why dropped |
|---|---|---|---|---|
| genuine | the real alert and update | 14,577 | 1,014 | repeat 13,563 |
| forged | a "cancel" with a made-up signature | 81 | 0 | bad signature |
| altered | the real update with its level changed to green | 81 | 0 | bad signature |
| own key | a well-formed cancel signed by the attacker's key | 81 | 0 | unknown key |
| expired | a real, signed alert whose time has passed | 81 | 0 | expired |
| malformed | not an alert at all | 81 | 0 | malformed |
| old | the first alert again, after the update | 81 | 0 | old |
| repeat | the update 20 times each, hop count reset to 0 | 1,620 | 0 | repeat |

**Passed:**
- 0 fake packets accepted; 0 old or repeated messages accepted.
- No phone transmitted more than twice (cap 3), 1,009 transmissions in all.
- The real update reached 100% of the honest phones.

With more attacker phones dropping everything (3 layouts each):

| Attacker phones | Honest phones reached by the update | Fake or stale accepted |
|---|---|---|
| 0% | 100% | 0 |
| 5% | 100% | 0 |
| 10% | 100% | 0 |
| 25% | 100% | 0 |
| 50% | 100% | 0 |

This setting is well above the tipping point: each phone has about 16 app phones in range, so
half of them can drop out. Near the tipping point (25 m range here), the same attackers would cut
coverage. What they can never do is make a phone accept a fake message.

## Run it

```bash
python -m relay.coverage --figures docs/relay --report data/relay/coverage.md    # about 15 s
python -m relay.attack --black-holes --report data/relay/attack.md              # about 75 s
python -m relay.coverage --quick && python -m relay.attack                      # the demo
```

## Limits

- **Simulated radio.** Range is a fixed circle, with no walls, interference, collisions or
  battery limits. Delays are 1 to 5 s a hop, drawn at random.
- **Static crowd.** People do not move. Moving people carry alerts further (store and forward),
  which this leaves out.
- **No app exists.** This simulates relay rules, not an app:
  - iOS and Android limit Bluetooth advertising in the background;
  - a real relay would use the platforms' nearby-connection services.
- **The key is shipped with the app.** A phone that never got the key cannot check messages.
  Rotating keys means shipping the new one before the old one is retired.
- **One message type.** Large alerts (CAP files, audio) would not fit a Bluetooth advertisement;
  the signed JSON (about 600 bytes) would need a connection or several packets.
