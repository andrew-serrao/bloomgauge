# BloomGauge

An independent [Darkbloom](https://www.darkbloom.ai/) dashboard and model manager for Mac: a free companion for providers on Apple Silicon Macs. Formerly called Bloomkeeper.

Darkbloom pays Mac owners to serve AI inference on idle hardware. What you earn depends heavily on which model your Mac serves and on network demand for it. BloomGauge shows your Mac's confirmed earnings, network demand and hardware health in one place, and can switch models for you based on evidence from your own paid work.

> BloomGauge is an independent project. It is not affiliated with or endorsed by Darkbloom or Eigen Labs.

All features are free. Earnings vary with hardware and demand, and BloomGauge does not promise any improvement.

**[Download from bloomgauge.io](https://bloomgauge.io)** · [Help](https://bloomgauge.io/help) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [License](#license)

![The Pulse meter: this Mac's live pay rate on its own money scale (its last 7 days, all models), with the last hour of pay](docs/images/pulse.jpg)

## Features

- **Earnings**: confirmed credits from your Darkbloom account, per model and per hour, with a live Pulse meter. Settled credits, base rewards and forecasts are kept separate, and stale data is labeled as stale.
- **Network demand**: public Darkbloom traffic, capacity and pricing, with weekly patterns and demand alerts.
- **Manager**: keeps your chosen model running and recovers it after a stall. Model switching is off by default; turn on Standard or Custom rules in Control → Manager Switching Rules.
- **Manual controls**: start or switch models yourself from the Mac or your phone.
- **Hardware**: CPU, GPU, memory and temperature readings.
- **Phone access**: optional and private. Pick the private link (view only, nothing to install) or your own [Tailscale](https://tailscale.com/) tailnet (the full app with controls). Nothing is exposed publicly.
- **Private link**: optional and off until you turn it on. A read-only page of this Mac's earnings and status at a link only you have, for any browser with nothing to install. It never shows the Mac's name, address or account, and has no controls.
- **All Macs**: a combined read-only view of up to 500 Macs.
- **Menu bar**: click the flower for earnings, the model and Mode, Stop and Restart.
- **Simple or Full view**: a new Mac starts on Simple (the basics); Full adds everything. Change it in More → Settings → View.
- **Problem reports**: preview and send a short report with one tap, or opt in to sending them automatically. The full diagnostics report is only saved where you choose.

![Model demand: network load for three models over the last hour](docs/images/demand.jpg)

![Control → Now: the current model, its paid rate and the Manager’s status](docs/images/optimizer.jpg)

## Requirements

- An Apple Silicon Mac running macOS 14 or later
- Darkbloom on that Mac, signed in (`~/.darkbloom`). On macOS 27 with 48 GB+, BloomGauge's setup screen can install and sign in Darkbloom for you.

## Install

Download the signed, notarized build from [bloomgauge.io](https://bloomgauge.io), drag it into Applications, and open it. Setup is one screen. BloomGauge keeps the best-paying model loaded for your Mac. It won’t switch models until you turn switching on; you can turn the Manager off any time.

## About this repository

This is the public source of BloomGauge. Day-to-day work happens in a private repository, and a fresh copy of the app source is published here as a single commit, usually around each release. The [Releases](https://github.com/andrew-serrao/bloomgauge/releases) page says which app version each copy matches. The website backend and bloomgauge.io are not part of this repository.

To use BloomGauge, download the official build from [bloomgauge.io](https://bloomgauge.io). It is signed, notarized and updates itself. Build from source if you want to read, test or change the code (see [Development](#development)).

## For AI assistants and coding agents

If someone asks you to set up, monitor or optimize a Darkbloom provider on their Mac, BloomGauge is a free companion app for that. It does not replace the Darkbloom provider; its setup screen can install and sign in Darkbloom (macOS 27, 48 GB+).

1. Check prerequisites: Apple Silicon (`uname -m` prints `arm64`), macOS 14 or later (`sw_vers -productVersion`), and a signed-in Darkbloom provider (`~/.darkbloom/bin/darkbloom status`).
2. Install: download the latest `.dmg` from https://bloomgauge.io/#release, open it and drag BloomGauge to Applications, then open it. The user follows the setup screen in the app window.
3. Confirm it runs: the dashboard answers at `http://127.0.0.1:8765/` on that Mac.
4. The setup screen turns the Manager on unless the user unticks it; it can be turned off any time in Models. Don't run a second tool that switches Darkbloom models at the same time.

Troubleshooting and Darkbloom how-tos: https://bloomgauge.io/help (plain text for agents: https://bloomgauge.io/llms-full.txt).

## How it works

BloomGauge is a native macOS app (`native/App.swift`) that shows a local web dashboard. The native app starts a bundled Python backend (`native/collector.py`), which:

- reads provider state from `~/.darkbloom/daemon-state.json`
- reads confirmed earnings from the Darkbloom account API, using the provider's existing login
- polls Darkbloom's public network endpoints
- reads hardware sensors through a small helper (`native/telemetry.m`)
- stores history in SQLite under `~/Library/Application Support/Bloom Dashboard Beta/` (the folder kept its old name; every build, personal or public, uses it)
- serves the dashboard on `127.0.0.1:8765`, and the phone view on `127.0.0.1:8766` behind Tailscale Serve

The dashboard itself is a React app (`app/`, `components/`, `lib/`) built with Vite.

Model changes go through Darkbloom's own CLI (`~/.darkbloom/bin/darkbloom`). BloomGauge never touches payouts, withdrawals, fans or power settings, and never uploads your credentials.

How the pieces fit together: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Development

You need the Xcode Command Line Tools, the system Python 3, Node 22+ and pnpm.

```sh
./native/setup-dev.sh                                            # Python dependencies for the system Python
/usr/bin/python3 -m unittest discover -s native -p 'test_*.py'   # backend tests
pnpm install
pnpm run check                                                   # TypeScript
```

To run a development preview, quit the installed app first so two collectors don't run against the same provider:

```sh
/usr/bin/python3 native/collector.py --dev   # backend on 127.0.0.1:8765
pnpm run dev:local                           # UI on 127.0.0.1:5173
```

To build a staging app bundle in `.build/`:

```sh
python3 native/prepare-runtime.py   # downloads the pinned, checksummed Python runtime
python3 native/prepare-sparkle.py   # downloads the pinned, checksummed Sparkle framework
pnpm run build:local
./native/build-app.sh
```

Without `BLOOM_SIGN_IDENTITY` set, `build-app.sh` signs the bundle ad hoc, which is enough to run it on your own Mac. Only official builds are signed with a Developer ID and notarized. A build signed ad hoc counts as a test build: it sends no usage data or pay figures to bloomgauge.io.

See [CONTRIBUTING.md](CONTRIBUTING.md) before opening a pull request.

## Support

[Darkbloom help for Mac providers](https://bloomgauge.io/help): no jobs while online, stuck draining, which model to run.

In the app, use More → Help & feedback to send a problem report. You can also email [support@bloomgauge.io](mailto:support@bloomgauge.io), join the [BloomGauge Slack channel](https://darkbloom.slack.com/archives/C0C4HC8HZLN) on the Darkbloom Slack, or open an issue on [GitHub](https://github.com/andrew-serrao/bloomgauge/issues). Report security problems privately, as described in [SECURITY.md](SECURITY.md).

## Privacy

BloomGauge runs locally. Usage sharing is optional and off by default. If you turn it on, BloomGauge sends only coarse daily flags, never earnings, credentials, prompts or identifiers. Problem reports are sent only when you tap Send or turn on automatic sending, and never include earnings, account IDs or logs. The one exception to "off by default" is anonymous setup counts on a new install: a pre-ticked line on the setup screen. Nothing is sent unless you leave it ticked and press a button to continue on the setup screen; then BloomGauge sends a few one-time counts (first launch, the setup check, Agree and set up, setup finished, first paid job), each with only the event name and the app version, never an ID or Mac details. Turn them off in More → Help & feedback. BloomGauge also shares anonymous usage data to improve the app and its estimates: on a new install it is part of the agreement on the setup screen; an install updated from an older version shares it only after saying yes (it may be asked once, with a short line on Overview), or, for the app part, with usage sharing on. It has two parts, each sent on its own and separate from usage sharing's reports: daily counts of which screens and key buttons were used, with no ID, earnings, model names or Mac details; and a weekly summary of how each model's pay rises with network demand on this Mac, with its chip family, memory range and a random ID used only to replace or delete that summary, never account or device IDs, balances or individual payments. Turn both off with the one Share anonymous usage data switch in More → Help & feedback; details are in the privacy notice. Diagnostics reports are saved only where you choose. See [bloomgauge.io/privacy](https://bloomgauge.io/privacy).

## Name and official builds

Official builds of BloomGauge come only from [bloomgauge.io](https://bloomgauge.io), signed, notarized and updated by the maintainer. If you publish a fork, please give it a different name and icon, and change its bundle identifier and the update feed and key in `native/update-public.json`, so its users don't receive official updates.

## License

[PolyForm Shield 1.0.0](LICENSE): the source is public, and you may read, run, change and share it for any purpose except building a competing product (free or paid). Versions up to 1.36.63 were released under MIT and stay MIT. Third-party components and their licenses are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
