# ADR 0007: Live sessions, video conversion, embeddings and test credits

| Field | Value |
|---|---|
| **Status** | Proposed. Built and tested on Linux. Not yet run on Windows |
| **Date** | 2026-12-23 |
| **Owner** | [@RUSHAB3979](https://github.com/RUSHAB3979) (R1 Architect) |
| **Relates to** | [ADR 0002](0002-generated-vs-handbuilt.md): the owner overrode its hand-built boundary for this work on 2026-12-23. [ADR 0003](0003-inference-beachhead.md): inference stays the first product |

## Decision

1. **Live sessions** (cloud gaming and workstations) stream one program from a provider's PC to a browser. GStreamer's `webrtcbin` does the media work, in its own process, so a crash in it cannot take the agent down. The picture is H.264 only.
2. **Connection setup goes over HTTP** through a mailbox in the database, not a WebSocket. The agent already polls, and a mailbox survives an orchestrator restart.
3. **All media goes through our TURN relay by default** (`SESSION_ICE_POLICY=relay`), so players and providers never learn each other's IP address. Relay passwords expire.
4. **A title starts only if** its rights approval is on record, the provider listed it in a file on their own PC, and an operator approved that machine. The server sends a title id, never a path or a command.
5. **Video conversion** is a render job with engine `ffmpeg`. It shares upload, lease, retry, billing and download with Blender work.
6. **Money is a list of entries that cannot be edited**, in millionths of a dollar. Credits are test credits. No payment provider is connected.
7. **State is worked out from timestamps when it is read.** Nothing depends on a clean-up job having run.

## Where it can go wrong quietly

These are the parts to review by hand. Each row names the test that fails if the rule is removed.

| Part | Quiet failure | What prevents it | Test |
|---|---|---|---|
| Credential store, `agent/core/creds.py` | The token is readable by other users and everything still works | Windows DPAPI encryption. No plaintext fallback: other platforms refuse | `test_core.py` |
| Leases, `agent/core/lease.py` | Two machines do the same work, or an idle GPU looks busy | Renewed three times per lease. The agent's own clock ends it when the server is silent. A 409 stops the work | `test_core.py`, `test_billing.py` |
| Token counts, `_settle_inference` | A provider invents usage | Counts are capped by the bytes really sent and returned | `test_a_provider_cannot_bill_for_tokens_it_did_not_deliver` |
| Session time, `sessions.py` | The player pays for time with no picture | A stretch counts only when both ends reported a connection at both of its edges | `test_live_sessions.py` |
| Keys and mouse, `controls.py` | Input reaches the owner's desktop | Sent only while the game window is in front. Combinations that leave it are refused. Everything held is released at the end | `test_live_sessions.py` (agent) |
| Clean-up, `launcher.py`, `host.py` | A game keeps running after the player left | Success means the whole process tree is gone. If it is not, the machine takes no more sessions | `test_a_process_that_will_not_die_is_reported_and_blocks_recovery` |
| Video files, `runtime/media.py` | A playlist posing as a video reads the owner's files | Allow-list of formats with no playlist types, local files only | `test_the_format_allow_list_is_what_stops_a_playlist` |
| Video length | FFmpeg gives up halfway and reports success | The result must play as long as the original | `test_half_a_video_is_a_failure_not_a_shorter_video` |
| Embeddings | Vectors are paired with the wrong texts | One vector per input, equal lengths, finite numbers, and no silent cutting of long text | `test_vectors_that_do_not_match_the_input_fail_and_are_not_billed` |
| Broken machine | It fails every job instantly and drains the queue | Ten minutes without work after three failures in a row | `test_a_machine_rests_after_three_failures_in_a_row` |

## What this does not do

- **It is not a sandbox.** A Windows Job Object stops leftovers, not attacks. [The accepted design](../security/render-sandbox-design.md) needs a full virtual machine with its own GPU, on certified hardware. Until then the per-account and per-machine approval gates stay.
- **It does not prove which model ran**, or that a render came from the customer's file.
- **No game is approved.** The only title is our own stream test. Games need written permission first.
- Game controllers are not supported. A launcher that hands over to a program already running, such as Steam, looks like the game closed.
- Sound from one program only needs Windows build 20348 or newer. There is no fallback.
- The packaged `.exe` does not include GStreamer, so it offers no live sessions yet. Run the agent from source for the pilot.
- Not built: customer-requested model deployments, projects, price quotes, joining frames into a video, AI upscaling, real payments and payouts.

## Turning it on

Deploy the orchestrator **before** any new agent, because older servers refuse the new heartbeat fields.

1. Run a [coturn](https://github.com/coturn/coturn) relay with `use-auth-secret`. Set `TURN_URLS` and `TURN_STATIC_SECRET` on the orchestrator. Without them, sessions are refused with an explanation.
2. On the provider's PC, install `agent/requirements.txt` and `agent/requirements-sessions.txt`. Install FFmpeg if it should convert videos.
3. Approve the machine and the customer with the `/v1/operator/...` endpoints. Your own account needs `is_operator` set in the database.
4. Start the stream test from **Cloud gaming** and use **Measure delay**.

Set `BILLING_ENFORCED=true` only after giving pilot accounts credit. From then on a customer with no credit gets HTTP 402.

## Before calling it ready

- [ ] The Windows CI job is green (credential store, Job Object).
- [ ] The stream test runs on a Windows PC with an NVIDIA card.
- [ ] Killing the agent there mid-session leaves no program running.
- [ ] Delay and picture are measured over a real connection, not one laptop.
