# ADR 0007: Live sessions, video conversion, embeddings and test credits

| Field | Value |
|---|---|
| **Status** | Proposed. Streamed end to end on Linux only. On Windows, CI runs the agent's tests, but no real game or NVIDIA card has been tried |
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
| Keys and mouse, `controls.py` | Input reaches the owner's desktop | Sent only while the game window is in front. Combinations that leave it are refused. Everything held is released at the end | `test_live_sessions.py` (agent), `test_input_reaches_the_game_and_nothing_else` |
| Mouse position, `controls.py` | On a screen set to 150%, clicks land beside their target | The process works in real pixels | None: CI screens are set to 100%. Check it by hand |
| Picture, `stream.py` | The player sees the owner's desktop, or a chat window covering the game | One window is captured by its handle, never the screen | `test_the_picture_is_the_game_and_not_what_covers_it`, skipped where Windows cannot capture |
| Feeding the encoder, `stream.py` | It crashes on a frame and the stream stays up with no picture | The crash is reported and ends the stream | `test_a_stream_that_loses_its_picture_says_so_and_ends` |
| Clean-up, `launcher.py`, `host.py` | A game keeps running after the player left | Success means the whole process tree is gone. If it is not, the machine takes no more sessions | `test_a_process_that_will_not_die_is_reported_and_blocks_recovery` |
| Video files, `runtime/media.py` | A playlist posing as a video reads the owner's files | Allow-list of formats with no playlist types, local files only | `test_the_format_allow_list_is_what_stops_a_playlist` |
| Video length | FFmpeg gives up halfway and reports success | The result must play as long as the original | `test_half_a_video_is_a_failure_not_a_shorter_video` |
| Embeddings | Vectors are paired with the wrong texts | One vector per input, equal lengths, finite numbers, and no silent cutting of long text | `test_vectors_that_do_not_match_the_input_fail_and_are_not_billed` |
| Broken machine | It fails every job instantly and drains the queue | Ten minutes without work after three failures in a row | `test_a_machine_rests_after_three_failures_in_a_row` |

## Price quotes and videos from frames

A **quote** (`orchestrator/quotes.py`) is an estimate, a hard maximum and a locked price for one render, valid for a day. The time per frame comes from the customer or from a finished job of theirs. The server never invents one. The maximum is 150% of the estimate, and the job stops there.

A **video from frames** (`POST /v1/render/jobs/{id}/video`) is a second, separately charged job that joins a finished PNG render into one MP4.

| How it could go wrong quietly | What prevents it | Test |
|---|---|---|
| The price changes after the quote | The job is charged at the price stored in the quote | `test_a_price_change_does_not_reach_a_quoted_job` |
| One quote pays for two jobs | A unique index in the database | `test_a_quote_works_once_even_for_two_requests_together` |
| A job that ran out of money looks cheap and sets a low estimate | It is refused as a sample | `test_a_job_cut_short_or_unfinished_is_not_a_measurement` |
| Two clicks make, and charge for, two videos | The second request returns the first video | `test_asking_twice_makes_one_video_and_a_failed_one_can_be_retried` |
| FFmpeg drops a damaged frame and still reports success | The agent counts the pictures in the result | `test_a_damaged_frame_fails_the_video_instead_of_vanishing` |
| Players guess the colours wrong | The file states how its colours are stored | `test_the_colours_survive` |

## GPU matching for renders

A render asks for a minimum amount of graphics memory (`min_vram_mb`, 0 for any machine). `orchestrator/matching.py` decides which machines are big enough.

| How it could go wrong quietly | What prevents it | Test |
|---|---|---|
| Blender uses the processor although the PC has a GPU, and reports success | The agent asks Blender which devices it can use and names one on every Cycles render. If it is missing, Blender stops with an error | `test_real_blender_fails_loudly_without_the_promised_gpu` |
| A big card with a broken driver gets big jobs | Size counts only when Blender lists the card | `test_the_offer_and_the_count_agree` |
| A "24 GB" card is left out because it reports 24564 MB | Sizes are in thousands, not 1024s | the same test |
| A job no machine can take looks like a slow one | The job page says that no machine fits | `test_only_machines_that_could_really_take_it_are_counted` |

Limits: memory size is known only for NVIDIA cards, so other cards get only "any machine" jobs. A machine reports its own size, and nothing proves it. A frame that runs out of memory fails and is not moved to a bigger machine.

## Projects

A project keeps a customer's files, the jobs made from them and their cost together. A file is uploaded once and can be rendered many times. The files, limits and deletion are in `orchestrator/projects.py`; jobs start in `_job_from_file` in `orchestrator/main.py`.

