# Test on a Windows PC with an NVIDIA card

Our code has never run on a real gaming PC. This guide does that, in two parts:

| Part | What you need | What it proves |
|---|---|---|
| **1. The PC on its own** | The PC | Video encoding, Blender and upscaling on the graphics card, window capture, the controller driver |
| **2. Play from the laptop** | The PC and the laptop on the same network | Enrolling, streaming, a real game, clicks on a scaled screen, clean-up, a customer's own model |

Part 1 is useful without part 2. Most of the time goes into downloads. Write your results in the [form at the end](#results).

**You need:** Windows 11 is best. Windows 10 needs version 2004 or newer, and game sound may not work there. An NVIDIA card. About 30 GB of free disk space. For the controller step, any Xbox-style controller.

Commands marked **PC** go into PowerShell on the Windows PC. Commands marked **Laptop** go into a terminal on the Linux laptop.

---

## Part 1: the PC on its own

### 1. Update the NVIDIA driver

Install the newest driver from [nvidia.com/drivers](https://www.nvidia.com/drivers) and restart. With an old driver, Blender cannot use the card.

### 2. Install the tools

**PC:**

```powershell
winget install -e --id Git.Git
winget install -e --id Python.Python.3.11
winget install -e --id Gyan.FFmpeg
winget install -e --id BlenderFoundation.Blender.LTS.4.5
winget install -e --id Ollama.Ollama
winget install -e --id ViGEm.ViGEmBus
```

- **ViGEmBus** is the driver behind the virtual controller. Its author retired it in 2023, so nobody fixes problems in it any more. Leave it out if you don't want it. Only the controller tests need it.
- **Ollama** is only needed for step 15.

Then **close PowerShell and open a new one**, or it will not find the new programs.

### 3. Get the code

**PC:**

```powershell
cd $HOME
git clone -b feat/gaming-sessions https://github.com/RUSHAB3979/Decentralized-Network
cd Decentralized-Network
py -3.11 -m venv agent\env
.\agent\env\Scripts\python.exe -m pip install pytest==9.1.1 -r agent\requirements.txt -r agent\requirements-sessions.txt
```

Stay in this folder for every later PC command.

### 4. Three quick checks

**PC. Streaming parts and video encoder:**

```powershell
.\agent\env\Scripts\python.exe -m agent.sessions.stream --self-test
.\agent\env\Scripts\python.exe -m agent.sessions.stream --probe
```

Good:

```text
{"type": "self-test", "missing": [], "capture": true}
{"type": "probe", "encoder": "nvd3d11h264enc", "hardware": true, "capture": true}
```

**PC. Blender:**

```powershell
.\agent\env\Scripts\python.exe -c "from agent.runtime import blender as b; p = b.find_binary(); print(b.detect_version(p), b.detect_device(p))"
```

Good: a version and `OPTIX`, for example `4.5.10 OPTIX`. On older cards `CUDA` is also fine. `CPU` means Blender cannot use the card.

**PC. FFmpeg and upscaling** (the first run can take a minute):

```powershell
.\agent\env\Scripts\python.exe -c "from agent.runtime import media as m; f = m.tools()[0]; print(m.encoder(f, 'h264'), m.encoder(f, 'hevc'), m.upscales(f))"
```

Good: `h264_nvenc hevc_nvenc True`.

### 5. Run all agent tests

Unplug any real controller. **Don't touch the mouse or keyboard while this runs:** it opens small windows and sends them real clicks and keys.

**PC:**

```powershell
$env:Path += ";C:\Program Files\Blender Foundation\Blender 4.5"
.\agent\env\Scripts\python.exe -m pytest -rs agent | Tee-Object results.txt
```

Good: **0 failed**, about 227 passed, and **1 skipped** with the reason `checks the other platforms`.

Read the other reasons if more are skipped. Each one is something that was not tested:

| Reason | What to do |
|---|---|
| `Blender is not installed` | Check the folder in the first command |
| `FFmpeg is not installed` | Open a new PowerShell window |
| `no graphics card here that FFmpeg can upscale on` | Update the NVIDIA driver |
| `the ViGEmBus driver is not installed` | Install it (step 2) and restart the PC |
| `this Windows has no Xbox controller driver` | Run Windows Update, then try again |

If a Blender test times out, run the command once more. Blender prepares its graphics code the first time, which can be slow.

**Part 1 is done.** Keep `results.txt`.

---

## Part 2: play from the laptop

The laptop runs the server and the browser. The PC is the host. Both must be on the same network.

The live site is not used here. The agent only talks to a server over HTTPS or on `localhost`, so an SSH tunnel makes the laptop's server look like `localhost` to the PC.

### 6. Start the server

**Laptop, terminal 1:**

```bash
cd ~/Decentralized-Network
cp -n .env.example .env
sed -i "s/changeme_strong_password_here/$(openssl rand -hex 16)/; s/^SESSION_ICE_POLICY=.*/SESSION_ICE_POLICY=all/" .env
sudo docker compose -p gputest up -d db
orchestrator/env/bin/python -m uvicorn orchestrator.main:app --port 8090
```

Good: `Uvicorn running on http://127.0.0.1:8090`. Leave it running.

- `SESSION_ICE_POLICY=all` lets the two computers connect directly, without a relay. Use it only for your own computers: each side sees the other's IP address.
- `-p gputest` gives this test its own database, so your other data is not touched.

**Laptop, terminal 2:**

```bash
cd ~/Decentralized-Network/web-client
VITE_ORCHESTRATOR_URL=http://localhost:8090 npm run dev
```

**Laptop, terminal 3.** This makes a short command for the database:

```bash
cd ~/Decentralized-Network
sql() { sudo docker compose -p gputest exec -T db psql -U marketplace -d marketplace -c "$1"; }
curl -s localhost:8090/health
```

Good: `"status":"ok"` and `"db":"ok"`.

### 7. Make two accounts

Open these on the laptop in Chrome, Edge or Brave. The addresses can be made up, because no email is sent.

1. **Player:** <http://localhost:3000/Decentralized-Network/#/signup>
2. **Host:** <http://localhost:3000/Decentralized-Network/#/provider/signup>

### 8. Connect the PC to the laptop

**Laptop, terminal 3:**

```bash
sudo systemctl start sshd
whoami
ip -4 -br addr
```

Note the user name and the address that looks like `192.168.x.x`.

**PC, first PowerShell window.** Put in your own values and type the laptop's password when asked:

```powershell
ssh -N -L 8080:127.0.0.1:8090 USER@192.168.x.x
```

It prints nothing when it works. Leave it open.

**PC, second PowerShell window:**

```powershell
cd $HOME\Decentralized-Network
Invoke-RestMethod http://localhost:8080/health
```

Good: `status` is `ok`.

### 9. Start and enrol the agent

**PC, second window:**

```powershell
$env:ORCHESTRATOR_URL = "http://localhost:8080"
$env:MODEL_SPACE_GB = "20"
.\agent\env\Scripts\python.exe -m agent.app
```

If Windows Firewall asks about Python, allow **private networks**. The video needs it.

1. **Laptop:** in the provider console, open **Enrolment keys** and click **Generate key**. It works once, for 15 minutes.
2. **PC:** paste the key into the **GPU Provider** window.

The PowerShell window should show both of these lines:

```text
[sessions] video encoder: nvd3d11h264enc
[blender] renders on OPTIX
```

### 10. Approve the account and the PC

**Laptop, terminal 3:**

```bash
sql "UPDATE users SET is_operator = TRUE, sessions_enabled = TRUE, deployments_enabled = TRUE;"
sql "UPDATE provider_nodes SET session_eligible = TRUE, inference_eligible = TRUE;"
```

Both should say `UPDATE 1`. `UPDATE 0` in the second line means the PC is not enrolled yet.

In the provider console, the PC now shows **Approved**, **Online** and **Accepting work**.

### 11. Stream test

On the laptop, as the player, open **Cloud gaming**. The **Stream test** card should say **1 machine free**, after up to 30 seconds. Click **Start**.

- [ ] A moving picture appears and there is sound.
- [ ] A click on the picture changes its colour.
- [ ] **Connection** shows a direct path and close to 60 frames per second.
- [ ] **Measure delay** gives a number. Write it down. With everything on one laptop we measured 51 to 78 ms.

Click **End session**.

### 12. A real game

We use [SuperTuxKart](https://supertuxkart.net/), a free, open-source racing game.

**PC, a third PowerShell window:**

```powershell
winget install -e --id SuperTuxKart.SuperTuxKart
$game = (Get-ChildItem "C:\Program Files*\SuperTuxKart*" -Recurse -Filter supertuxkart.exe | Select-Object -First 1).FullName
$game
@{ supertuxkart = @{ executable = $game; arguments = @("--windowed", "--screensize=1280x720") } } | ConvertTo-Json -Depth 3 | Set-Content -Encoding ascii "$env:LOCALAPPDATA\GPUProvider\launch_profiles.json"
```

The third line must print a path that ends in `supertuxkart.exe`. Keep `-Encoding ascii`, because the agent cannot read the file otherwise. **Start the game once by hand,** finish its first questions, and close it.

**Laptop, terminal 3:**

```bash
sql "INSERT INTO session_titles (title_id, kind, name, publisher) VALUES ('supertuxkart', 'game', 'SuperTuxKart', 'SuperTuxKart Team');"
sql "INSERT INTO title_approvals (title_id, rights_basis, commercial_status, evidence, reviewer) VALUES ('supertuxkart', 'internal_demo_only', 'conditional', 'Test between my own two computers', 'me');"
```

This records an **internal demo**, which only operators can see. It is not permission to offer the game to customers.

On the laptop, the **SuperTuxKart** card should soon say **1 machine free**. Click **Start** and check:

- [ ] The game opens on the PC, and its picture and sound reach the laptop.
- [ ] You can drive with the keyboard.
- [ ] Menu clicks land exactly where you click.
- [ ] Open Notepad over the game on the PC. The laptop must **not** show Notepad, and your keys must **not** type into it.
- [ ] **End session** closes the game on the PC.

### 13. A scaled screen

1. **PC:** Settings > System > Display > **Scale: 150%**. Then quit the agent from its tray icon and start it again (step 9, no new key needed).
2. **Laptop:** start the game again and click several menu buttons, also near the edges.

- [ ] Clicks still land exactly where you click.

Set the scale back afterwards.

### 14. Controller and crash

**Controller.** Connect it to the **laptop**, not the PC. Start the game and press a button on the controller.

- [ ] The page says **Controller connected**.
- [ ] You can drive with it.
- [ ] Push a stick and hold it, then switch to another browser tab. The kart must stop steering within about a second.

**Crash.** Keep the game running. This ends the agent without warning.

**PC, third window:**

```powershell
Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object CommandLine -like "*agent.app*" | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
Start-Sleep 3
Get-Process supertuxkart -ErrorAction SilentlyContinue
```

- [ ] The last command prints **nothing**, because the game closed too.
- [ ] The laptop says the session ended, within about 30 seconds.

Start the agent again (step 9) before the next step.

### 15. A customer's own model

First read the model's exact fingerprint, then delete it, so that the agent has to download it itself.

**PC, third window:**

```powershell
ollama pull smollm:135m
(Invoke-RestMethod http://localhost:11434/api/tags).models | Where-Object name -eq "smollm:135m" | Select-Object digest, size | Format-List
ollama rm smollm:135m
```

**Laptop, terminal 3.** Replace `DIGEST` and `SIZE` with those two values:

```bash
sql "INSERT INTO model_catalog (model, digest, kind, size_bytes, min_vram_mb, licence, evidence, reviewer, available, updated_at) VALUES ('smollm:135m', 'DIGEST', 'chat', SIZE, 1000, 'Apache-2.0', 'https://ollama.com/library/smollm', 'me', TRUE, now());"
```

On the laptop, open **Model APIs** > **Your own machine**, choose the model and click **Start**. Wait for **Ready**.

- [ ] **PC:** `ollama ps` shows the model with **100% GPU**.
- [ ] **Laptop:** make a key under **API keys**, then send a prompt under **Playground**. An answer appears. This model is tiny, so the answer may be nonsense.
- [ ] Stop the model on the page. After that, `ollama list` on the PC no longer shows it.

---

## Clean up

**PC:** quit the agent from its tray icon and close the SSH window. To remove the controller driver, run `winget uninstall --id ViGEm.ViGEmBus`.

**Laptop:** press Ctrl+C in terminals 1 and 2. Then in terminal 3:

```bash
sudo systemctl stop sshd
sudo docker compose -p gputest down -v
```

`down -v` deletes this test database and nothing else. To run part 2 again later, start from step 6. The PC then needs a new enrolment key.

## When something goes wrong

| What you see | Likely reason |
|---|---|
| `[sessions] video encoder: none, live sessions are off` | Old NVIDIA driver, or the packages from step 3 are missing |
| `Configure an HTTPS orchestrator or use localhost` | `ORCHESTRATOR_URL` is not `http://localhost:8080` |
| `This machine belongs to another provider account` | The PC was enrolled under another host account. Sign in to that one, or clean up and start again |
| The card says **No machine free now** | Not approved (step 10), or the agent or SSH window was closed |
| The page stays on **Starting on the host** | Windows Firewall blocks Python. Allow it on private networks, and set this network to **Private** in Windows |
| The game opens but no picture comes | `launch_profiles.json` starts a launcher instead of the game itself |
| `container name "/marketplace_db" is already in use` in step 6 | An older database container of this project exists. Run `sudo docker stop marketplace_db`, then `sudo docker rename marketplace_db marketplace_db_old`, and repeat step 6. Its data is kept |
| `password authentication failed` in terminal 1 | `.env` changed after the database was made. Run the `down -v` command above, then step 6 again |

The stream's own log on the PC is `%LOCALAPPDATA%\GPUProvider\stream.log`.

## What this does not test

- **A complete render job.** That also needs a storage bucket. Step 5 does render a real frame with Blender on the card.
- **The packaged `GPUProvider.exe` and `GPUStream.exe`.** This guide runs the agent from source.
- **Playing over the internet.** That needs a relay, and the delay will be higher.
- **Safety against bad files.** There is no sandbox yet, so only run files and games that you trust.

## Results

Copy this, fill it in and send it back with `results.txt`. That file can contain your Windows user name.

```text
Card and driver:
Windows version:
Step 4  self-test / encoder / Blender device / FFmpeg line:
Step 5  passed / failed / skipped, and the reasons:
Step 11 stream test: works? delay in ms, frames per second:
Step 12 game: picture, sound, keyboard, clicks, Notepad hidden, closes:
Step 13 clicks at 150%:
Step 14 controller drives, lets go, game gone after the crash:
Step 15 model: 100% GPU, answer, deleted:
Anything odd:
```
