# BloomGauge 1.65.9 tester guide: See when a paying model is missing from your Manager list

**1.65.9 (build 16509) · candidate tester guide · Apple Silicon/macOS 14+**

This guide targets BloomGauge 1.65.9 (the sections below 1.62 are carried-forward history and use older screen names) and does not certify implementation, signing, notarization or a physical installation. Install only after the organizer confirms the release and final checksum. Use the confirmed build and an approved isolated fixture for technical cases; leave all results **not_run** until actually observed. The separate kit introduction identifies the current public release and preparation status.

## Known limit in 1.65.9

- **Restart after a crash.** If Darkbloom crashes, it may not start again on its own with this version. This is not confirmed yet. If it stays stopped, pick a model and use Start in Model controls on Control > Now. If you see it happen, tell us when it was and whether the Manager was on.

## New in 1.65.9

- **Version.** About shows Version 1.65.9 (16509); on 1.65.8 with automatic updates on, 1.65.9 installs by itself.
- **What's changed card.** Once, on Control > Now: "See when a paying model is missing from your Manager list", with a pointer to More > Help > What's new. No privacy line of its own.
- **Paying build missing.** With a Manager list that has Gemma 4 26B (the $0 build) but not Gemma 4 26B QAT 4-bit, Control (Models the Manager uses) and Pays now show a "Turn on ... for the Manager" notice naming the QAT build, with how to add it. Adding it makes the notice go away.
- **Not in your Manager list.** With the Manager on and a list saved, Pays now rows for models outside the list show the tag "not in your Manager list".
- **Manager unchanged.** The Manager's choices are the same as on 1.65.8; the notice is display only.

## New in 1.65.8

- **Version.** About shows Version 1.65.8 (16508); on 1.65.7 with automatic updates on, 1.65.8 installs by itself.
- **What's changed card.** Once, on Control > Now: "Fewer stuck models, no Terminal needed", with a pointer to More > Help > What's new. No privacy line of its own; a Mac that skipped 1.65.6 still sees its Manager-use detailed usage data line.
- **Start Darkbloom.** With Darkbloom stopped, Start in the app and in the menu bar starts it; no Terminal step is needed.
- **Download a model.** In the Manager plan, a dimmed chip says the model isn't downloaded yet; its chip downloads it from the app, with no Terminal step.
- **Model that can't load.** When Darkbloom says a model can't load, or it fails to load twice, the Manager moves to a model that fits instead of retrying it.
- **Unpaid builds.** The Manager never runs, recommends or tries a model build that Darkbloom paid nothing for across the network in the last 7 days.
- **Me first.** On Darkbloom 0.10.11 or later, after Darkbloom next starts, network jobs keep running after a model warm-up (no 2-minute pause). If you set "me first" yourself, your setting stays.
- **Energy.** Earnings totals show the same numbers as on 1.65.7. BloomGauge no longer re-adds every payment every 20 seconds, so it uses less energy while open.
- **Smaller fixes.** Pause on battery stays paused after the Mac sleeps. Manual doesn't get stuck on two models, and Confirm asks before running two or more. Network news says when Darkbloom moves a model this Mac serves to a new build. Demand over time opens on the models this Mac hosts.

## New in 1.65.7

- **Version.** About shows Version 1.65.7 (16507); on 1.65.6 with automatic updates on, 1.65.7 installs by itself.
- **What's changed card.** Once, on Control > Now: "Manager switches no longer wait forever", with a pointer to More > Help > What's new. A Mac that skipped 1.65.6 also sees its Manager-use detailed usage data line.
- **Held switch.** When the Manager's live switch is held because Darkbloom is busy with a request, the Control card says "until H:MM at the latest" (30 minutes after the first hold). Each retry goes at its next-try time; the card never shows a frozen 0:00 and leaves about a minute after a missed next try.
- **After 30 minutes.** The switch goes ahead (one busy-give-up row in the decision log). Requests already running finish and are paid; only new requests wait during the switch.

## New in 1.65.6