| How it could go wrong quietly | What prevents it | Test |
|---|---|---|
| Deletion fails halfway and looks finished | `deleted_at` is written only after storage confirms every object. Until then the page says so and offers to finish | `test_a_deletion_that_storage_refused_is_not_called_done` |
| A file disappears while a machine still needs it | Deletion is refused while any job could use it, and for ten minutes after a lost machine's lease | `test_nothing_is_deleted_under_a_machine_that_is_working` |
| A frame that was refused stays in storage | The place of every frame is deleted, not only of finished ones | `test_deleting_a_project_removes_every_object_but_not_the_bill` |
| A deleted file's upload link is used as free storage | Its space stays taken until the link has ended and the object was deleted a second time | `test_an_old_upload_link_is_not_free_storage` |
| Two uploads at once pass the quota together | Both take the same lock on the customer | `test_the_quota_holds_when_two_uploads_ask_together` |
| A lost reply starts, and charges for, a second job | The browser sends its own `request_id`, and a repeat returns the first job | `test_a_repeated_request_is_one_job_and_one_bill` |
| Half an animation shows a newer scene | A finished upload never gets a new link. A new version is a new file | `test_a_finished_file_can_never_be_uploaded_over` |
| Deleting deadlocks with a machine that is reporting a frame | Deletion never waits for a locked frame. It answers "still in use" | `test_deleting_never_waits_for_a_machine_that_is_taking_a_frame` |

Limits:
- Until the first upload link ends (one hour), its owner can still replace their own finished file with another of the same size.
- A file's size is checked, but its content is not hashed.
- The quota counts uploaded files, not rendered frames.
- Nothing expires on its own, and jobs outside a project cannot be deleted by the customer. How long to keep files is still open (Y13).
- Deleting a project keeps its charges and job records, without the project and file names.

## A customer's own model

A customer rents one machine that runs one model for them alone, and pays for the minutes it is ready instead of by the token. The code is in `orchestrator/deployments.py` and `agent/runtime/hosted_model.py`.

A model is offered only after an operator reviewed it and recorded its licence, evidence and exact digest. A machine takes part only if its owner set `MODEL_SPACE_GB`. If the machine is lost, another one takes over within the same time limit.

| How it could go wrong quietly | What prevents it | Test |
|---|---|---|
| The publisher put other weights behind the same name | The digest is compared after the download and before anything is loaded. A difference ends the deployment | `test_weights_that_were_not_reviewed_are_never_loaded` |
| The model does not fit, so Ollama runs part of it on the processor: right answers, many times slower | The agent asks Ollama how much is on the card and refuses if it is not all of it | `test_a_model_that_is_partly_on_the_processor_is_refused` |
| A download breaks off inside a reply that says HTTP 200 | The reply is read to its end and must say "success" | `test_a_bad_download_is_noticed_although_the_reply_says_200` |
| The customer pays after the machine vanished | Billing stops at its last report, not at the end of its lease | `test_a_silent_machine_is_paid_to_its_last_word_and_replaced` |
| While it starts, requests go to a shared machine and are charged by the token | They are refused with the reason | `test_a_request_never_goes_to_a_machine_that_was_not_rented_for_it` |
| A rented machine answers someone else, or renders | Every kind of claim checks for it | `test_a_rented_machine_answers_only_its_customer` |
| The owner's own model is replaced or deleted | Only models this agent downloaded are deleted. Another version of the same name means the machine declines | `test_the_owners_other_version_is_not_replaced` |
| Customers' models fill the owner's disk | They are written down before the download and deleted afterwards, also after a crash or a broken download. 10 GB always stays free | `test_what_a_crash_left_behind_is_deleted_at_the_next_start`, `test_an_interrupted_download_leaves_no_partial_files` |

"Ready" is the machine's own word. A customer whose requests fail has to stop the deployment.

## AI upscaling

