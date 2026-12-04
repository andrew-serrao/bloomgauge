import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  darkbloomEarningsDown,
  earningsNoticeText,
  earningsReportable,
  setupEarningsText,
} from './earnings-feed.ts';

const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8');
// The collector's own words (native/collector.py earnings_loop).
const http503 = 'Darkbloom returned HTTP 503; retrying automatically.';
const noReply = 'Could not reach Darkbloom; retrying automatically.';

test('earnings failing on Darkbloom’s side are never a BloomGauge report', () => {
  // Oct 7 03:23 UTC: five Macs reported one Darkbloom outage within a second.
  for (const status of ['stale', 'error'])
    assert.equal(
      earningsReportable({ status, error: http503, darkbloomSide: true }),
      false,
    );
});

test('other stale or failing earnings still report as before', () => {
  for (const darkbloomSide of [false, undefined, null, 'yes', 1])
    for (const status of ['stale', 'error'])
      assert.equal(
        earningsReportable({ status, error: noReply, darkbloomSide }),
        true,
        `${status} ${String(darkbloomSide)}`,
      );
  for (const status of ['ok', 'missing', 'connecting', 'partial'])
    assert.equal(earningsReportable({ status, error: null }), false);
});

test('the notice says plainly when it is Darkbloom’s side', () => {
  assert.equal(
    earningsNoticeText({
      status: 'stale',
      error: http503,
      darkbloomSide: true,
    }),
    darkbloomEarningsDown,
  );
  assert.match(darkbloomEarningsDown, /Not your Mac, not BloomGauge/);
  // Plain words: no Terminal command, no "optimizer".
  assert.doesNotMatch(
    darkbloomEarningsDown,
    /darkbloom [a-z]|terminal|optimizer/i,
  );
  // Anything else keeps the Mac app's own words.
  assert.equal(
    earningsNoticeText({
      status: 'stale',
      error: noReply,
      darkbloomSide: false,
    }),
    noReply,
  );
  assert.equal(
    earningsNoticeText({ status: 'stale', error: noReply }),
    noReply,
  );
});

test('Overview uses them for its report condition and its notice', () => {
  const page = read('../app/page.tsx');
  assert.match(
    page,
    /observeSupportCondition\(\s*'connection',\s*'earnings',\s*earningsReportable\(d\.earnings\),\s*\)/,
  );
  assert.doesNotMatch(
    page,
    /\['stale', 'error'\]\.includes\(d\.earnings\.status\)/,
  );
  assert.match(page, /Earnings: \{earningsNoticeText\(e\)\}/);
  // A change of words or side reaches the notice even while status and revision hold.
  assert.match(
    page,
    /previous\.earnings\.error === d\.earnings\.error &&\s*previous\.earnings\.darkbloomSide === d\.earnings\.darkbloomSide/,
  );
});

test('the setup screen says Darkbloom’s side in the same words', () => {
  // native/setup.py's own stale line, which blames the internet connection.
  const stale =
    'The last earnings reading is out of date. BloomGauge is reconnecting automatically; check your internet connection if this continues.';
  assert.equal(
    setupEarningsText({ detail: stale, darkbloomSide: true }),
    darkbloomEarningsDown,
  );
  for (const darkbloomSide of [false, undefined, 'yes'])
    assert.equal(setupEarningsText({ detail: stale, darkbloomSide }), stale);
  assert.equal(setupEarningsText(undefined), '');
  const setup = read('../components/dashboard/first-launch.tsx');
  assert.match(
    setup,
    /title="Confirmed earnings"\s*detail=\{\s*setupEarningsText\(data\.earningsConnection\) \|\|/,
  );
});
