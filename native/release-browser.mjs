// Browser checks against an isolated --setup-preview collector only.
import fs from 'node:fs';
import path from 'node:path';
import assert from 'node:assert/strict';
import { pathToFileURL } from 'node:url';
import { freeAccessBrowserCases } from './free-access-browser-cases.mjs';
const options = Object.fromEntries(
  process.argv
    .slice(2)
    .reduce(
      (a, v, i, all) =>
        i % 2 ? a : [...a, [v.replace(/^--/, ''), all[i + 1]]],
      [],
    ),
);
const { chromium, webkit } = await import(
  pathToFileURL(options.playwright).href
);
const out = options.output;
fs.mkdirSync(out, { recursive: true });
const results = [];
const url = new URL(options.url);
assert.equal(url.hostname, '127.0.0.1');
assert.notEqual(url.port, '8765');
assert.notEqual(url.port, '8766');
for (const engine of ['chromium', 'webkit']) {
  const browser = await (engine === 'chromium'
    ? chromium.launch({
        ...(options.chromium ? { executablePath: options.chromium } : {}),
        headless: true,
      })
    : webkit.launch({ headless: true }));
  try {
    for (const width of [1280, 390, 320]) {
      const context = await browser.newContext({
        viewport: { width, height: 900 },
        acceptDownloads: true,
      });
      const page = await context.newPage();
      const errors = [];
      // WebKit reports the browser's ResizeObserver loop notice as a page error. It is no
      // exception and raises no problem report (support-reporting.tsx), so it isn't counted.
      page.on('pageerror', (e) => {
        if (!e.message.startsWith('ResizeObserver loop'))
          errors.push(e.message + (e.stack ? '\n' + e.stack : ''));
      });
      const row = { engine, width, passed: false, checks: [] };
      results.push(row);
      try {
        // Every viewport exercises the tour. Actual persisted completion is checked separately by the runner.
        await page.route('**/api/setup', async (route) => {
          if (route.request().method() === 'GET') {
            const response = await route.fetch();
            await route.fulfill({
              json: { ...(await response.json()), completed: false },
            });
          } else await route.continue();
        });
        await page.goto(url.href + '?screen=overview');
        // Setup picks a flow for this Mac (beta 54): an installed Darkbloom gets the one-button
        // existing-provider screen; otherwise the chooser, then the new-provider screen. Each
        // flow's screen carries the agreement line with the privacy link.
        const existing = page.getByRole('heading', {
          name: 'Darkbloom is on this Mac',
        });
        const chooser = page.getByRole('heading', { name: 'Welcome to BloomGauge' });
        const newProvider = page.getByRole('heading', {
          name: 'Get this Mac earning.',
        });
        // 1.61.2: a new Mac's setup opens on the recommended tour step; the setup flows follow Skip.
        const tourStep = page.getByRole('heading', { name: 'Take a quick tour first.' });
        await tourStep.or(existing).or(chooser).or(newProvider).first().waitFor();
        if (await tourStep.isVisible()) {
          await page.getByRole('button', { name: 'Skip for now' }).click();
          row.checks.push('setup tour step skippable');
        }
        await existing.or(chooser).or(newProvider).first().waitFor();
        if (await chooser.isVisible()) {
          await page
            .getByRole('button', { name: /^Set up this Mac to earn/ })
            .click();
          await newProvider.waitFor();
        }
        assert.equal(
          await page
            .getByRole('link', { name: 'Privacy notice ↗', exact: true })
            .getAttribute('href'),
          'https://bloomgauge.io/privacy',
        );
        if (await existing.isVisible()) {
          // Existing provider: one press, nothing in Darkbloom changes.
          await page.getByRole('button', { name: 'Open dashboard' }).click();
        } else {
          // "Agree and set up" on a Mac BloomGauge would set Darkbloom up (macOS 27+, 48 GB+).
          // Below macOS 27 (this preview reads the real Mac's facts) Software Update is the main
          // button; "Set up on macOS 26 anyway" shows its line and then "Agree and open
          // dashboard" agrees. The preview changes nothing either way.
          const anyway = page.getByRole('button', {
            name: /^Set up on (macOS \d+|this macOS) anyway$/,
          });
          if (await anyway.isVisible()) await anyway.click();
          await page
            .getByRole('button', {
              name: /^Agree and (open dashboard|set up)$/,
            })
            .click();
        }
        // 1.62: the last setup step offers the phone ways (the preview turns nothing on): Skip.
        const phoneStep = page.getByRole('heading', {
          name: 'Check your Mac from your phone.',
        });
        const dashboard = page.locator('main.dashboard');
        await phoneStep.or(dashboard).first().waitFor();
        if (await phoneStep.isVisible()) {
          await page.getByRole('button', { name: 'Skip for now' }).click();
          row.checks.push('setup phone step skippable');
        }
        await dashboard.waitFor();
        row.checks.push('first-launch rendering and explicit completion');
        await page
          .getByRole('navigation', { name: 'Main navigation' })
          .getByRole('button', { name: 'More', exact: true })
          .click();
        // A page error raises a problem-report prompt at any moment; one covered Help in the
        // beta 50 check (WebKit, 320 px). Raise it so every run has one.
        await page.locator('.navigation-hub').waitFor();
        await page.evaluate(() =>
          window.dispatchEvent(
            new CustomEvent('bloom-support-issue', {
              detail: { category: 'ui', context: 'overview' },
            }),
          ),
        );
        const prompt = page.getByRole('status', {
          name: 'Send a problem report',
        });
        await prompt.waitFor();
        if (width <= 680)
          // Phones: the page ends above the prompt, so no control can sit under it.
          assert.equal(
            await page.evaluate(
              () =>
                document.querySelector('main.dashboard').getBoundingClientRect()
                  .bottom >
                document
                  .querySelector('.support-report-prompt')
                  .getBoundingClientRect().top,
            ),
            false,
          );
        // More › Help (beta 56): Help & feedback's actions, Troubleshooting (its last row is the
        // diagnostics report), the Guide, About (website links, Email support). The automatic
        // problem-report switch moved to More › Settings › Privacy; Stay in touch is gone.
        await page
          .locator('.navigation-hub')
          .getByRole('button', { name: /^Help / })
          .click();
        await prompt
          .getByRole('button', { name: 'Not now', exact: true })
          .click();
        row.checks.push('a problem-report prompt covers no control');
        const actions = page.getByRole('region', { name: 'Help & feedback' });
        await actions
          .getByRole('button', { name: 'Report a problem', exact: true })
          .waitFor();
        assert.deepEqual(
          await page.evaluate(() =>
            [
              ...document.querySelectorAll(
                '#feedback, #troubleshooting, #guide, #about',
              ),
            ].map((section) => section.id),
          ),
          ['feedback', 'troubleshooting', 'guide', 'about'],
        );
        row.checks.push(
          'support reachable through normal navigation: Help & feedback, Troubleshooting, Guide, About',
        );
        const panel = page.locator('.support-panel');
        const links = page
          .getByRole('navigation', { name: 'BloomGauge website links' })
          .filter({ visible: true });
        assert.equal(
          await links
            .getByRole('link', { name: 'Support website', exact: true })
            .getAttribute('href'),
          'https://bloomgauge.io/support',
        );
        assert.equal(
          await links
            .getByRole('link', { name: 'Email support', exact: true })
            .getAttribute('href'),
          'mailto:support@bloomgauge.io',
        );
        assert.equal(
          await panel.getByLabel('Diagnostics JSON preview').count(),
          0,
        );
        row.checks.push(
          'help and exact contact routes available without preparing or uploading diagnostics',
        );
        // The report is Troubleshooting's last row, closed until opened.
        await panel
          .getByText('Prepare a diagnostics report', { exact: true })
          .click();
        await panel
          .getByRole('button', { name: 'Review diagnostics', exact: true })
          .click();
        await panel
          .getByRole('heading', { name: 'Ready for your review' })
          .waitFor();
        await panel.getByText('View exact report', { exact: true }).click();
        const content = await panel
          .getByLabel('Diagnostics JSON preview')
          .textContent();
        const report = JSON.parse(content);
        assert.equal(report.privacy.earningsIncluded, false);
        assert.equal('earnings' in report, false);
        const pending = page.waitForEvent('download');
        await panel
          .getByRole('button', { name: 'Save report', exact: true })
          .click();
        const download = await pending;
        const file = path.join(out, `diagnostics-${engine}-${width}.json`);
        await download.saveAs(file);
        assert.equal(fs.readFileSync(file, 'utf8'), content);
        row.checks.push('exact preview/download parity; earnings excluded');
        await panel
          .getByRole('checkbox', {
            name: /^Include recorded inference earnings/,
          })
          .check();
        assert.equal(
          await panel
            .getByRole('button', { name: 'Save report', exact: true })
            .count(),
          0,
        );
        await panel
          .getByRole('button', { name: 'Review diagnostics', exact: true })
          .click();
        await panel
          .getByRole('heading', { name: 'Ready for your review' })
          .waitFor();
        const included = JSON.parse(
          await panel.getByLabel('Diagnostics JSON preview').textContent(),
        );
        assert.equal(included.privacy.earningsIncluded, true);
        row.checks.push('changing inclusion invalidates prior preview');
        await page.screenshot({
          path: path.join(out, `support-${engine}-${width}.png`),
          fullPage: true,
        });
        assert.equal(
          await page.evaluate(
            () => document.documentElement.scrollWidth > innerWidth,
          ),
          false,
        );
        row.checks.push('no horizontal overflow');
        await page.route('**/api/diagnostics/preview', async (route) =>
          route.fulfill({ json: { ...included, generatedAt: null } }),
        );
        await panel
          .getByRole('button', { name: 'Refresh preview', exact: true })
          .click();
        await panel
          .getByRole('alert')
          .filter({ hasText: 'format was not recognized' })
          .waitFor();
        assert.equal(
          await panel
            .getByRole('button', { name: 'Save report', exact: true })
            .count(),
          0,
        );
        await page.unroute('**/api/diagnostics/preview');
        row.checks.push(
          'malformed report rejected without stale download or render failure',
        );
        // A disconnected report request must not retain a stale downloadable report.
        await page.route('**/api/diagnostics/preview', (route) =>
          route.abort('internetdisconnected'),
        );
        await panel
          .getByRole('button', { name: 'Review diagnostics', exact: true })
          .click();
        await panel.getByRole('alert').waitFor();
        assert.equal(
          await panel
            .getByRole('button', { name: 'Save report', exact: true })
            .count(),
          0,
        );
        await page.unroute('**/api/diagnostics/preview');
        await panel
          .getByRole('button', { name: 'Review diagnostics', exact: true })
          .click();
        await panel
          .getByRole('heading', { name: 'Ready for your review' })
          .waitFor();
        row.checks.push('connection failure and successful retry');
        // Exercise the native bridge payload and cancellation feedback in WebKit/Chromium.
        await page.evaluate(() => {
          window.__savedDiagnostics = null;
          window.webkit = {
            messageHandlers: {
              bloomDiagnostics: {
                postMessage(value) {
                  window.__savedDiagnostics = value;
                },
              },
            },
          };
        });
        await panel
          .getByRole('button', { name: 'Save report', exact: true })
          .click();
        const native = await page.evaluate(() => window.__savedDiagnostics);
        assert.equal(native.action, 'save');
        assert.equal(
          native.content,
          await panel.getByLabel('Diagnostics JSON preview').textContent(),
        );
        await page.evaluate(
          (id) =>
            window.dispatchEvent(
              new CustomEvent('bloom-diagnostics-saved', {
                detail: { requestId: id, status: 'cancelled' },
              }),
            ),
          native.requestId,
        );
        await panel
          .getByRole('status')
          .filter({ hasText: 'Save cancelled' })
          .waitFor();
        row.checks.push(
          'native bridge exact payload and cancel feedback (simulated bridge)',
        );
        // Help keeps no data switch and no Stay in touch; its note names Privacy,
        // where automatic problem reports are off by default.
        const help = page.locator('#feedback, #troubleshooting, #guide, #about');
        assert.equal(
          await help
            .getByRole('checkbox', { name: /^Send problem reports/ })
            .count(),
          0,
        );
        assert.equal(
          await help.getByRole('switch', { name: /^Send problem reports/ }).count(),
          0,
        );
        assert.equal(await help.getByText(/Stay in touch/i).count(), 0);
        // Privacy sits on More › Settings; Help has no link to it any more (1.62 redesign).
        // The More tab keeps the screen it is on (Help), so go back to the hub first.
        await page
          .getByRole('navigation', { name: 'More sections' })
          .getByRole('button', { name: '← More', exact: true })
          .click();
        await page
          .locator('.navigation-hub')
          .getByRole('button', { name: /^Settings / })
          .click();
        const privacy = page.locator('section#privacy');
        await privacy.getByRole('heading', { level: 2 }).waitFor();
        const autoSend = privacy.getByRole('switch', {
          name: /^Send problem reports automatically/,
        });
        // Wait for the saved value (the switch is disabled until it is read).
        await autoSend.and(page.locator(':enabled')).waitFor();
        assert.equal(await autoSend.isChecked(), false);
        row.checks.push(
          'automatic problem reports off by default (More › Settings › Privacy)',
        );
        // Settings polls /api/network/news (its Notifications row). Let that settle before the
        // next page load cancels it: WebKit logs a fetch cut off by navigation as "Fetch API
        // cannot load ... due to access control checks", which the pageerror check below counts,
        // and which the app handles (every caller catches). Timing made it fail one width per run.
        await page.waitForLoadState('networkidle').catch(() => {});
        row.checks.push(
          ...(await freeAccessBrowserCases(page, url, out, engine, width)),
        );
        assert.deepEqual(errors, []);
        row.checks.push('no page exceptions');
        row.passed = true;
      } catch (error) {
        row.error = String(error.stack || error);
        await page
          .screenshot({
            path: path.join(out, `failure-${engine}-${width}.png`),
            fullPage: true,
          })
          .catch(() => {});
      } finally {
        await context.close();
      }
    }
  } finally {
    await browser.close();
  }
}
const result = {
  passed: results.every((r) => r.passed),
  results,
  physicalPhoneTested: false,
  nativeSavePanelTested: false,
};
fs.writeFileSync(
  path.join(out, 'browser-results.json'),
  JSON.stringify(result, null, 2) + '\n',
);
console.log(
  JSON.stringify({
    passed: result.passed,
    cases: results.length,
    failed: results
      .filter((r) => !r.passed)
      .map((r) => ({ engine: r.engine, width: r.width, error: r.error })),
  }),
);
if (!result.passed) process.exitCode = 1;