- **Version.** About shows Version 1.65.6 (16506); on 1.65.5 with automatic updates on, 1.65.6 installs by itself.
- **What's changed card.** Once, on Control > Now: "The Activity log shows how the Manager runs", with the Manager-use detailed usage data line and a pointer to More > Help > What's new. A Mac that skipped 1.65.5 also sees its move-grade line.
- **Activity log.** Changing between the Manager on Recommended, your pick, Manual, or a pause adds a "Now running: …" line; a model held back after a failed load adds a warning line with how long and how many in a row.
- **Detailed usage data.** Hourly summaries carry minutes on the best model, your pick, Manual and paused (needs storefront #65, live Nov 3).

## New in 1.65.5

- **Version.** About shows Version 1.65.5 (16505); on 1.65.4 with automatic updates on, 1.65.5 installs by itself.
- **What's changed card.** Once, on Control > Now: "Sandbox pay kept apart, real Macs-like-yours ranges, and graded Manager moves", with the move-grade detailed usage data line and a pointer to More > Help > What's new. A Mac that skipped 1.65.2 also sees 1.65.2's detailed usage data line.
- **Sandbox pay.** Pay from Darkbloom Sandbox jobs and other non-job pay never counts toward a model; Your earning days and the day view add "+ $X Sandbox and other pay" when it is above 0, and it counts in the day's total. While the Sandbox runs a job, Control says inference is paused.
- **Macs like yours ranges.** The range on a Macs like yours figure is where 8 in 10 of those Macs' 3-hour stretches landed (the tap text says so); the figure itself is unchanged.
- **Compare thin rows.** Analysis > Compare with Your Mac: a thin demand or load row next to levels this Mac has run shows a gray, hatched ≈ estimate, never marked best. Demand per Mac reads in ¢/h.
- **Move grades.** About 4 hours after each automatic Manager move, a move.grade line appears in the Activity log under Show details.
- **Agent controls.** A refused agent change doesn't use the 2-an-hour limit; the limit message says when it resets; pick_model with trial_hours 0 is a plain pick; get_status reports agentChanges.
- **App Attest.** When Apple rejects the key, BloomGauge sends one notice and does not restart Darkbloom for it.

## New in 1.65.4

- **Version.** About shows Version 1.65.4 (16504); on 1.65.3 with automatic updates on, 1.65.4 installs by itself.
- **What's changed card.** Once, on Control > Now: "One clear Manager, near-live shared pay, and connect your own agent", ending with a pointer to More > Help > What's new. A Mac that skipped 1.65.2 also sees 1.65.2's detailed usage data line.
- **One target, one status.** The Manager card shows one model it is aiming for and one status, and says which better-paying models it isn't weighing, and why. A model counts as fitting in memory only once it has served on this Mac.
- **Your own agent.** The built-in MCP server lets Claude, Cursor and similar tools read BloomGauge. Changes need Let your agent make changes in More > Settings, which is off by default; any change shows in the Activity log.
- **Near-live shared pay.** Macs like yours figures arrive within minutes; groups of 1 or 2 Macs count and the tag says how many. This Mac is left out of its own figure.
- **Missing hours.** After BloomGauge was quit, totals read as at least that amount and say how much time is missing. Quitting BloomGauge asks first.
- **Advisor and Accuracy.** The Switch or Stay call fits in one line with how sure it is and is graded the next day; the Accuracy card shows how often the calls were right.

## New in 1.65.3

- **Version.** About shows Version 1.65.3 (16503); on 1.65.2 with automatic updates on, 1.65.3 installs by itself.
- **What's changed card.** Once, on Control > Now: "Switches wait out the cache limit, and Rules stay reachable under Autopilot", ending with a pointer to More > Help > What's new. A Mac that skipped 1.65.2 also sees 1.65.2's detailed usage data line.
- **Switch cache wait.** When a model switch needs to clear the macOS file cache a second time within a minute, it waits out the rest of the minute and carries on; the old model does not come back. A model you pick yourself never waits.
- **Autopilot Control layout.** With Autopilot on, Control keeps its full layout: Rules opens, and Manual and Manager still show, each with a box to turn off Autopilot and confirm before they take over.

## New in 1.65.2

- **Version.** About shows Version 1.65.2 (16502); on 1.65.1 with automatic updates on, 1.65.2 installs by itself.
- **What's changed card.** Once, on Control > Now: "The Manager runs Recommended or your pick", with the detailed usage data line about the 7 days before, ending with a pointer to More > Help > What's new.
- **Manager choices.** Control > Now offers Recommended or A model you pick. After the update a pinned or chosen model stays your pick; otherwise the Manager runs Recommended from the model it serves now, with no move at once. Rules show Off or Custom rules; no Standard.
- **Pay source tags.** Every model pay figure carries its tag: Your pay, Macs like yours, List price or Rough. For the model running now (30+ warm minutes in the last hour), Your pay is the last hour's pay.
- **Expected pay over time.** Overview has the Expected pay by model chart (day, 3 days, week), marked as estimates, with the credit to Ben Buschmann's Darkbloom model scores.
- **Autopilot.** Says it runs in shadow mode and changes no models.
- **Worth running?** More > This Mac shows the card: last 24 h job pay plus base reward minus measured power cost at the rate set under Energy; without a rate it asks for one.
- **Detailed usage data.** Turning it on also sends the 7 days before (never before Oct 25, 2026); a Mac already sharing sends that week once after the update.

## New in 1.65.1

- **Version.** About shows Version 1.65.1 (16501); on 1.65.0 with automatic updates on, 1.65.1 installs by itself.
- **What's changed card.** Once, on Control > Now: "Real pay from more Macs like yours, and a fuller activity log", ending with a pointer to More > Help > What's new. A Mac that skipped 1.65.0 also sees 1.65.0's detailed usage data line.
- **Shared pay.** For a model this Mac hasn't served lately, the Macs like yours figure uses real pay from Macs with the same chip (groups of 3 or more) when too few of its exact type share. Tapping it in Analysis > Models says "were paid on it over the last few hours" for real pay, "priced by tokens" otherwise.
- **Activity log.** Changing model, Manager on/off and Set levels each add a line; the log no longer shows a settings change every 15 seconds.

## New in 1.65.0

- **Version.** About shows Version 1.65.0 (16500); on 1.64.1 with automatic updates on, 1.65.0 installs by itself.
- **What's changed card.** Once, on Control > Now: "One expected pay figure, your own levels and an activity log", with a line saying detailed usage data is now on, ending with a pointer to More > Help > What's new.
- **Expected pay.** Each model shows one expected pay figure in ¢/h with a range (8 hours in 10), and says whether it comes from this Mac's pay or Macs like yours. Pays now, by model is ranked bars, best first; a model without expected pay shows "-".
- **Your levels.** Fair, Good and Great are hidden until you use Set levels on the Model demand card; then the row words, bar and "good from" follow your levels.
- **Manager card.** Lists every model weighed against home; a Switching row (Off, Standard, Your rules, Paused) opens the rules; "Ahead, but not enough" replaces "Not counting yet"; no "Excursions are off" line.
- **Picks.** Picking another model switches live after a quiet moment, with no Darkbloom restart (Darkbloom 0.9.10 or later).
- **Pause on battery.** Off by default. Pause now and Resume now work, and a paused Mac reads "Paused for power", "Paused by you" or "Paused by an add-on".
- **Alerts.** "No model loaded" after 15 minutes with nothing loaded (Mac and phone, even in quiet hours). "Network demand low" is on by default and needs 7 days of saved history.
- **Activity log and Export.** More > Help > Activity log has Actions and Hours. Export my data is one card.
- **Detailed usage data.** On by default. An updated Mac sends from the update on and shows a one-time Overview notice ("Detailed usage data is now on.", Got it / Turn off); a Mac that turned off another kind of sharing before sees "Something changed: ..." and sends nothing until that notice has shown. Turning it off stops sending. Test builds mark what they send as a test.
- **Disk writes.** More > This Mac has a Disk writes card; a note before a Qwen model starts says it writes far more to the SSD than Gemma.

## New in 1.64.1

- **Version.** About shows Version 1.64.1 (16401); on 1.64.0 with automatic updates on, 1.64.1 installs by itself.
- **What's changed card.** Once, on Control > Now: "The Manager turns on from Manual again, and long requests are left to finish", ending with a pointer to More > Help > What's new.
- **Manager turn-on.** Turning the Manager on from Manual while Darkbloom is serving works, and no longer drops back to Manual after about 10 minutes. A turn-on that cannot finish says why in Control and offers "Try turning on again" when trying again can help.
- **Long requests.** The Manager waits for a Qwen model's busy request to finish before moving off it, up to 30 minutes in all (20 on Gemma). After 12 minutes on one request the status reads "Working on a long request" (18 on Qwen 3.5 9B, 24 on Qwen 3.8 27B); "Looks stuck" shows only when nothing has finished for 10 minutes and the graphics chip is quiet.
- **Failed moves.** A move that fails reopens Darkbloom on the model it was serving. If a switch leaves Darkbloom closed to new work, BloomGauge restarts it at 20 minutes (26 on Qwen 3.8 27B).
- **Cache cleanup.** The notice says what really happened, and a cleanup stopped by a crash no longer blocks the next one.
- **Diagnostics.** Shows a timeline of recent Manager activity.

## New in 1.64.0

- **Version.** About shows Version 1.64.0 (16400); on 1.63.0 with automatic updates on, 1.64.0 installs by itself.
- **What's changed card.** Once, on Control > Now: "Faster Manager switches, near-zero pay alerts and a fleet view", ending with a pointer to More > Help > What's new.
- **Manager moves.** The Manager switches models with Darkbloom's switch command instead of restarting it: History reads "Switching from ... without restarting Darkbloom", the Restart light says no restart was needed, and a switch is not counted as a restart. It only moves when Darkbloom is idle and waits at most 5 minutes.
- **Stuck requests.** If one request runs and nothing finishes for 30 minutes (20 on Gemma), BloomGauge restarts Darkbloom itself.
- **Autopilot.** Control > Now > Autopilot shows the Confirm bar and a progress bar; the phone can join too.
- **Near-zero pay jobs.** The Overview shows their share in the last hour; a wave can raise an alert.
- **Next hr.** Every model has an estimate, as a range when data is thin; "over 10x usual" for near-idle models; "Can't run" for models your Mac cannot run.
- **Network demand.** Whole-network volume as far back as saved, and a "Macs like yours" bar.
- **Overview.** Dollars per hour bars are half as tall with Your earning days under them.
- **My Macs.** Find Macs on your Tailscale network and add up to 100 at once.
- **Export my data.** The CSV has a tiny_jobs column; jobs no longer include base rewards.

## New in 1.63.0

- **Version.** About shows Version 1.63.0 (16300); on 1.62.2 with automatic updates on, 1.63.0 installs by itself.
- **What's changed card.** Once, on Control > Now: "Expected pay by model, network demand and a steadier Manager", ending with a line about the weekly pay summary (More > Settings > Privacy) and a pointer to More > Help > What's new.
- **Expected pay by model.** The chart formerly called Pay now, over time has 1 d, 3 d, 7 d and 30 d under the graph; the choice is remembered and the same on Overview, Analysis > Models and Control > Now. 7 d and 30 d average more, so they read as a line.
- **Network demand.** Analysis > Network has a Network demand card: a row of bars for each model on its own scale (All models, the top 6, Other), with requests, share and the change on the 7 days before. 24 hours is hourly, 7 days is 6-hour bars, 30 days and All time are daily. Tap a bar to pick it in every row, tap a name to enlarge its row.
- **Day-one card.** On days 1 to 8 a slim card under the Pulse shows the range Macs like yours are paid; Load now, by model can show "shared" pay beside the starting estimate. If sharing is on, the weekly pay summary also says which minutes counted and which Darkbloom version you run.
- **Standard.** The estimate-error margin is measured on this Mac (20% to 80%); a 5-minute window up to 10% under the bar still counts. "Switch on strong network evidence" is gone from Control. Control shows the model Darkbloom is serving, so the Manager does not wait to return to a model already running.
- **Export my data.** More > Help has Export my data (daily earnings by model, CSV).
- **Earnings Pulse dials.** On wide windows each dial sits beside its own graph, and the one overlaid hour graph is now two graphs, one per dial.
- **Wording and look.** One style for durations, ages, Mac classes and money; Last 7 days names its window; 4 px spacing, 16 px phone margin, one empty-state look; setup, tour and Guide fixes.

## New in 1.62.2

- **Version.** About shows Version 1.62.2 (16202); on 1.62.1 with automatic updates on, 1.62.2 installs by itself.
- **One status.** Each Mac has one live status (Working on a request, Serving, Waiting for paid jobs, Switching, Switch waiting, Looks stuck, Stopped, Not earning). It shows as a light in the Earnings pulse tile, in the Overview banner, in Control > Now and in the menu bar panel, and explains itself on hover or tap.
- **Stuck request.** After 12 minutes on one request, Restart Darkbloom in Control > Now offers Restart now (drops the request, unpaid). On Qwen 3.5 9B, whose longest answers take about 12 minutes alone, that waits until 18 minutes, and on Qwen 3.8 27B, whose longest answers take about 21 minutes alone, until 24 minutes, unless nothing has finished for 10 minutes and the graphics chip is quiet. When a switch is stuck waiting on a request and BloomGauge started it, BloomGauge restarts Darkbloom itself at 20 minutes (26 on Qwen 3.8 27B, but 20 if nothing has finished for 10 minutes and the graphics chip is quiet). A Stop you pressed is never undone.
- **No daily restart limit.** The three-an-hour limit stays; End now and Go back now always go.
- **Pay now.** A ring at the right edge of each model's line on Expected pay by model (called Pay now, over time before 1.63) shows pay right now; an unserved model's own-curve pay in Load now, by model is held to twice what Macs like yours earn.

## New in 1.62.1

- **Version.** About shows Version 1.62.1 (16201); on 1.62.0 with automatic updates on, 1.62.1 installs by itself.
- **Pulse bars.** The Earnings pulse card shows "Dollars per hour" bars beside the gauges again (Earnings detail keeps its chart).
- **Chart window.** On Earnings detail, the chart window, measure and model you pick stay when you switch to Credits or Days and back.
- **Manager on a kept model.** If the Manager is on with a model you kept (pinned), choosing Manager and confirming makes that model the Manager's home; nothing restarts.
- **Last hour.** Overview's Last hour line counts every paid job in the hour and names the last one, even a job older than two minutes.

## New in 1.62.0

- **Version.** About shows Version 1.62.0 (16200); on 1.61.x with automatic updates on, 1.62.0 installs by itself.
- **What's changed card.** Once, on Earnings: "A new home, menu bar and phone setup", pointing to More → Help → What's new for the full list.
- **Tabs.** Earnings (opens on Overview; Earnings detail and All Macs next to it), Control (Now, Manager Switching Rules: Off, Standard or Custom), Analysis (Models, Network, Activity), More. Settings has a Simple or Full view; an updating Mac stays on Full.
- **Analysis.** Models opens on Expected pay by model (called Pay now, over time before 1.63; point at the chart for a readout); Best model at each load has dotted guess lines; Ben Buschmann's Darkbloom model scores are credited under Which model pays best. Network has Top accounts and the Macs search. A ~ marks an estimate; gray numbers show the hours behind them.
- **Menu bar.** Click the flower for earnings, model, Mode, Stop and Restart; Show Earnings on Icon is in the flower's menu.
- **Phone.** A new Mac's setup ends with "Check your Mac from your phone." (skippable); a small "Set up on your phone" button stays at the top until a way is on.
- **Look.** New type sizes, corners and spacing, light and dark; larger tap targets.
- **Standard rules.** Standard switches to a model when its Pay now stays ahead of your home model's by more than the switch costs and the estimate's usual error, for about 20 minutes; a card says when it is weighing a switch, with a timer. If Manager was on, Standard is now active; Off stops it.
- **Long or stuck request.** One request in progress for 12 minutes or longer shows "Working on a long request" on Overview (18 minutes on Qwen 3.5 9B, 24 on Qwen 3.8 27B). If nothing has finished for 10 minutes and the graphics chip is quiet, it shows "Looks stuck" at 12 minutes on every model. Force restart (asks first) is offered for both.
- **Idle power.** About a fifth less CPU when idle (measured on one Mac).

## New in 1.61.2

- **Version.** About shows Version 1.61.2 (16102); on 1.61.0 or 1.61.1 with automatic updates on, 1.61.2 installs by itself.
- **What's changed card.** Once, on Earnings: "A tour of BloomGauge", pointing to More → Help → What's new for the full list.
- **Tour.** More → Tour walks through Earnings, Analysis and the habits that make a Mac pay with example numbers; Overview's welcome card opens it too. On a new Mac, first-launch setup shows the tour as a recommended step with Skip.
- **First week.** On a Mac in its first week: the Pulse says where its figures come from, "× usual" shows from the first minute, day 1 reads as a part day, and a card you can close under the Pulse lists what is still learning (gone on day 9).

## New in 1.61.1

- **Version.** About shows Version 1.61.1 (16101); on 1.61.0 with automatic updates on, 1.61.1 installs by itself.
- **Report a problem.** More → Help → Report a problem → Review report works again and the report can be sent.
- **Manager On after Autopilot.** After Darkbloom Autopilot's Turn off, while Darkbloom still offers three or more models, Manager On says "Darkbloom is still offering N models. Pick one model in BloomGauge’s model controls." up front and saves nothing; Change model still goes through; after one model is picked, On holds.

## New in 1.61

- **Version.** The window title shows BloomGauge 1.61 and About shows Version 1.61.0 (16100). If you were on 1.59 with automatic updates on, 1.61 should install by itself while you're away, and a "What's new in BloomGauge 1.61" banner appears once on Earnings (if the 1.59 "What's changed" card is still due, that card shows instead and 1.61's notes stay under More → Help → What's new).
- **Control tab.** Models is now Control. Restart BloomGauge, Restart Darkbloom and Test my Mac sit together near the top of Control → Now; the restart buttons ask first. Occasional actions sit under one More row; trial buttons say End trial or End trip.
- **Phone.** On your own phone you can restart BloomGauge, turn Darkbloom Autopilot off, run Test my Mac and run Prepare for a model. A restart waits for any model change, check or Darkbloom command in progress and installs a waiting update. Joining Autopilot and setting up Test my Mac stay on the Mac.
- **Switch readout.** Control → Now shows each model switch step by step with a timer, says why a switch failed and when it goes back to the earlier model. A one-line strip on Earnings shows a switch while it runs, waits or fails. The header light reads Ready, Switching, Not ready or Checking.
- **Analysis.** History is now Analysis and opens on Compare by load (Macs like yours = list-price estimates; Your Mac = what it was paid). Best is marked only when figures are firm; rough figures are gray.
- **Model demand.** After 24 hours of readings each bar shows its usual range this week; a gray gap says why there are no figures; a same-chip-any-memory row is labeled and never called best.
- **Network banner.** Shows the share of Macs not getting work and for how long, clears when Darkbloom recovers with a green note for 15 minutes; problems under 5 minutes stay off it.
- **Manager.** Restarts Darkbloom after two refused reloads (within the usual restart limits); turning it on with nothing serving brings the home model back after about 3 minutes. Manager → Confirm works after a timed trial, and a Darkbloom 10-minute-wait cutoff is not treated as a failed load.
- **Confirm and wording.** Confirm says up front when this Mac would refuse a choice; a failed estimate read says estimate unavailable; Model demand and Autopilot advice both say Not enough data when data is thin.
- **Ternary Bonsai 2 9B.** Dashed violet line in charts, no pay data yet, no default Manager switching rule.

## Carried forward from 1.59

- **Three modes.** Control → Now has Manual, Manager and Autopilot. Choosing a mode shows a preview; nothing changes until you press Confirm.
- **Your mode carries over.** Manual stays Manual, Manager stays Manager, Autopilot stays Autopilot. A model you had pinned becomes Manual with that model (it keeps running) and Keep this Mac earning is on.
- **Manual.** It can run several models at once (with each model's estimated pay per hour, a memory warning that names a model that won't fit, and a note that each model gets less work when several run together), or one model for a chosen time, after which the Mac goes back to what ran before. In the Manager, Change model moves now and Home model is where it comes back to.
- **Manager takeover.** Once the Manager has run on this Mac, it can take over from any selection, including a pair or three or more models.
- **Not enough data.** Model demand says Not enough data instead of Low pay when fewer than 30 hours of data are behind a model.
- **Verification restarts.** When Darkbloom stays on Serving verification pending, BloomGauge's automatic restarts wait 1 h, then 2 h, then 4 h, up to four times.

## Carried forward from beta43

- **New name.** After updating, the window, menu bar, About and notifications should say BloomGauge. History, settings, the phone link and the manager's state should carry over. The app file may keep its old name after a Sparkle update; that's expected.
- **Automatic updates.** More → Help & feedback should show **Update BloomGauge automatically**, turned on unless you had turned update checks off before. When the next version comes out, BloomGauge should download it and install it on its own while you're away from the Mac (about 10 minutes without mouse or keyboard). It should reopen on the new version with the window as it was (closed stays closed), without taking focus, and the manager should keep its home model. It must not install during a model switch or warm-up, or while the manager is trying a bigger model. Help should say "An update is ready…" while one is waiting, and **Install Update Now** in the BloomGauge menu should install it right away. Beta43 itself installs the old way: approve it once.
- **Reload after an idle unload.** When Darkbloom unloads an idle model, BloomGauge should load a model again within a few minutes, without "Darkbloom is loading" or "Not enough free memory" lingering. With cache cleanup allowed this should work every time, not just once.
- **Manager on battery.** Turning the manager On while unplugged should work; the manager's own demand switches still wait for power.
- **macOS 27 / App Attest without MDM.** On a Mac Darkbloom verifies through App Attest only, a failed switch should come back to the previous model within a few minutes, Qwen3.8 (M5 Macs) should be pickable, and the Reputation card should show "Self-signed trust".
- **Pair fallback.** With two models chosen and not enough memory for both, BloomGauge should serve one and say so, then return to the pair when memory frees up.
- **Pulse.** One earnings graph with 1 h to 7 d views and "earned in the last …"; a Today tile with the end-of-day estimate.
- **Notifications.** Optimizer → Overview → Notifications should list each alert kind for Mac and phone. Mac notifications should ask for permission once and open the right screen when clicked. Phone notifications should show amounts unless you turn that off. Quiet hours should be off by default, so alerts arrive right away at any hour; if you turn them on, they should hold everything except problems (and battery warnings, where the build has them) until they end.
- **Network clearance.** Right after a restart, the status should say the network hasn't cleared this Mac yet, and statistics shouldn't count those minutes.
- **Problem reports.** The review sheet's Optimizer line should say "(Manager)" or "(older optimizer)".

## Carried forward from beta42

- **Manager keeps running.** After updating, the manager should still be on if it was on. With a custom endpoint set up, BloomGauge should not loop on "provider settings changed". On Darkbloom 0.9.10 or 0.9.11 it should reach Warm and ready.
- **Macs like yours.** The Overview should compare your pace with similar Macs, and flag it if they are earning while yours stalls.
- **It's not you.** During a network-wide outage a banner should say so, and BloomGauge should hold restarts and automatic reports.
- **Network news.** Note whether news items appear and are accurate.

## Carried forward from beta41

- **Manager.** With the optimizer on, it should name a home model and keep it running. After a failed switch or about 10 minutes with no model ready, it should bring the home model back rather than switching itself off. Note any move it makes and the reason it gives.
- **What's changed card.** After updating, the Optimizer tab should show a one-time card; closing it on the Mac should hide it on the phone too.
- **No false alarm.** "Run status unavailable" should not appear while BloomGauge is running normally.
- **Hourly bars and light mode.** The Overview should show hourly $/hour bars beside the Pulse; More → Appearance should switch between System, Light and Dark.
- **My Macs.** It should list every model with its pace and show whether the Manager is on.

## Carried forward from beta40

- **Many models offered.** With three or more models offered in Darkbloom and only some loaded, the optimizer notice should say statistics are on and name the loaded models. When Darkbloom loads or unloads a model, statistics should pause briefly and then resume.
- **Model list.** Models BloomGauge can use should list every model your Mac offers; one that Darkbloom's catalog no longer lists appears dimmed.
- **Held-back reports.** If an automatic problem report is held back, the prompt should stay so you can send it yourself.

## Carried forward from beta39

- **Automatic reports.** With "Send these automatically" on, the same problem should send at most once a day, the same kind of problem at most every six hours, and no more than three reports a day, even with the phone view open or after a restart. Reports you send yourself should always go through.

## Carried forward from beta38

- **New name.** After updating, the window, menu bar and About should say BloomGauge. History, settings, the Manager's plan and the phone link should carry over. The app file in Applications may keep its old name; that is expected.
- **Pace units.** The Pulse meter should show cents per hour. Tap the number to switch to dollars; the choice should survive a restart.
- **Phone view.** With phone access on, your phone link should keep working after the update.
- **Help & feedback.** It should offer the support page, the BloomGauge Slack channel and Email support (support@bloomgauge.io).

## Carried forward from beta37

- **Settings that stick.** Change the dashboard layout or dismiss the What’s new banner, quit BloomGauge and reopen it: the change should still be there.
- **Model names.** With more than one Gemma 4 26B variant downloaded, model lists should show which is which (8-bit, QAT 4-bit).
- **Stall recovery.** If work stops and BloomGauge lets the optimizer try another model, note whether it switched and how long it took.

## Carried forward from beta36

- **Memory for larger models.** With cache cleanup permission on, open a larger model in the optimizer’s model details: it should show "File cache cleared before switching". A model that only fits after cleanup should no longer say it needs more memory. If a switch still finds too little memory after cleanup, the current model should keep running.

## Carried forward from beta35

- **Learning time after a failed switch.** If a switch fails, the optimizer’s learning time used should stay within the limit you set, and learning runs should resume the same day.

## Carried forward from beta34

- **What’s included.** When a problem-report prompt appears, click "What’s included": a short list of what the report contains should open inside the prompt.
- **Automatic reports.** Replaced by the beta39 limit.

## Carried forward from beta33

- **Optimizer page.** Open Optimizer: your plan should load, not stay on "Your plan is reconnecting". If stall recovery has restarted your provider, the run history should list it as "Stall recovery restart".

## Carried forward from beta32

- **Switching with Darkbloom 0.9.9.** Check `darkbloom --version`. On 0.9.9 or later, switch models in Manual while the Mac is serving: the switch should start right away, the old model should finish its accepted requests, and the new model should become Warm and ready. Note how long it took. Afterwards, `~/.darkbloom/daemon-state.json` should not show the provider drained with no model loaded.
- **Recovery from a failed switch.** If a switch fails, Darkbloom should be serving again within a few minutes. The optimizer stays paused until you turn it back on.
- **Learning time.** Learning runs should use the learning time you set (not a fixed two runs a day), each model at most every four hours. Setting learning time to Off should leave the optimizer page working.

## Carried forward from beta31

- **Overview sentence.** Earnings → Overview should open with one line like "Earning $0.06/hr on Gemma 4 26B · $1.90 today · optimizer watching demand". It should match the Pulse dial and the optimizer card.
- **One pace, in dollars.** The Pulse dial, My Macs and the optimizer should show the same pace (last five warm minutes, in dollars). My Macs should not show $0.0000 while a Mac is serving.
- **Only BloomGauge's window can change settings.** Open http://127.0.0.1:8765 in Safari on the same Mac: numbers should load, but saving any setting should say "Open BloomGauge on this Mac to change settings". The same change in BloomGauge's window should work. Phone access should work as before.
- **Phone data.** Leave the phone view open on Overview for 5 minutes and note whether it feels lighter; screens other than Overview refresh every 5 seconds.
- **Names and polish.** Each model should have one name everywhere (for example GPT-OSS 20B). The What's new banner should appear only on Overview. Pair tests that ended show their date.
- **Automatic problem reports.** On the phone you should be able to turn them off but not on.
- **Optimizer explainer.** On a Mac with no saved optimizer plan, choose Optimizer on. A "What the optimizer does" window should appear with Turn on with 3-day boost, Turn on without boost and Not now. With the boost, check Learning boost shows about 3 days left once the optimizer is fully on. "What it does" on the optimizer card reopens the window without turning anything on.
- **Serving model on Pulse.** Earnings → Overview should show "Serving" and the current model (both for a pair) above the gauge, and the demand arc should describe the same model.
- **My Macs.** With two or more Macs connected, check the combined live pace, the Models across your Macs table and each Mac's demand label. A sleeping Mac should show Unreachable and drop out of the combined pace.
- **Stay in touch (optional).** More → About BloomGauge: Save needs an email or @handle and the consent tick; Remove should delete it. Only use your own contact details.
- **Improve starting estimates (optional, off by default).** Turning it on should report how many models were shared; turning it off should say the summary was deleted.
- **Stall recovery and shadow estimates.** If a stall panel appears on the optimizer page, record the steps it lists and whether work resumed.

## Carried forward from beta29

- **Protect level and learning time.** On the optimizer card, set Protect earnings above and Learning time. With the optimizer on, confirm BloomGauge does not start a learning run while the current model pays above your protect level, and that learning runs stay within the daily time you chose.
- **What BloomGauge knows about each model.** On the optimizer page, check that each model shows expected pay, measured time and when it was last measured, and that barely-used models are not picked for learning.
- **Optimizer style.** Move the slider from Very passive to Very aggressive and open Fine-tune to see the values change together. Type one value; the slider should show Custom. Out-of-range values should be refused with the allowed range shown.
- **Learning boost.** Start a 24-hour boost, save a plan change while it runs, then stop it. Your own limits should be unchanged afterwards.
- **Stall recovery.** If paid work stops for several minutes while network demand holds, note whether BloomGauge sent a test request, restarted or tried another model, and whether work resumed. Record the times in your result file. Do not try to cause a stall.
- **Live readings.** Leave the dashboard open for 10 minutes. The optimizer status should not flip to "Waiting for fresh local readings" every half minute.

## Dashboard layout

On Earnings, use **Edit layout** to move a card with its drag handle and with the arrow buttons (up, down, left, right); a card should rise into any empty space above it, including beside a shorter card. Make a full card half width and check it goes to the side with room. Add the Power draw and GPU use cards from Show cards. Hide a card, restore it, resize a desktop card and save. Reload to check persistence in that browser. Verify Cancel discards changes and Reset previews defaults before Save. Check desktop and phone layouts separately, including a narrow phone view; neither should overwrite the other. Confirm rearranging cards does not change reporting, plan settings or provider state.

## Experimental next-hour Earnings Outlook

Inspect a model with supported recent paid pace, one with complete historical hours, one with measured zero and one with missing history. Missing evidence must not become a zero-dollar forecast. The display must state its already-warm assumption and that it does not predict future changes in demand. In an isolated fixture, briefly fail refresh: the saved value may remain only for its original forecast window. Once that hour ends, it must not silently extend the forecast.

Verify customer forecasts persist locally through reopen, remain isolated by account and Mac, and are compared only with complete observed outcomes. Unselected models have no assumed earnings. Interrupted/incomplete hours stay excluded; later credit corrections can revise outcomes without rewriting the original prediction. Setup preview must create no journal activity. Viewing or recording a forecast must not enable automation, start a model, change usage consent or start the optimizer trial. No forecast-accuracy or earnings-uplift result is assumed.

## Trial reviews and earnings confirmation

Use isolated synthetic fixtures. An ordinary comparison needs a qualified saved paid benchmark. A weak or inconclusive trial cannot repeat immediately without the required new evidence. A review that cannot resolve by its deadline must close as inconclusive and release active review ownership. Check the displayed paid alternative and why it can or cannot switch; closure alone must not force an unavailable model.

Exercise fresh demand independently of the alert cache. A brief data or memory interruption may pause confirmation while retaining earned progress within its limits. Missing intervals, duplicate samples and elapsed wall time without evidence must not add confirmation credit. Check expiry and renewed evidence, and verify final identity/resource/freshness checks still govern dispatch.

## Manual selection, Manager on and optional cache cleanup

Choose a model different from the saved selection while stopped. The primary action must name and start that selected model, with automatic switching off. While running, the action must identify the selected switch target. Stale readiness from a previous session must not claim that a stopped model is ready. Ordinary model selection should not require Terminal commands.

In an isolated fixture with insufficient memory and eligible cleanup permission, test both Manual Start and Optimizer on. Each explicit operation may attempt one cleanup, respects the shared cooldown, then requires a newer measured memory reading with enough space before loading. Duplicate clicks, lost/5xx replies, reopen, changed account/session/config and choosing Manual must not create another cleanup or stale Start. On should keep its preparation state visible rather than briefly appearing to revert to Manual. Failed recovery must explain the remaining shortage.

Inspect the optional permission controls in the installed Mac app and the Mac-only explanation on the phone. Setup/removal must use the native macOS approval flow, accept only BloomGauge's fixed no-argument purge permission, and never start a model. Cancel must preserve the model selection. Use mocked commands for technical cases; leave actual administrator grant/revoke, live purge and physical model-start results **not_run** unless deliberately observed by the tester during normal use.

## Retained controls and report behavior

Keep reporting and Manual controls usable. Optimizer access is included without a countdown; opening charts or updating does not enable automation.

Verify reports still require review and explicit Send independently of optional usage sharing. Earlier unconfirmed reports are not recovered or automatically retried. A matching receipt establishes delivery; a lost receipt remains unconfirmed. Do not send live test reports solely to fill out this checklist. Independent customer Mac/phone installation, real permission changes, sleep/wake, update/rollback and earnings improvement remain **not_run** until observed.

## Earnings and model comparison updates

- Pulse opens with Earnings bars over Last 1h. Inspect model-colored intervals, choose the other graph styles and change the range; verify the selection is retained in the same browser. Confirm signed credits, covered zero and missing intervals remain distinct. The warm-time meter and elapsed-time bars use different denominators.
- In Manual model selection, inspect recorded warm-hour pay, output size, historical next-eight-hour demand and conditional income. Unknown evidence must stay unknown; a conditional estimate is not promised income. Inspect the live optimizer panel and its detailed comparison without issuing a model command for QA.
- In Network, inspect Activity, Requests, Output tokens and This Mac earnings across ranges. Activity is active plus queued concurrency, not completed traffic. Completed work has no invented model allocation; earnings exclude base rewards and other Macs. Missing roster values/coverage remain partial or gaps, including Other and summary totals.
- Verify weekly traffic follows the viewer's current local hour, preserves a separate Now marker during inspection and supports Current hour. This is whole-network traffic, not a switching recommendation or predicted local pay.
- Check credit sorting, model/reward filters and totals against confirmed records with the displayed account/device scope. Clear filters without changing credits or plan settings.

## Audit corrections and conservative experiment reviews

Use disposable synthetic fixtures for technical policy cases. The supervisor's local runtime observation is separate from customer installation or proof of added income.

- Evaluate the same five settled calendar minutes at multiple offsets within a minute. Rates and recent-pay protection must remain consistent; unsettled/future credits, real coverage gaps and other sessions remain excluded.
- A well-supported paid opportunity must not acquire the speculative discovery pressure floor solely because current income is below the aspiration. Running-experiment ownership, productive recovery, freshness, dwell, confirmation and command-time guards still apply. Incomplete evidence is not measured zero.
- An ordinary experiment has a purpose, saved comparison, review deadline and explicit keep/return/alternative/hold/inconclusive outcome. A deadline requests review, never a blind command into an unavailable or stale incumbent. Record clock occupancy separately from restart downtime.
- The discovery sampling budget shows elapsed minutes used over the last 24 hours, the limit and the reservation needed for another trial. At the limit, new discovery trials are held while returns and independently supported paid upgrades remain eligible. Unresolved legacy lifecycles retain their reserved allowance; completed trials awaiting review remain a hold only until resolved or closed as inconclusive at the bounded deadline.
- Receiving a tiny payment proves payment was seen, not economic success. Competitive outcomes require a sufficient contemporaneous comparison; sparse, stale or unmatched results stay uncertain. Existing history, original forecast windows and intentional pauses remain intact.
- Leave physical recovery, independent updates, economic uplift not_run unless actually observed. No live provider interruption, purge or artificial switch is needed to run these cases.

## On/Manual controls and serving-status compatibility

- Verify explicit On starts a reviewed stopped provider at most once, reports its observed progress, waits for warm/identity/resource checks and resumes the exact saved pool, policy, dates and history.
- Choose Manual while readiness or Start is pending. No later step may enable automation. A command already dispatched may finish; Manual keeps serving work separate from Stop.
- Reuse the exact request after a lost response. Match its receipt, not merely a healthy GET; no duplicate Start occurs. Restart and timeout never replay an unfinished On request.
- Keep cached controls responsive while historical summaries, service inspection or readiness checks are deliberately delayed in isolated fixtures. Stale/failed analytics stay separate from current control state.
- Verify completed-plan, unavailable serving model, unsupported multi-model automation and update blockers give one useful action. Phone controls must not bypass Mac-only endpoint setup.
- Observe increasing three-model output through online-to-serving-to-online roster transitions. Pulses/session remain live. Offline/unknown/non-hardware/wrong-identity rows revoke proof; changed mapping requires fresh serving output.
- Keep physical customer Mac/phone installation, natural expiry, real sleep/wake, customer recovery and economic improvement marked not_run unless independently observed.

## Three-plus-model reporting continuity

An already matched Mac with all selected models warm and observed serving output can keep aggregate live readings through a brief network roster timeout. The original verification expires after three minutes; a timeout does not extend it. Cold, stale, changed or authoritatively invalid provider state still pauses reporting. A successful verification refresh must not briefly reset an otherwise continuous live pulse.

- In an approved isolated fixture, test a transient roster timeout and a successful refresh while the same warm session stays fresh. Confirm continuity without adding credits or reconstructing missing readings.
- Check the original verification deadline and cold/stale/changed/invalid states still stop live reporting. A roster success alone after a real gap cannot claim new serving output.
- Provider controls must still fail closed on every roster refresh error. Aggregate multi-model readings never become solo/pair optimizer evidence.
- These are engineering fixture cases. Independent customer installation and recovery remain not_run until observed; do not interrupt a customer's provider to reproduce them.

## Bounded recovery after a genuine gap

After a real cold, stale or changed-session gap, a newly valid warm model set requests fresh roster verification from the existing background loop. Extra checks are coalesced and limited to one per15seconds; an unchanged failed scope keeps its normal retry delay. The old proof is never reused, and new output is still required. The traffic meter needs20seconds of verified warm intervals after recovery. Diagnostic identity warnings now distinguish automatic-control checks from separate multi-model reporting.

- In an isolated fixture, recover all selected models after a cold or changed-session gap. Verify fresh roster confirmation and new output before live readings resume.
- Repeated transitions must not trigger roster checks more than once per15seconds. Cold, invalid, pending and solo/pair states must not use this request path.
- A three-model diagnostic control-identity warning must not claim the separate reporting match is missing.
- Customer recovery and physical-device behavior remain not_run until observed.

## Daily earnings colors and outlook

Green starts at $2.50/day, purple at $3/day and gold at $4/day. Calendar cells remain confirmed credits. Today’s end-of-day card adds only the expected remaining earnings through local midnight to confirmed today, using current-model settled warm history with time slots and decaying recent pace. Base rewards are estimated separately from at least three complete covered days; otherwise future base rewards are explicitly excluded. The card follows the model filter but uses full today independently of the selected calendar range. Missing/stale coverage or an unsupported model history withholds a total. Hour-end earnings totals use the equivalent hourly color scale.

- Verify each boundary, local midnight and model/date filters. Confirm incomplete history never produces an apparently confirmed prediction.
- Independent Mac/phone layout, pause/refresh and real history checks remain not_run until observed.

## Qwen runtime verification

On a supported M5 Mac with a verified ready model, a downloaded capability-dependent model may show **Verify on switch**. The action names the selected target; choosing the offered verification action explicitly requests a manual attempt. BloomGauge checks Darkbloom network eligibility and warm readiness after startup. If verification fails, it attempts safe restoration of the previous ready model. This does not mark an unverified model eligible for automatic selection. Keep unsupported hardware, stale identity, missing files/template and insufficient-memory cases blocked. Verify Mac and authenticated-phone behavior only when deliberately testing your own provider; leave physical cases not_run until observed. No Terminal command or routine purge is required.

## Customer flow and privacy

Use **Review and report**, or **More → Help & feedback → Report a problem**. Description (up to 2,000 characters) and contact (up to 254) are optional and blank by default. **Review report** shows the exact payload; **Send to BloomGauge support** is a separate deliberate step. Opening, detecting, previewing, canceling and dismissing do not upload. Changing text requires a new review. Suggestions are deduplicated locally; dismiss snoozes prompts for 24 hours while manual reporting remains available.

The automatic summary excludes earnings, raw errors/stacks/logs, credentials, account/device/license/analytics identifiers, local paths and private URLs. Text you deliberately type in notes/contact is included as entered: review it and omit secrets or personal account details. Contact is optional and never filled in automatically.

The small automatic summary can contain app/provider versions, coarse OS/chip/memory, report category/context, readiness/failure/recovery and up to three fixed source-status/error categories. A random identifier is created for this report; it is not a stable device or analytics identifier. The ordinary full diagnostics export is not sent as the support report. If capture fails, unavailable/unknown values should be shown rather than invented readings. Deliberately supplied notes/contact are visible to the owner as plain text and are subject to the report retention policy.

Reporting works independently of usage sharing, optimizer access and phone/optimizer configuration. It enables no provider action, subscription, automatic follow-up or background retry. A fully closed/dead app or unreachable collector cannot send; use retry/support guidance. This feature is not a promise to capture every crash.

## Delivery, offline state and retry

A matching receipt confirms one report. An offline failure, timeout or lost receipt stays **unconfirmed**: it may already have arrived. Nothing retries automatically on reconnect/relaunch. **Retry same report** reuses the frozen ID, exact bytes and independent report credential while the review is valid. Matching retries produce one logical report; a conflicting payload/credential cannot overwrite it. Duplicate clicks must be serialized. A preview expires within 10 minutes and must then be reviewed again. A newly created report is a separate submission and is not promised to deduplicate a previous unconfirmed report.

Keep the report ID locally if you may contact support or request deletion. Never copy the review token or report authorization secret into feedback. No persistent background upload queue is intended. Late responses or report-system failures must not falsely claim success or recursively open new prompts.

## Customer and isolated client cases

| Result-template key | Expected observation | Initial result |
| --- | --- | --- |
| `reportManualAvailableWithoutDetectedIssue` | Help offers Report a problem even when there is no current incident. | **not_run** |
| `reportContextualSuggestionDoesNotUpload` | A contextual suggestion uses a fixed category/context; detection and opening send no hosted report. | **not_run** |
| `reportSustainedConnectionPromptThreshold` | A short polling interruption is not a repeated outage prompt; the sustained-failure threshold is at least 60 seconds in an isolated fixture. | **not_run** |
| `reportDedupAnd24HourDismiss` | Dismiss snoozes suggestions for 24 hours and local dedup prevents repeated prompts; manual reporting remains available. | **not_run** |
| `reportHostFailureDoesNotRecurse` | Failure of the reporting UI offers support fallback without generating recursive report prompts. | **not_run** |
| `reportOptionalTextBlankAndNotAutofilled` | Description/contact start blank, remain optional, and respect 2,000/254-character limits without autofilling contact. | **not_run** |
| `reportWorksWithoutUsageSharingConsent` | Preview/send remain available with usage sharing off and never change consent. | **not_run** |
| `reportExactPayloadReviewedBeforeSend` | Send is a separate explicit action after the exact small report payload is shown. | **not_run** |
| `reportEditingInvalidatesPreview` | Changing description/contact clears the old review; a new preview is required before sending. | **not_run** |
| `reportCloseBeforeSendDoesNotUpload` | Closing, canceling or dismissing before Send creates no hosted report. | **not_run** |
| `reportMinimalSummaryExcludesEarningsAndIdentifiers` | Automatically included fields contain only the allowlisted summary, not earnings, raw errors/stacks/logs, credentials, private paths/URLs or stable IDs. | **not_run** |
| `reportDiagnosticFailureUsesUnknownSummary` | A diagnostic-capture failure is labeled unavailable/unknown and does not invent readings or prevent optional review. | **not_run** |
| `reportExplicitSendPreservesProviderAndPlan` | One explicit send uploads only the reviewed report and changes no provider, optimizer plan, trial or settings. | **not_run** |
| `reportSuccessRequiresMatchingReceipt` | Sent is shown only after a successful service acknowledgment with the matching report ID; keep the ID for support. | **not_run** |
| `reportOfflineTimeoutStaysUnconfirmed` | Offline/lost receipt/timeout stays unconfirmed and explains that the report may already have arrived. | **not_run** |
| `reportNoAutomaticRetryOrPersistentQueue` | Reconnect, waiting, reopening or analytics opt-in does not trigger a queued/background upload. | **not_run** |
| `reportExplicitRetryKeepsFrozenIdAndPayload` | Retry same report uses the same frozen ID, contents and authorization; a matching retry creates one logical hosted report. | **not_run** |
| `reportDuplicateClicksSerializeSubmission` | Concurrent/repeated Send clicks do not create different report IDs or duplicate in-flight submissions. | **not_run** |
| `reportConflictingRetryCannotOverwrite` | A reused ID with changed payload or credential is rejected; test only against an isolated fixture service. | **not_run** |
| `reportExpiredPreviewRequiresNewReview` | After preview expiry, Send requires a newly reviewed report; a new report is not promised to deduplicate an earlier unconfirmed one. | **not_run** |
| `reportLocalAndPhoneActionGuards` | Existing authenticated local/private origin/action guards apply; unauthorized/cross-site requests cannot send. | **not_run** |
| `reportQuotaAndAvailabilityErrorsAreSafe` | Quota/unavailable/malformed responses are bounded, safely worded and never treated as successful delivery. | **not_run** |
| `reportUnreachableCollectorUsesSupportFallback` | An unreachable/closed collector shows retry/support guidance without claiming complete crash capture or confirmed delivery. | **not_run** |

Use disposable, isolated fixtures for forced timeouts, duplicate transport, expiration, unauthorized origins, schema conflicts and quota behavior. No real model switch/purge, clock change or live support upload is needed to manufacture these cases. Technical fixture evidence does not establish a physical phone/Mac pass.

## Owner-only inbox and service cases

These are for the authorized owner or an explicitly assigned reviewer using a disposable test service. Ordinary testers leave them not_run. The private inbox receives only voluntarily submitted reports; do not treat its count as all failures, affected Macs or installations. There is no public report retrieval and no automatic contact/reply action.

| Result-template key | Expected observation | Initial result |
| --- | --- | --- |
| `ownerReportInboxRequiresOwnerAuthorization` | Anonymous, forged-header and non-owner requests cannot read private reports or contacts. | **not_run** |
| `ownerReportInboxMatchesReceivedPayload` | The authorized inbox shows the submitted report and optional text accurately; public pages/responses do not reveal its body. | **not_run** |
| `ownerReportInboxPaginationAndTotal` | The owner inbox shows 20 reports per page with working next/previous navigation and labels the total as submitted reports, not all incidents or unique Macs. | **not_run** |
| `ownerReportTextIsPlainAndNonExecutable` | Description/contact render as plain text; markup-looking input does not execute or become automatic links/actions. | **not_run** |
| `ownerReportDeletionExplicitAndProtected` | An authorized explicit same-origin/action-protected deletion removes the selected report; GET never deletes it. | **not_run** |
| `ownerReportRetentionAndCaps` | Isolated fixtures verify 30-day retention/cleanup, 100-new/day quota and maximum 3,000 retained rows without sending test traffic to the live inbox. | **not_run** |
| `ownerReportsStaySeparateFromAnalytics` | Reports/contacts are not joined to analytics, license or device identity; no automatic Slack/email reply is sent. | **not_run** |

Contract limits: five new native submissions/hour; 100 new hosted reports/day; a maximum 3,000 retained records; 30-day retention with cleanup on submission/owner access; 20 reports per inbox page, next/previous pagination and total. Verify those bounds with seeded isolated data and a controlled test clock. Notes/contact must render only as text. Reads and deletes require owner authorization; deletion is an explicit protected action, never a GET. Do not flood or seed the live inbox, send real credentials or test someone else's account. Public hosting necessarily handles ordinary connection metadata; the support payload/database must not add stored IP/device identifiers or analytics joins.

## Retained app checks

The prior 109 baseline check keys remain in RESULT_TEMPLATE.json with fresh not_run values. Use the baseline guide below for setup, fixed local free optimizer access, updates, phone, saved diagnostics, history, fleet and earnings boundaries. These descriptions do not carry forward any test result. Natural expiry, independent hardware/phone, sleep/wake and version-specific update/rollback remain unverified until observed.

Before updating an older beta, let any model switch or warm-up finish. Beta5/6/7 need a manual current-version installation to gain the updater; beta9/10 first upgrade uses their old quit behavior. Beta11 and later retain optional checks and explicit download/install approval. Let the organizer confirm the actual release before installing this target.

Use the [support page](https://bloomgauge.io/support), the [BloomGauge Slack channel](https://darkbloom.slack.com/archives/C0C4HC8HZLN), or [email support](mailto:support@bloomgauge.io). Opening a contact sends nothing automatically. Read the [privacy notice](https://bloomgauge.io/privacy) for the organizer-confirmed release. Local diagnostic export, optional earnings and optional usage sharing remain separate choices.

## Baseline guide carried forward for 1.65.9 verification

# BloomGauge beta checklist

**1.36.20 beta24 · Apple Silicon · target macOS 14+**  
Use the first-session steps below to install and finish setup. Provider/model requirements can be higher; independent hardware and OS support are still being tested.

This guide is prepared for beta24; it does not certify signing, notarization or installation. Install only after the organizer confirms the release and its final installer checksum. Keep independent Mac, phone and other unobserved checks **not_run**.

Use **passed**, **failed**, **not_run** or **not_applicable** in RESULT_TEMPLATE.json. Explain failures and skipped cases without personal details. A blank or untested item is not a pass. Record exact macOS version/build from About This Mac; a marketing name alone is insufficient.



## Beta11 setup and update checks

Use an ordinary setup or operation you would perform anyway. For expired Darkbloom login, verify that setup asks for sign-in; an API/network gap should remain unconfirmed and retry. No raw error, token or private URL should be exposed. Confirm **Optimizer → Overview → Manual model controls** and **Optimizer → History** reach the intended controls and comparisons.

If a phone setup action naturally times out after 30 seconds, the UI should retain the last confirmed state, explain that the operation may still be finishing, and offer refreshed status. A new change stays unavailable until fresh operation status confirms completion, including after BloomGauge relaunch. Do not repeatedly press an uncertain action or run real Tailscale/provider commands to manufacture a failure. Late-response, pending-operation and relaunch fixtures are separate technical evidence; unobserved physical cases remain **not_run**.

Verify an approved update defers install/relaunch when a switch or warmup is active and gives a useful retry message. Do not start or interrupt paid work to create this test. Busy, unavailable, canceled or expired admission must leave provider and optimizer settings unchanged; retries occur by user choice after it is safe. Verify normal approved replacement/relaunch and preservation of preferences/history independently. Beta11 changes native updater/lifecycle behavior, so earlier beta8 evidence alone cannot mark these checks passed. The organizer's fresh isolated Sparkle exercise is separate from an independent customer-Mac update or rollback.

## Switching and recovery checks

Beta10 improves a reproduced race where new paid work or temporary capacity changes could make synthetic warmup report a failed switch. Verification keeps its original deadline and follows the new provider session; synthetic attempts are bounded. Paid serving work can verify readiness without a synthetic request. This is a tested fix, not proof of what caused a particular earlier tester failure.

For an intentional switch you would make anyway, record the requested model, time/timezone, BloomGauge version, Darkbloom version and whether paid work began. Check the last-switch timestamp and distinguish a retained failure from current readiness. A failure should describe the primary problem and any recovery result separately; it should not classify every failure as a memory or purge problem. Review optional diagnostics for safe switch-failure, cache and readiness details before saving or sharing.

Keep unobserved busy/capacity/deadline/stop/session-race checks **not_run**; engineering fixtures are separate evidence. Do not stop a productive provider, change the Mac clock, alter privileges or run purge just to manufacture a result. Purge admission and once-per-session/ten-minute limits are unchanged. A failed switch does not itself establish that a purge was required, permitted or executed. Explicitly stopped providers must remain stopped.

## First session: setup

| Check | Expected result |
|---|---|
| Browser download and install | The supplied signed/notarized DMG opens under normal macOS protections; drag to Applications and launch without developer tools. Record artifact version/checksum from the invitation and any installation error. |
| Account connection | Sign in through Darkbloom on this Mac. BloomGauge reports fresh confirmed earnings; “Login found” or a running provider alone is insufficient. Do not send credentials or use a support account. |
| Setup | On a new Mac setup opens with **Take a quick tour first.** (Skip for now or Start the tour; it also asks Simple or Full, and a new Mac starts on Simple), then the chooser (**Set up this Mac to earn** or **Watch my other Macs**), then one screen: **Agree and set up** (BloomGauge installs and signs in Darkbloom if needed), and the last step **Check your Mac from your phone.** (private link or Tailscale; Skip for now). If Darkbloom already runs, the screen shows **Open dashboard** and the Manager and Keep my model loaded lines start unticked. On a new install Manager on, Open at Login and Keep my model loaded start ticked, and so does **Send anonymous setup counts** on a new install (never on an updated Mac); untick any you don't want. Nothing is sent unless you leave it ticked and press a button to continue on the setup screen; More → Help & feedback turns the counts off later. Optional electricity price stays unknown when omitted. An update never shows setup again or changes these settings. |
| Free access | Reports, manual-control screens and optional private phone access remain available without usage sharing. More → About BloomGauge explains free optimizer access. Viewing controls must not issue a command. |
| Reports | Compare settled credits with the official account view and source timestamps. Keep inference credits, base rewards and forecasts distinct. Try short/long ranges and model filters; history gaps remain visible. |
| Diagnostics | More → Help & feedback → Review diagnostics. Earnings are excluded by default. Review View exact report, save to a chosen location, and verify canceling Save leaves the app usable. Share only if you choose. |

Never run personal and beta collectors against the same provider together. Beta history is separate; a new installation does not import another BloomGauge app's history.

## After setup: check reliability at your own pace

- Close the dashboard window and reopen from the menu bar. Collection continues while BloomGauge and the Mac remain running.
- Quit and reopen BloomGauge (Quit from its own menus asks first: choose Quit; Keep running leaves it open). Saved history, setup, tariff and the Manager's on/off remain. Quitting BloomGauge stops its collection/automation and leaves Darkbloom's existing provider state alone.
- Let your Mac sleep and wake normally. Record any gap; no collection during sleep is expected. After waking, wait for fresh source timestamps before calling it recovered.
- During an ordinary disconnection or wake-up, cached values must be marked stale/reconnecting or unavailable. They must not appear as newly confirmed money. Record an unobserved outage as not_run; do not interrupt earning work solely to create one.
- Open at Login (ticked at setup unless you untick it): verify on a normal later login. Record not_run if no login occurred.

If you see an unexpected model command, account mix-up, exposed credentials or lost history, pause automation and DM the person who sent your BloomGauge beta invitation before continuing.

## Optional usage sharing

Sharing starts **off**. It requires an explicit choice on this Mac and can be changed later in **More → About BloomGauge**. Declining or turning it off does not reduce any BloomGauge feature. Read the [usage privacy notice](https://bloomgauge.io/privacy) before choosing.

If you opt in, BloomGauge sends a separate random analytics ID, UTC day, app and macOS versions, chip family, memory band, setup status and daily dashboard, phone and optimizer activity flags. Older versions may include historical access flags. These are not purchases or a count of all users. Reports update at most every six hours apart from consent and relevant setup changes.

After deletion, the service keeps a one-way deletion receipt for 30 days to reject a delayed upload. The receipt contains no raw analytics ID, credential or usage report. New consent creates a new analytics identity. See the privacy notice for details.

The analytics ID is separate from the installation ID. Keep identifiers and credentials out of feedback. Reports exclude earnings, raw logs, private links and account details.

| Check | Expected result |
|---|---|
| Consent and access | Sharing is off on a new install. No upload occurs before explicit Mac consent; declining preserves BloomGauge features and phone access. |
| Allowed fields and identities | Reports contain only the coarse fields above. Analytics identity is separate from licensing; do not share either identifier or the write/delete credential as evidence. |
| Actual use | Closing the dashboard while BloomGauge continues running must not count a new dashboard opening. Daily flags persist across restart and repeated updates do not create more installations. |
| Disable and delete | Turning sharing off stops new uploads immediately and requests deletion of that analytics ID's hosted records. Completion is shown only after the server confirms deletion. |
| Offline deletion and retry | If offline, the app shows deletion pending and keeps only what is needed to retry deletion, with no new measurements queued. Reconnect and retry from the usage controls; pending clears only after success. An upload already in progress must settle before deletion so it cannot restore deleted records. |
| Service failure | A usage-service failure does not stop BloomGauge’s local reports, the provider or optimizer. Do not interrupt earning work just to manufacture a failure. |

If BloomGauge says it could not save your opt-out, sharing has stopped only for that running session. Keep BloomGauge open and retry before quitting; do not assume the choice will survive a restart until it is saved.

Payload, timing and in-flight checks need an observed result or reviewed technical evidence; reading this guide is not a pass. Leave them **not_run** if you cannot verify them. Never put network authorization headers or identifiers in feedback.

## Free optimizer access

BloomGauge, including the optimizer, is free while we evaluate whether it improves earnings over Darkbloom alone. Optimizer access has no scheduled expiration. Updating never turns automation on or resumes an explicitly paused plan. Choose Optimizer on separately when ready. Existing settings, history, access records and privacy choices are preserved.

- Verify new, previously expired and existing installations offer optimizer access without activation.
- Verify Mac and authenticated phone controls retain the same access, with private setup still on the Mac.
- Keep Manual/paused mode unchanged through update and reopen. Do not start a real model just for QA.
- Verify optional analytics remains independent. Historical access records must remain unchanged.
- Test malformed records and clock changes only in disposable technical fixtures, never on your real account.

## Optional phone and multiple Macs

Use **More → Phone access** on the Mac. Sign in to your own Tailscale account on both Mac and phone, connect both, then choose **Enable phone access** and scan the private QR code. Use a Tailscale plan appropriate for your use. Keep the Mac awake and online.

On a real phone, check navigation, charts, background/return, Wi-Fi/cellular changes and diagnostics save/share. Record phone OS/browser and Safari/Home Screen results separately. Do not share the private link or QR code.

For **My Macs**, start with two independently installed betas under the same Tailscale owner before extending to five. Add the second Mac using its Phone access address; keep that address out of your result file. Compare device-attributed inference totals and offline/partial coverage with each Mac. Shared account balances and base rewards must not be counted twice.

Fleet reporting is combined; each Mac's optimizer remains independent. Open a named Mac's own dashboard for its controls. There are no pooled controls or managed cloud access. A combined phone view needs its host Mac online. Do not delete real history to test changed device identity.

## Updates, results and leaving

Beta5/6/7 updates to the current release require a manual installation. Beta11 retains the optional update checks described below; every installation still requires your approval. Keep a backup of the app and its beta data before updating. Do not downgrade or delete history without the organizer's compatible rollback instructions. An isolated update test does not certify arbitrary versions or rollback.

DM your inviter with the reviewed result file and reproducible steps. Diagnostics, earnings and optional usage sharing are separate choices. Exclude names, serial numbers, account/installation/analytics IDs, credentials, private URLs, raw databases and full logs.

Optional earnings comparisons use EARNINGS_TEMPLATE.csv and agreed same-Mac baseline/optimizer periods. Count intended clock hours, including idle/switching/recovery; separate base rewards, electricity and missing coverage. No earnings or improvement is guaranteed.

To leave, turn off optional usage sharing first if enabled. If deletion is pending, keep or reopen BloomGauge with internet access and retry until completion; removing the app while pending prevents it from completing that retry. Then pause automation, turn off Phone access and Open at Login if enabled, quit and remove the beta app. Removing the app preserves its history. Any optional cache-recovery authorization has a separate removal procedure; DM your inviter for help.

## Optional suggestions after a couple of hours

After setup and about two accumulated hours of fresh, connected monitoring, a compact card below the live Pulse may introduce private phone access and the optimizer. Healthy readings with zero earnings still count. Time with BloomGauge closed, asleep, in setup preview or unable to read fresh provider/earnings data does not count. The card waits quietly during connection errors.

**Set up phone access** opens Mac setup; **Review optimizer setup** opens optimizer controls. Neither starts automation. Account and phone setup stay on the Mac.

Each suggestion has **Later · 24 hours** and **Don’t show again**. These choices and the measured monitoring time are stored locally on this Mac, survive relaunches and app updates, and do not depend on optional usage sharing. The phone suggestion stops once phone access has been configured or used. The optimizer suggestion stops once an optimizer plan has been started, including a subsequently paused plan. Opening a setup screen snoozes its suggestion; it is not treated as enabling the feature. No analytics fields, notification permission prompt or Slack message is added by discovery.

For independent checks, confirm an incomplete or stale setup stays quiet, normal use eventually reveals the card, both direct actions open the intended screen without changing the model, and “Don’t show again”/snooze choices survive closing and reopening BloomGauge. Leave checks not_run until actually observed; never change the system clock to simulate elapsed time .


## Updates and help

Before updating an older beta, let any model switch or warm-up finish. The installation guard is part of beta11. Beta9/10 use their previous quit behavior for the first update to beta11; the new guard protects later installations after beta11 is running.

Beta5/6/7 need one manual current-version installation; beta9/10 already have optional checks. Update settings are on the setup screen, in **More → Help & feedback** and in the BloomGauge menu. Help shows the installed version, check status and **Check for updates**. Existing preferences must be preserved, and viewing the screen must not enable checks. Opted-in checks run about every six hours while BloomGauge is running. Declining leaves manual checks available; the native menu remains usable. Every download/install/relaunch still requires approval. Phone/browser Help directs you to the Mac. Usage-sharing consent remains separate.

Check the permission-declined, permission-accepted, **Skip This Version**, **Remind Me Later**, cancel, and network-failure states. Verify an approved signed update preserves setup, local history, historical access records, usage-sharing choice and discovery dismissals. Quit/update must save BloomGauge state and leave the provider running. Keep these independent checks `not_run` until observed. Local isolated tests do not establish an independent downloaded update or rollback.

Updates use the separate HTTPS appcast at https://bloomformac.com/updates/beta.xml and signed versioned installers. No account/license/analytics identifier or system profile is added. Preview launches make no update checks or permission prompts. Update checks and optional usage sharing have independent settings.

**Help → Help & Feedback…** in the Mac menu and **More → Help & feedback** on Mac/phone offer the support page, **Join the BloomGauge Slack channel** and **Email support**. Open a contact without preparing diagnostics; verify nothing is sent automatically. Diagnostics remain optional, previewed, and saved/shared only by your action.

MANUAL MODEL CONTROLS
Open Optimizer > Overview and expand the manual model controls. Choose a downloaded available model, then Start if stopped or Switch to change models. Stop Darkbloom asks for confirmation, interrupts requests and pauses automatic switching. Manual controls work on the Mac and authenticated phone; unavailable selections explain why. Manual model actions pause automation. A queued manual change waits for 12 seconds idle, then can interrupt active requests after five minutes if still busy.
Pre-warming setup is part of the selected-model action on the Mac: use Prepare for the current running model, or Start or Switch for your selected model. This adds an authenticated loopback endpoint alongside the coordinator; there is no separate Enable pre-warming button or Controller tab. Endpoint configuration stays Mac-only; once prepared, model controls work from your authenticated phone. No Terminal window needs to remain open. Follow any authentication/bind or readiness message in Model & service details, or open Help & feedback. Do not use --local, which runs without the coordinator. Routine switches do not require a cache purge.
Standard Mac shortcuts: Command-H hides BloomGauge; Command-W closes its window while monitoring continues. Reopen from the Dock or menu bar. Command-V pastes into text fields.

OPTIONAL USAGE INVITATION (beta24)

After setup has been complete for ten minutes, BloomGauge may show one small invitation on the Mac's Pulse page. It asks to share limited setup/feature reports; nothing is enabled by displaying it. Share optional usage is affirmative consent. No thanks stays local. A saved prior opt-out, active sharing or deletion suppresses the invitation. The invitation is recorded locally before display, so relaunches/updates do not repeat it. Manage the choice any time in More → About BloomGauge. Phone users and setup previews do not receive the invitation. Features and trial access are identical either way.

Independent checks: decline/relaunch stays quiet; prior opt-out stays quiet; no report before consent; explicit consent reports only disclosed fields; phone cannot offer or accept; a failed local save does not display the invitation. Record actual observations, not assumptions.

Resume after an outside pause or model change

Open Optimizer → Overview to review the current model and settings, then choose Optimizer on when ready. On may start a stopped provider once and waits for verified readiness before following the saved plan. Use Manual to choose and start a model yourself; this keeps automatic switching off. Settings lets you review the model pool and strategy without resetting history. These controls work on the Mac and an authenticated private phone connection; initial pre-warming setup stays Mac-only.

## Three-plus-model reporting regression

On an independent Mac already serving three or more models, update BloomGauge without changing Darkbloom. With every selected model warm and current traffic, confirm the earnings and traffic pulses appear after fresh matching/output and enough covered time. Darkbloom Monitor is not required. Confirm a Managed by Darkbloom label and the separate solo/pair optimization limitation. Compare confirmed model-specific credits with the account ledger; do not equate account-wide income with a single fleet Mac. Stale, stopped or partially cold runs must show a paused/unknown pace. Do not change a productive setup just for this check. Record actual observations; fixture tests do not fill this result.


## Beta24 reporting-delivery checks

Use an approved isolated fixture or an explicitly agreed customer report; do not insert synthetic reports into the production owner inbox for release QA. Leave these independent outcomes not_run until observed. The release technical checks use invalid, non-storing requests and cannot prove an actual customer's submission.

- Review a new report, confirm Send, and verify the matching report ID in the authorized inbox.
- Confirm that an earlier failed or expired preview is not silently uploaded after updating; the user reviews and sends again.
- With optional usage consent enabled, verify delivery independently of problem reports.
- Verify opt-out/deletion confirmation without changing consent or uploading measurements after opt-out.

## Beta27 independent status and navigation checks

Verify one status disclosure at desktop and narrow phone widths, neutral paused/background state, prompt attention for old earnings or clock mismatch, and focus recovery. Brief interruptions may retain already-confirmed Pulse data only within the unchanged freshness bound. Verify public website/setup/support/changelog links and current Prepare/Start/Switch guidance. Do not issue model commands solely for UI QA. These checks remain not_run until observed; no upstream recovery or income benefit is implied.
