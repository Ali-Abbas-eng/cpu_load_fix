# CPU Load Keeper

Some laptops freeze when their CPU goes idle. The usual causes are deep CPU power states, firmware or driver bugs.
**CPU Load Keeper** keeps the computer from ever going fully idle with a small, low-priority load, and it
detects every freeze. After each freeze it raises the load one step, until it finds the level that keeps the
machine stable. An optional AI assistant (Claude, ChatGPT, Gemini, a local model and many more) reads the
reports, works out the pattern, tunes the settings and can propose code changes.

Runs on **Windows 10/11** and **Linux** (Ubuntu, Debian, Mint, Fedora, Arch, openSUSE and others).

---

## Install

You don't need git or a GitHub account. Copy one line and paste it.

**Windows.** Open PowerShell (Start menu, type *PowerShell*) and paste:

```powershell
irm https://raw.githubusercontent.com/Ali-Abbas-eng/cpu_load_fix/main/install.ps1 | iex
```

Click **Yes** when Windows asks for administrator rights.

**Linux.** Open a terminal and paste:

```bash
curl -fsSL https://raw.githubusercontent.com/Ali-Abbas-eng/cpu_load_fix/main/install.sh | sudo bash
```

When the install finishes, the dashboard opens (on Linux, run `cpuloadkeeper dashboard`). From then on:

* protection starts automatically **at every boot, before anyone signs in** (a Windows service or systemd service),
* a **tray icon** shows the current load and status after you sign in,
* the dashboard is in the **Start menu / app menu** as *CPU Load Keeper*, or run `cpuloadkeeper dashboard`.

Nothing else is needed. On Windows the installer brings its **own private Python** inside the app folder, so it
neither uses nor needs any Python already on the computer. Before it registers the service, it checks the installation
by importing the app and running its self-test. Then it waits until the service actually answers.

**Updating or repairing:** run the same line again. It **removes the previous installation completely** (service,
tray entry, shortcuts, files) and installs the current version. Your reports and settings are kept.
If you already downloaded the code, run `install.ps1` (Windows, right-click > *Run with PowerShell*) or `sudo ./install.sh` (Linux) from that folder instead.

**If something goes wrong:** the dashboard starts the service itself when it is stopped, and shows a plain explanation
if it can't. `cpuloadkeeper doctor` prints the details. Every install run is logged to
`C:\ProgramData\CpuLoadKeeper\install.log`, and the service logs to `service.log` in the same folder
(Linux: `journalctl -u cpuloadkeeper`).

**Uninstall:**
Windows: `powershell -ExecutionPolicy Bypass -File "C:\Program Files\CpuLoadKeeper\uninstall.ps1"`.
Linux: `sudo /opt/cpuloadkeeper/uninstall.sh`.
Add `-Purge` / `--purge` to also delete the reports.

---

## How it works

| | |
|---|---|
| **Keeping the load** | Load workers are separate processes, each optionally pinned to one CPU. Each worker spins for part of every 100 ms. They run at **idle priority** (Windows `IDLE_PRIORITY_CLASS`, Linux `SCHED_IDLE`), so any other program that needs the CPU always gets it first. |
| **Collective mode** (default) | The *whole computer* must keep `cores × percent` of CPU busy. Load from other programs counts, and the keeper only fills the gap. While you work, the keeper's share drops to zero. *Per-core* mode tops up each pinned CPU instead; *fixed* mode always adds the load. |
| **Load ladder** | It starts at **1 core @ 20%**. After each freeze the load rises by +10% up to the maximum (80%), then one more core is added, starting again at 20%. Levels that froze before are skipped. Each level records its runtime, freezes and stalls, and becomes *stable* after 48 h without a freeze. |
| **Reports** | A heartbeat report every **5 minutes** (level, CPU use, keeper share, battery, busiest programs) plus an "alive" timestamp every 15 s. Everything is written to disk with fsync, so a hard power-off loses almost nothing. |
| **Telling freezes from shutdowns** | A normal shutdown or restart notifies the service, which writes a *clean shutdown* marker. A long press on the power button skips that. At the next boot the service sees the missing marker and checks the OS: Windows *Kernel-Power 41* (power button / bug check / sleep), *6008*, *1074*, or on Linux the previous boot's journal and pstore crash records. A battery that ran empty and a restart of the service itself are **not** counted as freezes. |
| **Live stalls** | A high-priority timer notices when the system stops responding (sleep and hibernate are excluded). Stalls of 3 s or more are logged. A stall of 20 s or more counts as a freeze. |
| **Confirmation** | After a detected freeze the dashboard asks *"Was this a freeze?"*. **No** undoes the step. The tray and dashboard also have **"I just had a freeze"** for freezes that recovered by themselves. |
| **Stopping** | The service never stops on its own. *Settings > Stop protection* stops it until the next boot, and this is recorded as a deliberate stop, not a freeze. |

## Dashboard

* **Overview**: current level, mode, live CPU chart (whole machine, keeper share and required level), load per CPU, the busiest programs, freeze confirmations, and quick actions (freeze, raise or lower the load, pause).
* **Load ladder**: every level as a grid (stable / froze / testing / untested) with runtime and freeze counts. Click a level to switch to it.
* **Power-ups**: every power-up, how it ended and the evidence, with a full event timeline. You can download the full text report.
* **AI assistant**: provider setup, "Ask the AI", proposed code changes with diffs (approve, reject or revert), past analyses and scheduled check-ups.
* **Activity log** and **Settings**: all criteria, plus service controls.

