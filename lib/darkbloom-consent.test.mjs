import test from 'node:test';
import assert from 'node:assert/strict';
import {
  about,
  agreeAndSetUp,
  agreeRequest,
  chosenModel,
  consentBlocker,
  consentDetails,
  consentLines,
  consentTiming,
  darkbloomAddress,
  installNote,
  postSetup,
  readConsent,
  setsUpDarkbloom,
} from './darkbloom-consent.ts';

const HASH = 'a'.repeat(64);
// GET /api/darkbloom-setup/consent for a new Mac (darkbloom_setup.consent_view).
const raw = () => ({
  mode: 'full',
  needs: { install: true, signin: true, download: true, start: true },
  release: {
    version: '0.9.12',
    url: 'https://releases.darkbloom.dev/darkbloom-0.9.12.tar.gz',
    bundleHash: HASH,
    binaryHash: 'b'.repeat(64),
    metallibHash: 'c'.repeat(64),
    team: 'SLDQ2GJ6TL',
    identifier: 'io.darkbloom.provider',
    requirement: 'anchor apple generic …',
    source: 'api.darkbloom.dev',
  },
  releaseError: null,
  models: [
    {
      id: 'gemma-4-26b-qat-4bit',
      name: 'Gemma 4 26B',
      sizeGB: 15.6,
      totalBytes: 15_640_000_000,
      minRamGB: 36,
      status: 'active',
      usdPerHour: 0.1,
      evidenceDays: 13,
      downloaded: false,
      recommended: true,
    },
    {
      id: 'gpt-oss-20b',
      name: 'GPT-OSS 20B',
      sizeGB: 12.1,
      totalBytes: 12_100_000_000,
      minRamGB: 24,
      status: 'active',
      usdPerHour: null,
      evidenceDays: 0,
      downloaded: false,
      recommended: false,
    },
  ],
  model: 'gemma-4-26b-qat-4bit',
  catalogError: null,
  termsUrl: 'https://darkbloom.dev/terms.html',
  installPath: '~/.darkbloom',
  adminPassword: false,
  choices: {
    openAtLogin: true,
    manager: true,
    keepLoaded: true,
    notifications: true,
  },
  available: { manager: true, keepLoaded: true },
  estimates: {
    install: 120,
    signin: 60,
    download: 1251,
    start: 90,
    approval: 300,
    totalSeconds: 1761,
    attendedSeconds: 120,
    rateBytesPerSecond: 12_500_000,
  },
  requirements: {
    blocker: null,
    disk: { ok: true, freeGB: 200, needGB: 20.6 },
  },
});

test('the consent is read only when its shape is right', () => {
  const consent = readConsent(raw());
  assert.equal(consent.mode, 'full');
  assert.equal(consent.release.version, '0.9.12');
  assert.equal(consent.release.team, 'SLDQ2GJ6TL');
  assert.equal(consent.models.length, 2);
  assert.equal(consent.model, 'gemma-4-26b-qat-4bit');
  for (const bad of [
    null,
    [],
    { ...raw(), mode: 'hack' },
    { ...raw(), needs: null },
    { ...raw(), models: 'x' },
  ])
    assert.equal(readConsent(bad), null);
  // A release that isn't https, or a hash that isn't SHA-256, isn't offered.
  assert.equal(
    readConsent({ ...raw(), release: { ...raw().release, url: 'http://x/y' } })
      .release,
    null,
  );
  assert.equal(
    readConsent({ ...raw(), release: { ...raw().release, bundleHash: 'zz' } })
      .release,
    null,
  );
  // Rows that aren't safe are dropped, and the default must be one of the rows.
  const odd = readConsent({
    ...raw(),
    models: [{ ...raw().models[0], id: '../x' }, raw().models[1]],
  });
  assert.deepEqual(
    odd.models.map((m) => m.id),
    ['gpt-oss-20b'],
  );
  assert.equal(odd.model, null);
  // Terms only on Darkbloom's own https host.
  assert.equal(
    readConsent({ ...raw(), termsUrl: 'https://evil.test/terms' }).termsUrl,
    'https://darkbloom.dev/terms.html',
  );
});

