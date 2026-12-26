# How BloomGauge stays out of Darkbloom's way

BloomGauge runs beside Darkbloom on the provider's Mac. Darkbloom's privacy rests on a hardened provider process, App Attest and the coordinator's checks ([Darkbloom security docs](https://docs.darkbloom.dev/security/overview.md)). This page lists everything BloomGauge reads, runs and sends, so a reviewer can check that none of it weakens those guarantees. File names are in `native/` unless stated; [ARCHITECTURE.md](ARCHITECTURE.md) has the wider picture.

## What it never does

- It never attaches to, inspects or patches the Darkbloom provider process or its memory, and never changes Darkbloom's binary.
- It never sees inference requests or replies routed by the coordinator, and never handles Darkbloom's encryption keys or App Attest keys.
- It never routes work or talks to the coordinator on the provider's behalf. Work reaches the Mac only through Darkbloom.
- It never installs Darkbloom from anything but the signed release (below), and never reinstalls, signs out or restarts a Darkbloom it found already set up during setup.

## What it reads on the Mac

| What | Why | Where |
| --- | --- | --- |
| `~/.darkbloom/daemon-state.json`, once a second | Status: models loaded, serving, verification state | `collector.py` |
| `~/.darkbloom/watchdog.log` | Darkbloom's own restart history, for Keep this Mac earning's checks and reports | `guardian_*.py` |
| `~/.darkbloom/auth_token` | Sent only to `api.darkbloom.dev/v1/provider/account-earnings` to read the owner's own earnings | `collector.py` (`fetch_earnings`) |
| `~/.darkbloom/local.json` | Address of Darkbloom's authenticated local endpoint; refused unless private to the user and on loopback | `prewarm.py` |
| `darkbloom sandbox status --json`, at most once a minute, just before each command, and up to 10 times after it, only when the Sandbox add-on's folder exists | Sandbox state, job slots, images, disk use. Its host ID, console link and paths are dropped (its one free-text `detail`, up to 200 characters, is kept only in the states whose text the card shows, with any link or path in it replaced by “…”, because Darkbloom puts the approval link and folder paths there); the output of every Sandbox command is read and never logged | `sandbox_control.py` |
| Darkbloom's LaunchAgent plist and `provider.toml` | The model and options Darkbloom runs with | `optimizer.py`, `model_slots.py` |

## What it runs

All through Darkbloom's own command line, `~/.darkbloom/bin/darkbloom`:

| Command | When | Where |
| --- | --- | --- |
| `start` (with `--model`, `--autopilot` or the owner's options), `stop`, `restart` | Model switches by the Manager or the owner, recovery of a stuck Mac, resuming after a pause | `optimizer.py`, `provider_control.py`, `stall_control.py`, `guardian_pause.py` |
| `addon hold --lease-seconds …` and `addon release` | Pause (owner's Pause now, or Pause on battery, off by default). Fail-open: the lease runs out if BloomGauge quits. Never `--force` | `guardian_pause.py` |
| `sandbox pause`, `sandbox resume`, `sandbox setup --yes --no-browser --linux-slots N --macos-slots N` | The owner's Pause, Resume, Change slots and Repair buttons in the Mac window (the phone may only pause and resume), and, only with the owner's switch on, a repair of a slot stuck for 5 minutes with no job. Always with both counts, never while the status shows a job running (one that starts in between is left to the installer, which refuses with exit 4) or an app update is prepared, no `--force`. The repair by itself waits after every try, also one that changed nothing (up to 30 minutes), stops after two that didn't free the slot (until a pause, or an hour without a stuck slot), and is not sent if another Sandbox command was made while it read the status | `sandbox_control.py` |
| `login`, `logout`, `models download` | Setup and the owner's Sign in to Darkbloom | `darkbloom_setup.py` |
| `autopilot disable` | Only when the owner confirms turning Darkbloom Autopilot off | `autopilot_view.py` |

It also changes one setting in `provider.toml`, `[backend] max_model_slots`, only after the owner picks a value and confirms (`model_slots.py`).

## Requests to Darkbloom's local engine

- **Warm-up after a switch:** one short request through the authenticated local endpoint (`prewarm.py`). It needs `--local-endpoint` with auth on; it refuses an endpoint off loopback or a discovery file other users can read.
- **Stall test:** when steady work stops, one small test request (`stall_control.py`). It goes through Darkbloom's public API if the owner stored an API key, otherwise to the local engine. The owner's own "Test my Mac" always goes through the API.

These requests are unpaid and local, and they never pass through the coordinator, so they can't affect routing or earnings.

## Restarts and App Attest

Restarting Darkbloom starts a new session, and on macOS 27 that means a new App Attest exchange with Apple. BloomGauge limits restarts for verification problems (`stall_recovery.py`, `verify_due`): two for a stalled Apple call or a check outside the login session, up to four spaced 1 h, 2 h and 4 h apart for plain pending, then none for a day. It makes no restart at all when the setup can't support App Attest, or when Apple rejected this session's key (`apple_invalid_key`). In that case every restart would generate another key and raise Apple's risk metric for the Mac, so BloomGauge tells the owner instead.

## Installing Darkbloom

`darkbloom_install.py` installs only from Darkbloom's release JSON over HTTPS. It checks the bundle's SHA-256, pins code signing to `io.darkbloom.provider` and team `SLDQ2GJ6TL`, checks Gatekeeper and runs a smoke test before an atomic swap. It never runs Darkbloom's install script. An install that doesn't match the pin is left alone.

## Admin access

One optional, owner-approved rule (`CachePermission.swift`) lets BloomGauge run `/usr/sbin/purge` with no arguments and no password, to free file cache when it blocks a model load. It is off until the owner turns it on, and removing it deletes only that rule. Nothing else runs as root.

## Darkbloom's console

The optional "Connect Darkbloom" window loads Darkbloom's official console. It passes only an allowlist of reputation fields back to BloomGauge (`App.swift`, `reputation-bridge.js`).

## What leaves the Mac

- **To Darkbloom:** the earnings read above, and public network endpoints (`/v1/stats`, `/v1/pricing` and similar) with no login.
- **To BloomGauge's site:** anonymous usage data (on by default for new installs, no lasting ID); pay summaries, beta usage reports and activity sharing only after the owner opts in; problem reports only when sent. None of it includes prompts, replies or Darkbloom keys. See `usage_reporting.py`, `pay_sharing.py`, `activity_sharing.py`, `support_reports.py`.
- **Phone view:** through the owner's own Tailscale network only (`remote.py`).

## The owner can turn off

- The Manager, and with it every automatic model switch (Optimizer off).
- Keep this Mac earning, which turns off stuck-Mac recovery and its restarts.
- Pause on battery (off by default) and the cache-purge rule (off by default).
- Repairing a stuck Sandbox slot by itself (off by default; Sandbox card, Mac window only). A repair the owner presses is separate and always asks first.
- Every optional data share.

## Open questions for Darkbloom

- Is a third-party app using `darkbloom addon hold` for its Pause acceptable, or should Pause use `stop` and `start`?
- Should stall test requests go through Darkbloom's public API only, never the local engine?
- Is there an official API for approval status and reputation, to replace reading them from the console window?