The preset `upscale-2x` doubles a video of up to 1080p with [ArtCNN](https://github.com/Artoriuz/ArtCNN) C4F16, a small neural network (MIT), through FFmpeg's `libplacebo` filter. It is made for drawn and rendered pictures. On a Blender render it came 5 dB closer to the original than Lanczos resizing. On a fractal it was no better.

| How it could go wrong quietly | What prevents it | Test |
|---|---|---|
| The network does not run, and FFmpeg still delivers a plainly stretched video and reports success | A machine is offered only if the picture differs with and without the network. A job fails if the filter logs any problem | `test_a_machine_is_not_offered_for_upscaling_when_the_network_changes_nothing`, `test_a_network_that_does_not_run_fails_the_job` |
| A video stored as RGB skips the network | It is converted first | `test_a_picture_stored_as_rgb_still_goes_through_the_network` |
| A PC without a usable graphics card works on it for days | Software Vulkan drivers do not count | `test_a_software_graphics_driver_does_not_count` |
| An older agent is given a job it cannot do | The agent has to ask for upscaling work | `test_upscaling_waits_for_a_machine_that_proved_it_can` |

## Game controllers

The browser sends a controller's whole state, and the agent passes it to a virtual Xbox 360 controller. That needs the [ViGEmBus](https://github.com/nefarius/ViGEmBus) driver, which the owner installs or does not. The agent never installs it. **Its author retired it in 2023**, so problems found in it will not be fixed. Without it, the page tells the player that this host has no controller support.

| How it could go wrong quietly | What prevents it | Test |
|---|---|---|
| A stick stays pushed after the browser froze or the connection dropped | The browser repeats a state that is not at rest. After a second without news the agent lets go | `test_a_controller_is_let_go_when_the_player_goes_silent` |
| The driver refuses the one message that lets a stick go. It does that whenever Windows has not picked up the last state yet, and forgets the refused one | The newest state is kept and tried again every 20 ms | `test_a_refused_let_go_is_delivered_later` |
| Windows needs longer than the driver's one second to set up a new controller, and it looks broken | It gets 15 seconds | `test_windows_gets_time_to_set_up_a_new_controller` |
| The driver fails while a stick is pushed, and it stays pushed | The virtual controller is unplugged | `test_a_controller_whose_driver_fails_is_unplugged_not_left_pushed` |
| The Guide button opens Windows' or Steam's menu over the game | It is never passed on | `test_a_controller_is_passed_on_without_its_guide_button` |
| Another program on the PC reads the controller | Every program can. It is at rest whenever the game is not in front | `test_a_controller_is_let_go_with_everything_else` |

## What this does not do

- **It is not a sandbox.** A Windows Job Object stops leftovers, not attacks. [The accepted design](../security/render-sandbox-design.md) needs a full virtual machine with its own GPU, on certified hardware. Until then the per-account and per-machine approval gates stay.
- **It does not prove which model ran**, or that a render came from the customer's file.
- **No game is approved.** The only title is our own stream test. Games need written permission first.
- Controllers have no vibration, and only one per player works. A launcher that hands over to a program already running, such as Steam, looks like the game closed.
- Games need Windows 10 version 2004 or newer, to take one program's picture and sound without the rest of the PC. Microsoft promises the sound part only from build 20348 (Windows 11). A PC that cannot do it offers the stream test and nothing else.
- `GPUProvider.exe` hosts live sessions only with the `GPUStream` folder beside it. See `packaging/README.md`.
- Not built: real payments and payouts.

## Turning it on

Deploy the orchestrator **before** any new agent, because older servers refuse the new heartbeat fields.

1. Run a [coturn](https://github.com/coturn/coturn) relay with `use-auth-secret`. Set `TURN_URLS` and `TURN_STATIC_SECRET` on the orchestrator. Without them, sessions are refused with an explanation.
2. On the provider's PC, use Python 3.11 and install `agent/requirements.txt` and `agent/requirements-sessions.txt`. Install FFmpeg if it should convert videos.
3. Approve the machine and the customer with the `/v1/operator/...` endpoints. Your own account needs `is_operator` set in the database.
4. For renders and videos, build the web app with `VITE_RENDER_STORAGE_ORIGIN` set to the address in `RENDER_STORAGE_ENDPOINT`, without a path. Without it the browser blocks every upload. The bucket must also allow `PUT` from the web app's address in its CORS settings. The storage key needs permission to delete objects, or projects can never be deleted. `PROJECT_STORAGE_GB` sets how much each customer may keep (10 unless set).
5. For customers' own models, add each reviewed model with `PUT /v1/operator/models`. `ollama list` shows only the start of the digest; `/api/tags` has all of it. Then set `deployments_enabled` for the customer with `/v1/operator/customers/access`, and `MODEL_SPACE_GB` on the provider's PC.
6. Start the stream test from **Cloud gaming** and use **Measure delay**.

Set `BILLING_ENFORCED=true` only after giving pilot accounts credit. From then on a customer with no credit gets HTTP 402.

## Before calling it ready

[Test on a Windows PC with an NVIDIA card](../runbooks/gaming-pc-tests.md) gives the steps for most of these.

- [ ] The Windows CI job is green (credential store, Job Object, keys and clicks), and its list of skipped tests has been read.
- [ ] The stream test runs on a Windows PC with an NVIDIA card.
- [ ] Clicks land on target there with the screen set to 150%.
- [ ] The CI job did not skip the controller test, or a controller was tried by hand on that PC.
- [ ] `GPUStream.exe --self-test` reports nothing missing there.
- [ ] A model that needs a graphics card was loaded and answered there.
- [ ] Killing the agent there mid-session leaves no program running.
- [ ] Delay and picture are measured over a real connection, not one laptop.
