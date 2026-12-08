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
ACTIONS = ("ring", "notify", "clear")


def action(body: dict) -> str:
    """ring, notify or clear, from the signed fields only."""
    if body.get("message_type") == "cancel":
        return "clear"
    return "ring" if body.get("severity") in RING_LEVELS else "notify"
