# Contributing

Thanks for helping improve BloomGauge. Bug reports, reliability fixes and test cases from different Mac models are the most useful contributions right now.

## How contributing works here

The source is public under the [PolyForm Shield license](LICENSE). Development happens in a private working repository; pull requests opened here are reviewed here, and accepted changes are carried over by the maintainer with your authorship kept.

1. Work on a branch and open a pull request into `main`. Please don't push to `main` directly. Open the pull request as a draft if you want early feedback.
2. Sign the [Contributor License Agreement](CLA.md) once. A bot comments on your first pull request with the exact sentence to reply with, and your signature covers your later pull requests too.
3. Run the commands under "Making changes" on your own Mac and say in the pull request what you ran and what passed. The maintainer may also run the GitHub Actions checks.
4. The maintainer reviews every pull request and is the only person who merges. Changes to the areas listed in [`.github/CODEOWNERS`](.github/CODEOWNERS) get a closer look and may be declined, so open an issue to talk them through before you start.
5. Only the maintainer builds and publishes releases, from their own Mac. Please don't run release, signing or publishing scripts, and don't touch the update feed.

## Reporting a problem

Open an issue that includes:

- your BloomGauge version, Mac chip, memory size and exact macOS version
- the Darkbloom provider version (`darkbloom status`)
- what you expected, what happened, and the steps to reproduce it

A diagnostics report (More → Help & feedback) is useful. Review it before attaching it. Never include credentials, auth tokens, account or device IDs, private Tailscale addresses or raw logs.

## Making changes

1. Run `./native/setup-dev.sh` once, then make sure the backend tests pass before you start:
   `/usr/bin/python3 -m unittest discover -s native -p 'test_*.py'` (the vendored packages are built for the system Python)
2. Keep changes focused, and add or update tests with them. The optimizer's safety checks (minimum runs, switch limits, memory, idle, power and temperature) have deterministic tests. Keep them passing.
3. Run `pnpm run check` if you changed the UI. `pnpm test` runs the JavaScript and backend tests; pull requests run both, plus the typecheck, in GitHub Actions. If you changed how BloomGauge starts, stops or switches the provider, also run `pnpm gate` (the keeps-earning gate: about three minutes on the fake Darkbloom; a release needs it to pass).
4. Format before you commit: `pnpm run format` (TypeScript, JavaScript and JSON, settings in `.oxfmtrc.json`) and `ruff format` (Python, settings in `ruff.toml`). Swift is formatted by hand.
5. Never run a development collector and the installed app against the same provider at the same time.

## Ground rules

- No change may start automation, switch models or send data without an explicit user action. On a new install, setup's ticked "Manager on" line is that action only because it is visible when the person presses Agree; existing installs keep their mode.
- Keep confirmed money, estimates and forecasts clearly separate in the UI.
- Don't add network destinations, telemetry or credentials handling without discussing it in an issue first.
- Don't bypass, spoof or tamper with Darkbloom's attestation, security, enrollment, metering, payout or routing controls, and don't reverse engineer Darkbloom's software. Darkbloom's Terms of Service don't allow either.
- Never commit passwords, tokens, keys, real account or device IDs, real Tailscale names or addresses, or anyone's personal data. Use placeholders such as `example.com` and `studio.test.ts.net`, like the existing tests do.
- Commit with your GitHub no-reply address (GitHub → Settings → Emails → "Keep my email addresses private") so your own email isn't recorded in the history.
- Don't add repository secrets, self-hosted runners or new workflows. Changes under `.github/` need the maintainer's OK first.

By sending a contribution, you agree to the [Contributor License Agreement](CLA.md). It lets the maintainer ship your work under the project's [license](LICENSE) or other terms. It transfers the copyright in your contribution to the maintainer, who licenses it back to you so you can still use your own work any way you like.
