"""What a phone does with an alert message it has accepted (Stage 37).

Decided on 2026-12-08: only red rings the full-screen alarm (sound even on silent, where the
owner allowed it); orange and below are a high-priority notification; a cancel clears the
notification and stops the alarm. An update replaces the earlier message of the same alert, so
a red alert downgraded to orange stops ringing and becomes a notification.

This runs only after relay.device.Phone.check accepted the message (alert key, signature,
expiry, newer sequence). The phone app's core (android/core Alarm.kt) applies the same rule,
tested on the vectors from scripts/android_vectors.py. A TEST alert rings like a live one, but
every screen says TEST, and only phones that asked for TEST alerts receive them.
"""

RING_LEVELS = frozenset({"red"})
ACTIONS = ("ring", "notify", "clear", "elsewhere")


def action(body: dict, areas: set[str] | None = None, held: bool = False) -> str:
    """ring, notify, clear or elsewhere, from the signed fields only.

    Stage 38 (decided 2026-12-08): alerts reach every phone of a region (one Firebase topic per
    region, so neither HazardLens nor Firebase learns more than the region), and the phone
    filters. `areas` are the area ids (Mumbai wards) of the phone's own cell, looked up in the
    signed route pack from a cell the phone worked out itself; None means the phone does not
    know where it is, and then every alert of the region counts (warn rather than miss). A
    message for an alert the phone already holds always counts, so an update or cancel reaches
    a phone that has moved."""
    if areas is not None and not held and body.get("ward_id") not in areas:
        return "elsewhere"
    if body.get("message_type") == "cancel":
        return "clear"
    return "ring" if body.get("severity") in RING_LEVELS else "notify"
