"""Neither end of a relayed session may learn the other's address."""

from datetime import datetime, timedelta, timezone

import pytest

from orchestrator import ice

HOST = "candidate:1 1 UDP 2015363327 192.168.1.20 50000 typ host"
PUBLIC = "candidate:2 1 UDP 1679819007 203.0.113.9 50000 typ srflx raddr 192.168.1.20 rport 50000"
RELAY = "candidate:3 1 UDP 503316991 198.51.100.7 60000 typ relay raddr 203.0.113.9 rport 50000 generation 0"


def test_relay_mode_drops_direct_candidates_and_blanks_the_related_address():
    assert ice.clean_candidate(HOST, "relay") is None
    assert ice.clean_candidate(PUBLIC, "relay") is None
    cleaned = ice.clean_candidate(RELAY, "relay")
    assert "203.0.113.9" not in cleaned and "198.51.100.7" in cleaned
    assert cleaned.endswith("generation 0")
    assert ice.clean_candidate(HOST, "all") == HOST


@pytest.mark.parametrize("bad", ["", "nonsense", HOST + "\r\na=injected", "candidate:1 1 UDP 1 1.2.3.4 5 typ relayed"])
def test_malformed_candidates_are_dropped_in_every_mode(bad):
    assert ice.clean_candidate(bad, "relay") is None
    assert ice.clean_candidate(bad, "all") is None


def test_relay_sdp_carries_no_real_address():
    sdp = "\r\n".join([
        "v=0", "o=- 42 2 IN IP4 203.0.113.9", "s=-", "t=0 0", "m=video 9 UDP/TLS/RTP/SAVPF 96",
        "c=IN IP4 203.0.113.9", "a=rtcp:50000 IN IP4 203.0.113.9", f"a={HOST}", f"a={PUBLIC}", f"a={RELAY}",
        "a=ice-ufrag:abcd", "",
    ])
    cleaned = ice.clean_sdp(sdp, "relay")
    assert "203.0.113.9" not in cleaned and "192.168.1.20" not in cleaned
    assert "a=ice-ufrag:abcd" in cleaned and "m=video 9" in cleaned and "typ relay" in cleaned


def test_relay_is_the_default_and_a_typo_does_not_open_direct_mode(monkeypatch):
    for value in ("", "relay", "al", "direct", "true"):
        monkeypatch.setenv("SESSION_ICE_POLICY", value)
        assert ice.policy() == "relay"
    monkeypatch.setenv("SESSION_ICE_POLICY", "all")
    assert ice.policy() == "all"


def test_relay_mode_without_a_relay_refuses_instead_of_going_direct(monkeypatch):
    monkeypatch.delenv("SESSION_ICE_POLICY", raising=False)
    monkeypatch.delenv("TURN_URLS", raising=False)
    now = datetime.now(timezone.utc)
    with pytest.raises(ice.RelayNotConfigured):
        ice.servers("ses_x", "client", now, timedelta(minutes=1))
    monkeypatch.setenv("TURN_URLS", "turn:relay.test:3478?transport=udp")
    monkeypatch.setenv("TURN_STATIC_SECRET", "shared")
    server = ice.servers("ses_x", "client", now, timedelta(minutes=1))[0]
    assert server["username"].startswith(str(int((now + timedelta(minutes=1)).timestamp())))
    assert "shared" not in str(server)
