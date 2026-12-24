"""A customer, a provider machine and a clock the test controls."""

from __future__ import annotations

from datetime import timedelta

from orchestrator import auth, db, deps

NODE_ID = "session-node-0001"
# Real clients send these with every check-in, so the tests do too.
STATS = {"fps": 59.9, "bitrate_kbps": 6000, "packet_loss_pct": 0.1, "path": "relay"}


class Clock:
    def __init__(self, monkeypatch):
        self.offset = timedelta()
        real = deps.utcnow
        monkeypatch.setattr(deps, "utcnow", lambda: real() + self.offset)

    def forward(self, seconds: float) -> None:
        self.offset += timedelta(seconds=seconds)


class Kit:
    def __init__(self, client, monkeypatch):
        monkeypatch.setenv("SESSION_ICE_POLICY", "all")
        self.client, self.clock = client, Clock(monkeypatch)
        self.user = self.customer("player@example.test")
        self.token = self.machine(NODE_ID, "prv_one")

    def customer(self, email: str, *, operator: bool = False, enabled: bool = True) -> dict:
        token, digest = auth.issue_session_token()
        user_id = f"usr_{email.split('@')[0]}"
        with db.connect() as conn:
            conn.execute(
                "INSERT INTO users (user_id, email, password_hash, is_operator, sessions_enabled) VALUES (%s,%s,'x',%s,%s)",
                (user_id, email, operator, enabled),
            )
            conn.execute(
                "INSERT INTO user_sessions (session_id, user_id, token_hash, expires_at) VALUES (%s,%s,%s, now() + interval '7 days')",
                (f"login_{user_id}", user_id, digest),
            )
        return {"Authorization": f"Bearer {token}"}

    def machine(self, node_id: str, account: str) -> dict:
        token, digest = auth.issue_node_token()
        with db.connect() as conn:
            conn.execute(
                "INSERT INTO provider_accounts (provider_account_id, email, password_hash) VALUES (%s,%s,'x') ON CONFLICT DO NOTHING",
                (account, f"{account}@example.test"),
            )
            conn.execute(
                "INSERT INTO provider_node_credentials (node_id, provider_account_id, token_hash, issued_at) VALUES (%s,%s,%s, now() - interval '1 hour')",
                (node_id, account, digest),
            )
            conn.execute(
                """INSERT INTO provider_nodes (node_id, hostname, vram_total_mb, accepts_work, session_eligible,
                   session_profiles, last_heartbeat_at) VALUES (%s,'PC',12000,TRUE,TRUE,'{stream-test}', now())""",
                (node_id,),
            )
        return {"Authorization": f"Bearer {token}"}

    def sql(self, query: str, *args):
        with db.connect() as conn:
            cur = conn.execute(query, args)
            return cur.fetchall() if cur.description else None

    # customer side
    def create(self, user=None, **body):
        return self.client.post("/v1/sessions", json={"title_id": "stream-test", **body}, headers=user or self.user)

    def view(self, sid):
        return self.client.get(f"/v1/sessions/{sid}", headers=self.user).json()

    def ping(self, sid, connected=True):
        return self.client.post(f"/v1/sessions/{sid}/ping", json={"connected": connected, "stats": STATS}, headers=self.user).json()

    # provider side
    def claim(self, node_id=NODE_ID, token=None):
        self.sql("UPDATE provider_nodes SET last_heartbeat_at = %s", deps.utcnow())
        reply = self.client.post("/providers/sessions/claim", params={"node_id": node_id}, headers=token or self.token)
        assert reply.status_code == 200, reply.text
        return reply.json()

    def renew(self, sid, connected=True, node_id=NODE_ID, token=None):
        return self.client.post(
            f"/providers/leases/session/{sid}/renew", params={"node_id": node_id},
            json={"connected": connected, "stats": STATS}, headers=token or self.token,
        )

    def ended(self, sid, cleaned=True, reason="host_stopped"):
        return self.client.post(
            f"/providers/sessions/{sid}/ended", params={"node_id": NODE_ID},
            json={"reason": reason, "cleaned": cleaned}, headers=self.token,
        )

    def live(self, **body) -> str:
        """A session with both ends connected."""
        sid = self.create(**body).json()["session_id"]
        assert self.claim()["session"]["session_id"] == sid
        assert self.renew(sid).status_code == 200
        assert self.ping(sid)["state"] == "live"
        return sid

    def play(self, sid, seconds: int, step: int = 5) -> None:
        for _ in range(0, seconds, step):
            self.clock.forward(step)
            assert self.renew(sid).status_code == 200
            self.ping(sid)

    def charges(self, sid) -> dict:
        rows = self.sql("SELECT entry_type, SUM(amount_micros)::bigint AS n FROM ledger_entries WHERE work_id = %s GROUP BY 1", sid)
        return {r["entry_type"]: r["n"] for r in rows}
