"""What a phone does with an alert packet passed to it phone to phone (Stage 21).

A packet is the signed alert message exactly as the alert engine issued it (Stage 13), plus a
hop count that every relaying phone sets. The hop count is not signed, so it is never trusted:
it is only a hint for when to stop passing a packet on.

A phone accepts a packet only if:
- it parses as an alert message (schema 1.3);
- it is signed by a key the app ships with (key_id), and the signature covers the whole body;
- it has not expired;
- its sequence is newer than the one the phone holds for that alert. Equal is a repeat, lower
  is an old message, and both are dropped. A cancel ends an alert for good.

It passes a packet on only once per alert message (alert_id and sequence), and at most
RELAY_CAP times per alert across all its messages. So a replayed packet, even with its hop
count reset to 0, makes no phone transmit again, and no one can turn the relay into a flood.
"""

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime

from pydantic import ValidationError

from alerts import keys
from api.schemas import Alert, MessageType

RELAY_CAP = 3  # transmissions per alert_id per phone, over all its sequence numbers


@dataclass(frozen=True)
class Packet:
    body: dict  # the signed alert message
    hops: int  # set by the sender; never trusted
    kind: str = "genuine"  # for the simulation's bookkeeping only: phones never read it

    def again(self, hops: int) -> "Packet":
        return Packet(self.body, hops, self.kind)


@dataclass
class Phone:
    id: int
    held: dict[str, int] = field(default_factory=dict)  # alert_id -> newest sequence accepted
    ended: set[str] = field(default_factory=set)  # alerts cancelled
    sent: Counter = field(default_factory=Counter)  # alert_id -> transmissions
    relayed: set[tuple[str, int]] = field(default_factory=set)  # (alert_id, sequence) passed on

    def check(self, packet: Packet, trusted: dict[str, str], now: datetime) -> tuple[bool, str]:
        """Accept or drop, with the reason."""
        try:
            alert = Alert(**packet.body)
        except (ValidationError, TypeError):
            return False, "malformed"
        if alert.key_id not in trusted:
            return False, "unknown key"
        if not keys.verify(trusted[alert.key_id], packet.body):
            return False, "bad signature"
        if alert.expires_at <= now:
            return False, "expired"
        newest = self.held.get(alert.alert_id, 0)
        if alert.sequence == newest:
            return False, "repeat"
        if alert.sequence < newest or alert.alert_id in self.ended:
            return False, "old"
        self.held[alert.alert_id] = alert.sequence
        if alert.message_type == MessageType.CANCEL:
            self.ended.add(alert.alert_id)
        return True, "accepted"

    def will_relay(self, packet: Packet, hop_limit: int) -> bool:
        """After accepting: pass it on? Once per message, RELAY_CAP per alert, hop hint."""
        alert_id, sequence = packet.body["alert_id"], packet.body["sequence"]
        if (alert_id, sequence) in self.relayed or self.sent[alert_id] >= RELAY_CAP:
            return False
        if packet.hops + 1 > hop_limit:
            return False
        self.relayed.add((alert_id, sequence))
        self.sent[alert_id] += 1
        return True
