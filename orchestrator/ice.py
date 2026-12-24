"""Connection privacy for live sessions: TURN credentials and address removal.

In relay mode the player and the provider must never learn each other's IP
address. Asking both browsers and agents to behave is not enough, because either
end can be modified. Every signaling message passes through the orchestrator, so
this is where the rule is enforced: a candidate that is not a relay candidate is
dropped, and the real address that a relay candidate carries in `raddr` is
blanked before the other side sees it.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
from datetime import datetime, timedelta

_CANDIDATE = re.compile(
    r"^(?:a=)?candidate:\S{1,32} \d{1,5} \S{1,8} \d{1,10} \S{1,255} \d{1,5} typ (host|srflx|prflx|relay)\b"
)
_RELATED = re.compile(r" raddr \S+ rport \d+")
_ADDRESS_LINE = re.compile(r"^(c=IN IP[46]) \S+$|^(o=\S+ \S+ \S+ IN IP[46]) \S+$")


class RelayNotConfigured(RuntimeError):
    """Relay mode is required and no TURN server is set."""


def policy() -> str:
    """'relay' unless a deployment explicitly chose 'all'.

    'all' lets the two ends connect directly and see each other's address. It
    exists for one developer testing on their own machines. Any other value,
    including a typo, means relay.
    """
    return "all" if os.getenv("SESSION_ICE_POLICY", "").strip().lower() == "all" else "relay"


def servers(session_id: str, role: str, now: datetime, lifetime: timedelta) -> list[dict]:
    """ICE servers for one end of one session, with credentials that expire.

    This is coturn's shared-secret scheme: the username carries the expiry and
    the password is an HMAC of it, so the TURN server checks both without a
    database and the shared secret never leaves this process.
    """
    urls = [u.strip() for u in os.getenv("TURN_URLS", "").split(",") if u.strip()]
    secret = os.getenv("TURN_STATIC_SECRET", "")
    if not urls or not secret:
        if policy() == "relay":
            raise RelayNotConfigured("set TURN_URLS and TURN_STATIC_SECRET")
        return []
    username = f"{int((now + lifetime).timestamp())}:{session_id}-{role}"
    digest = hmac.new(secret.encode(), username.encode(), hashlib.sha1).digest()
    return [{"urls": urls, "username": username, "credential": base64.b64encode(digest).decode()}]


def clean_candidate(candidate: str, ice_policy: str) -> str | None:
    """The candidate as the other end may see it, or None to drop it."""
    if "\n" in candidate or "\r" in candidate:
        return None
    match = _CANDIDATE.match(candidate)
    if not match:
        return None
    if ice_policy != "relay":
        return candidate
    if match.group(1) != "relay":
        return None
    return _RELATED.sub(" raddr 0.0.0.0 rport 0", candidate)


def clean_sdp(sdp: str, ice_policy: str) -> str:
    """The description with disallowed candidates and addresses removed."""
    if ice_policy != "relay":
        return sdp
    kept = []
    for line in sdp.splitlines():
        if line.startswith("a=candidate:"):
            cleaned = clean_candidate(line, ice_policy)
            if cleaned:
                kept.append(cleaned)
            continue
        if line.startswith("a=rtcp:"):
            line = line.split(" ", 1)[0]
        kept.append(_ADDRESS_LINE.sub(lambda m: f"{m.group(1) or m.group(2)} 0.0.0.0", line))
    return "\r\n".join(kept) + "\r\n"