test('only Darkbloom https addresses', () => {
  assert.equal(
    darkbloomAddress('https://console.darkbloom.dev/link'),
    'https://console.darkbloom.dev/link',
  );
  for (const bad of [
    'http://darkbloom.dev/terms.html',
    'https://darkbloom.dev.evil.test/',
    'https://user@darkbloom.dev/',
    'javascript:alert(1)',
    42,
  ])
    assert.equal(darkbloomAddress(bad), null);
});

test('setup does the work only when Darkbloom is not running yet', () => {
  for (const mode of ['full', 'start-only', 'continue'])
    assert.equal(setsUpDarkbloom(readConsent({ ...raw(), mode })), true);
  for (const mode of ['keep-earning', 'leave-alone', 'checking'])
    assert.equal(setsUpDarkbloom(readConsent({ ...raw(), mode })), false);
  assert.equal(setsUpDarkbloom(null), false);
});

test('the list says what BloomGauge will do, in the spec’s words', () => {
  const consent = readConsent(raw());
  const lines = consentLines(consent, chosenModel(consent, null));
  assert.deepEqual(
    lines.map((l) => l.id),
    ['install', 'signin', 'model', 'start'],
  );
  assert.match(lines[0].text, /Download Darkbloom 0\.9\.12 from Darkbloom/);
  assert.match(lines[0].text, /signed by Eigen Labs and notarized by Apple/);
  assert.match(lines[1].text, /never sees your password/);
  assert.equal(lines[2].text, 'Download Gemma 4 26B (15.6 GB).');
  assert.match(lines[3].text, /accept$/); // followed by the Terms link
  assert.match(
    installNote(consent),
    /~\/\.darkbloom.*No administrator password/,
  );
  assert.equal(agreeAndSetUp, 'Agree and set up');
});

test('an installed Darkbloom: only what is left', () => {
  const consent = readConsent({
    ...raw(),
    mode: 'start-only',
    needs: { install: false, signin: false, download: false, start: true },
    release: null,
    models: [{ ...raw().models[1], downloaded: true, recommended: true }],
    model: 'gpt-oss-20b',
  });
  const lines = consentLines(consent, chosenModel(consent, null));
  assert.deepEqual(
    lines.map((l) => l.id),
    ['model', 'start'],
  );
  assert.equal(lines[0].text, 'Use GPT-OSS 20B, already on this Mac.');
  assert.match(installNote(consent), /remove Darkbloom any time/);
  assert.equal(
    consentTiming(consent, chosenModel(consent, null)),
    'Nothing else to do. Earning in about 7 min.',
  );
});

test('Change picks another offered model; unknown ids fall back to the default', () => {
  const consent = readConsent(raw());
  assert.equal(chosenModel(consent, 'gpt-oss-20b').id, 'gpt-oss-20b');
  assert.equal(chosenModel(consent, 'nope').id, 'gemma-4-26b-qat-4bit');
  assert.equal(chosenModel(consent, null).id, 'gemma-4-26b-qat-4bit');
});

test('timing: your part, then the whole wait with the download during sign-in', () => {
  const consent = readConsent(raw());
  const text = consentTiming(consent, chosenModel(consent, null));
  // 120 install + max(60, 15.64e9 / 12.5e6 = 1251) + 90 + 300 = 1761 s
  assert.equal(
    text,
    'Your browser opens in about 2 min, once Darkbloom is verified. About 2 minutes of your time after that, to sign in. Earning in about 29 min: the download runs while you sign in, and you can close the window.',
  );
  assert.equal(about(40), 'about 1 min');
  assert.equal(about(3600 + 600), 'about 1 h 10 min');
  assert.equal(about(0), 'under a minute');
});