It follows the system light/dark theme (switch it in the bottom-left corner).

## AI assistant

Open **AI assistant**, pick a provider, paste an API key, choose a model (**Fetch models** lists the models your key can use), then turn on **Enabled**.

| Kind | Providers |
|---|---|
| Native Anthropic API | **Anthropic Claude** (default `claude-opus-5-5`), any Anthropic-compatible endpoint |
| OpenAI-compatible API | **OpenAI**, **Google Gemini**, **Azure OpenAI / AI Foundry**, Mistral, xAI Grok, DeepSeek, Groq, OpenRouter (hundreds of models), Together, Fireworks, Cerebras, Cohere, Alibaba Qwen, Moonshot Kimi, NVIDIA NIM, Hugging Face, GitHub Models, and any other OpenAI-compatible endpoint |
| On this computer | **Ollama**, **LM Studio** (no key needed) |

You need an **API key**. Chat subscriptions such as ChatGPT Plus, Claude Pro or Gemini Advanced do not include API access.
The key is stored encrypted (Windows DPAPI) or readable by root only (Linux), and the dashboard never shows it again.

**What the AI does.** It runs automatically a few minutes after a freeze, or when you ask. It reads the status, power-up history,
load levels, events and source code. Then it can:

* **change settings / the load level**, always validated and clamped to safe ranges;
* **propose code changes**. Each change is compiled and tested with the unit tests on a staged copy of the code.
  By default **you approve every change** in the dashboard with a full diff. Applying a change backs up the original files and
  restarts the service. If the service then fails to start or keeps crashing, the change is **rolled back automatically**
  (`cpuloadkeeper/guard.py`). You can revert any applied change with one click;
* **schedule a follow-up** to check the logs later and see whether a change helped.

The AI can't touch the installer, the service host, the tests, the rollback guard, the change manager or the key storage.
It has no shell access, and it can't lower the load's idle priority. The permission switches, maximum steps and daily run limit are on the same page.
Applied AI changes live in the install folder. Reinstalling or upgrading replaces them with the published code.

## Command line

```
cpuloadkeeper dashboard     open the dashboard
cpuloadkeeper status        print the live status as JSON
cpuloadkeeper freeze        "I just had a freeze": record it and raise the load
cpuloadkeeper stop          stop protection until the next boot
cpuloadkeeper start         start protection again (any signed-in user can do this)
cpuloadkeeper doctor        diagnostics: service state, files, last lines of the service log
cpuloadkeeper tray          start the tray icon
cpuloadkeeper service       run the service in the foreground (normally the service manager does this)
```

## Files

| | Windows | Linux |
|---|---|---|
| App | `C:\Program Files\CpuLoadKeeper` (private Python in `runtime\`) | `/opt/cpuloadkeeper` (Python environment in `.venv/`) |
| Reports, settings, AI history | `C:\ProgramData\CpuLoadKeeper` | `/var/lib/cpuloadkeeper` |
| Service | `CpuLoadKeeper` (services.msc), log in `service.log` | `cpuloadkeeper.service` (`journalctl -u cpuloadkeeper`) |

`events.jsonl` is the complete report log (one JSON event per line, all power-ups). `state.json` holds the current level and per-level statistics.

The dashboard and API listen on **127.0.0.1 only**. API calls need a token that only administrators/root and the installing user can read.

## Development

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt        # Windows: .venv\Scripts\...
python -m cpuloadkeeper service --dev      # runs as your user, data in a per-user dev folder
python -m cpuloadkeeper dashboard --dev
python -m unittest discover -s tests -t .  # unit tests + an end-to-end agent test against a fake model server
powershell -ExecutionPolicy Bypass -File install.ps1 -TestRoot $env:TEMP\clk-test   # full Windows install into a folder (no admin, no service) + smoke test
docker run --rm -v "$PWD:/src:ro" ubuntu:24.04 bash /src/tests/linux_smoke.sh   # Linux install + smoke test
```

```
cpuloadkeeper/        the app (Python 3.10+)
  engine.py           control loop, ladder, freezes, reports       analyzer.py  how did the last power-up end?
  loadgen.py          idle-priority load workers                   osinfo.py    Windows/Linux specifics
  api.py, web/        local API + dashboard (no external libraries) tray.py      tray icon
  ai/                 providers, LLM adapters, agent tools, code-change manager
  guard.py            start-up guard that rolls back broken AI changes
service/windows/      native Windows service host (built at install time with the C# compiler included in Windows)
service/linux/        systemd unit
install.ps1 / install.sh, uninstall.*
tests/
```

## License

MIT - see [LICENSE](LICENSE).

## Limitations

* A complete hard freeze can't be observed while it happens. It is detected from the evidence at the next boot.
* On Linux the journal must be persistent to tell a freeze from a normal shutdown when the service's own marker is missing. The installer turns persistence on.
* On some laptops Windows doesn't record that the power button was held. Those freezes show up as "unexpected power-off", which still counts as a freeze.
