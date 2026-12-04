import test from 'node:test';
import assert from 'node:assert/strict';
import fs, { readFileSync } from 'node:fs';
import {
  bloomgaugeChannelUrl,
  darkbloomSlackInviteUrl,
  setupCommunityCopy,
} from './community.ts';
import { slackUrl } from './whats-changed.ts';

const source = (path) =>
  readFileSync(new URL(`../components/dashboard/${path}`, import.meta.url), 'utf8');

test('the Slack invite and #bloomgauge are Darkbloom’s own links', () => {
  assert.match(darkbloomSlackInviteUrl, /^https:\/\/join\.slack\.com\/t\/darkbloom\/shared_invite\/zt-[A-Za-z0-9-]+$/);
  assert.equal(bloomgaugeChannelUrl, 'https://darkbloom.slack.com/archives/C0C4HC8HZLN');
  assert.equal(slackUrl, bloomgaugeChannelUrl);
  // The Mac app opens only allowlisted links (App.swift isBloomHelpLink): both are there.
  const app = readFileSync(new URL('../native/App.swift', import.meta.url), 'utf8');
  assert.ok(app.includes(new URL(darkbloomSlackInviteUrl).pathname));
  assert.ok(app.includes(new URL(bloomgaugeChannelUrl).pathname));
});

test('setup offers both: the invite first (the channel opens only for members)', () => {
  const setup = source('first-launch.tsx');
  const invite = setup.indexOf('href={darkbloomSlackInviteUrl}');
  const channel = setup.indexOf('href={bloomgaugeChannelUrl}');
  assert.ok(invite > 0 && channel > invite);
  const line = Object.values(setupCommunityCopy).join(' ');
  assert.match(line, /Darkbloom Slack ↗ \(free\)\. BloomGauge help and release news are in #bloomgauge ↗/);
  assert.doesNotMatch(line, /Bloomkeeper|Terminal|\$/);
  // Help's actions have the invite next to the channel too (beta 56: Ask in Slack). The Stay
  // in touch box that also had them is gone (Andrew, Oct 6).
  assert.equal(
    fs.existsSync(new URL('../components/dashboard/contact-opt-in.tsx', import.meta.url)),
    false,
  );
  for (const file of ['help-screen.tsx']) {
    const text = source(file);
    assert.match(text, /href=\{darkbloomSlackInviteUrl\}/, file);
    assert.match(text, /href=\{bloomgaugeChannelUrl\}/, file);
    assert.doesNotMatch(text, /darkbloom\.slack\.com\/archives/, file);
  }
});