test('what stops the button: a release error, no model, not enough disk', () => {
  const consent = readConsent(raw());
  const model = chosenModel(consent, null);
  assert.equal(consentBlocker(consent, model), null);
  const noRelease = readConsent({
    ...raw(),
    release: null,
    releaseError: 'Darkbloom’s release information could not be read.',
  });
  assert.equal(
    consentBlocker(noRelease, model),
    'Darkbloom’s release information could not be read.',
  );
  const noModels = readConsent({
    ...raw(),
    models: [],
    catalogError:
      'Darkbloom’s model list could not be read. Check the internet connection.',
  });
  assert.match(consentBlocker(noModels, null), /model list could not be read/);
  const full = readConsent({
    ...raw(),
    requirements: { disk: { ok: false, freeGB: 12.4 } },
  });
  assert.match(
    consentBlocker(full, chosenModel(full, null)),
    /Gemma 4 26B needs 20.6 GB and this Mac has 12.4 GB free/,
  );
  // The smaller model fits on the same disk? 12.1 + 5 = 17.1 > 12.4: still no.
  assert.match(
    consentBlocker(full, chosenModel(full, 'gpt-oss-20b')),
    /GPT-OSS/,
  );
  // Nothing to block on a Mac that already runs Darkbloom.
  assert.equal(
    consentBlocker(readConsent({ ...raw(), mode: 'keep-earning' }), null),
    null,
  );
});

test('Agree sends exactly what was shown', () => {
  const consent = readConsent(raw());
  const ticks = {
    openAtLogin: true,
    manager: true,
    keepLoaded: true,
    notifications: true,
  };
  const id = '00000000-0000-4000-8000-000000000000';
  assert.deepEqual(
    agreeRequest(consent, chosenModel(consent, 'gpt-oss-20b'), ticks, id),
    {
      action: 'agree',
      requestId: id,
      model: 'gpt-oss-20b',
      release: HASH,
      choices: ticks,
    },
  );
  // Unticked lines stay off; settings this build lacks are never sent on.
  const lacking = readConsent({
    ...raw(),
    available: { manager: false, keepLoaded: false },
  });
  assert.deepEqual(
    agreeRequest(
      lacking,
      chosenModel(lacking, null),
      { ...ticks, openAtLogin: false },
      id,
    ).choices,
    {
      openAtLogin: false,
      manager: false,
      keepLoaded: false,
      notifications: true,
    },
  );
  // Installed already: no release; nothing to download or start: no model.
  const running = readConsent({
    ...raw(),
    mode: 'continue',
    release: null,
    needs: { install: false, signin: true, download: false, start: false },
  });
  const body = agreeRequest(running, chosenModel(running, null), ticks, id);
  assert.equal(body.release, null);
  assert.equal(body.model, null);
});

test('Details: the download address, SHA-256 and signing team', () => {
  const details = consentDetails(readConsent(raw()));
  assert.deepEqual(
    details.map((d) => d.label),
    ['Download address', 'SHA-256', 'Signed by'],
  );
  assert.equal(details[1].value, HASH);
  assert.match(details[2].value, /Eigen Labs \(Apple team SLDQ2GJ6TL\)/);
  assert.deepEqual(
    consentDetails(readConsent({ ...raw(), release: null })),
    [],
  );
});

test('posts carry the route’s own action header and surface the collector’s error', async () => {
  const calls = [];
  const fetcher = async (path, init) => {
    calls.push([path, init.headers['X-Bloom-Action'], JSON.parse(init.body)]);
    return path.endsWith('/remove')
      ? new Response('{"installed":"absent"}', { status: 200 })
      : new Response(
          JSON.stringify({
            error:
              'Darkbloom’s release changed. Review the setup screen again.',
          }),
          { status: 400 },
        );
  };
  await assert.rejects(
    postSetup('/api/darkbloom-setup', { action: 'agree' }, fetcher),
    /release changed/,
  );
  await postSetup('/api/darkbloom-setup/remove', { action: 'remove' }, fetcher);
  assert.deepEqual(
    calls.map((c) => c[1]),
    ['darkbloom-setup', 'darkbloom-remove'],
  );
});

test('the wait before the browser opens is said only when Darkbloom is installed first', () => {
  const installed = readConsent({
    ...raw(),
    mode: 'continue',
    release: null,
    needs: { install: false, signin: true, download: true, start: true },
  });
  const text = consentTiming(installed, chosenModel(installed, null));
  assert.match(text, /^About 2 minutes of your time, to sign in\./);
  assert.doesNotMatch(text, /browser opens/);
});
