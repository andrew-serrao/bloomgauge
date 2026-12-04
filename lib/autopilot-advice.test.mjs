import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { registerHooks } from 'node:module';

// Node's test runner needs the bundler's extensionless TS resolution.
registerHooks({
  resolve(specifier, context, next) {
    return next(
      specifier === './pay-zone-table' || specifier === './similar-class'
        ? `${specifier}.ts`
        : specifier,
      context,
    );
  },
});
const {
  LIMIT_NOTE,
  adviceGroups,
  adviceIntro,
  factLine,
  notOfferedLine,
  previewLine,
  readAdvice,
  showAdvice,
} = await import('./autopilot-advice.ts');
const { PAY_ZONE_TABLE, PAY_ZONE_BIN_EDGES } =
  await import('./pay-zone-table.ts');
const { readZonesView, referenceTypical, zoneTable, zonesFor } =
  await import('./pay-zones.ts');

const native = new URL('../native/', import.meta.url);
const json = (name) =>
  JSON.parse(fs.readFileSync(new URL(name, native), 'utf8'));

const row = (model, verdict, fact, detail = null, extra = {}) => ({
  model,
  name: model,
  downloaded: verdict !== 'download',
  sizeGB: 20,
  verdict,
  evidence: 'own',
  fact,
  detail,
  ...extra,
});
const view = (extra = {}) => ({
  at: 1,
  enrolled: true,
  phase: 'shadow',
  preview: false,
  eligible: true,
  macOS: '27.0',
  version: '0.9.16',
  cell: 'M5 Pro|48',
  rows: [
    row('gemma', 'home', 'Your home model', null, { evidence: 'home' }),
    row(
      'qwen3.5-35b',
      'pays',
      'Pays as well as Gemma on this Mac when demand is high',
      'from 0.56',
    ),
    row('bonsai', 'unknown', 'No data yet', null, { evidence: 'none' }),
    row(
      'qwen3.8',
      'rarely',
      'Rarely pays on this Mac',
      '19 h never reached Gemma’s rate',
    ),
    row(
      'qwen3.6',
      'rarely',
      'Never paid as well as Gemma on Macs like yours',
      'Sep 27–Oct 1',
      { evidence: 'class' },
    ),
    row(
      'gemma-full',
      'download',
      'Pays well on Macs like yours',
      'up to 31 days',
      { evidence: 'class' },
    ),
    row(
      'qwen3-vl',
      'not-offered',
      'Autopilot doesn’t offer it',
      'not in Darkbloom’s catalog',
      { evidence: 'catalog' },
    ),
  ],
  offered: ['bonsai', 'gemma', 'qwen3.5-35b', 'qwen3.6', 'qwen3.8'],
  sharingNote: 'Gemma earned about half…',
  limitNote: LIMIT_NOTE,
  ...extra,
});

test('the collector’s copy of the pay zone table is the card’s', () => {
  const copy = json('pay_zone_table.json');
  assert.deepEqual(copy.classes, PAY_ZONE_TABLE);
  assert.deepEqual(copy.edges, PAY_ZONE_BIN_EDGES);
});

test('autopilot_advice.py’s zones fixture is what the card computes', () => {
  // The same fixture runs in native/test_autopilot_advice.py against the Python port.
  const f = json('autopilot_advice_fixture.json');
  const zones = readZonesView({
    manager: null,
    cell: 'M5 Pro|48',
    payCurves: f.payCurves,
    reference: f.reference,
    classZones: f.classZones,
  });
  const table = zoneTable(zones.classZones);
  const round = (v) => (typeof v === 'number' ? Math.round(v * 1e6) / 1e6 : v);
  f.cases.forEach((c, i) => {
    const typical = referenceTypical({
      reference: c.noCurves ? null : zones.reference,
      cell: c.cell,
      managerBar: null,
      table,
    }).usdPerHour;
    const z = zonesFor(c.model, {
      curves: c.noCurves ? null : zones.payCurves,
      typical,
      cell: c.cell,
      table,
    });
    // hours / unsure: the card's wording only (THIN_HOURS); usd / windows: what the bar says about
    // its gaps (zoneGaps); beyond / beyondCell: Macs like this one's zones past this Mac's own
    // loads, display only. The Python port doesn't need them.
    const got = {
      typical: round(typical),
      ...Object.fromEntries(
        Object.entries(z)
          .filter(
            ([k]) =>
              k !== 'hours' &&
              k !== 'unsure' &&
              k !== 'usd' &&
              k !== 'windows' &&
              k !== 'beyond' &&
              k !== 'beyondCell',
          )
          .map(([k, v]) => [k, round(v)]),
      ),
    };
    assert.deepEqual(got, f.expected[i], `${c.model} @ ${c.cell}`);
  });
});

test('readAdvice keeps good rows and drops bad ones', () => {
  const read = readAdvice({
    ...view(),
    rows: [
      ...view().rows,
      { model: 'x', verdict: 'maybe', fact: 'Hm' },
      { model: 'y', verdict: 'pays' }, // no fact
      null,
    ],
  });
  assert.equal(read.rows.length, 7);
  assert.equal(read.rows.find((r) => r.model === 'bonsai').detail, null);
  assert.equal(readAdvice({ rows: [] }).limitNote, LIMIT_NOTE);
  assert.equal(readAdvice(null), null);
  assert.equal(readAdvice({ enrolled: true }), null);
});

test('shown with models Autopilot can choose: enrolled, or a macOS 27 preview', () => {
  assert.equal(showAdvice(readAdvice(view())), true);
  assert.equal(showAdvice(readAdvice(view({ rows: [] }))), false);
  const preview = view({ enrolled: false, preview: true });
  assert.equal(showAdvice(readAdvice(preview)), true);
  assert.equal(showAdvice(readAdvice({ ...preview, eligible: false })), false);
  assert.equal(
    showAdvice(
      readAdvice({
        ...preview,
        rows: [row('qwen3-vl', 'not-offered', 'Autopilot doesn’t offer it')],
      }),
    ),
    false,
  );
  assert.equal(showAdvice(null), false);
});

test('groups, lines and the plain facts', () => {
  const v = readAdvice(view());
  const g = adviceGroups(v);
  assert.deepEqual(
    g.here.map((r) => r.model),
    ['gemma', 'qwen3.5-35b', 'bonsai', 'qwen3.8', 'qwen3.6'],
  );
  assert.deepEqual(
    g.download.map((r) => r.model),
    ['gemma-full'],
  );
  assert.match(adviceIntro(v), /manages models by demand, not pay/);
  assert.equal(
    factLine(v.rows[3]),
    'Rarely pays on this Mac (19 h never reached Gemma’s rate).',
  );
  assert.equal(factLine(v.rows[2]), 'No data yet.');
  assert.equal(
    factLine({ ...v.rows[0], fact: 'Darkbloom’s advice, Oct 1: MiMo.' }),
    'Darkbloom’s advice, Oct 1: MiMo.',
  );
  assert.equal(
    notOfferedLine(v),
    'Autopilot doesn’t offer qwen3-vl (not in Darkbloom’s catalog).',
  );
  const preview = readAdvice(view({ enrolled: false, preview: true }));
  assert.equal(
    adviceIntro(preview),
    'It manages models by demand, not pay, from every model you’ve downloaded.',
  );
  assert.equal(
    previewLine(preview),
    'Runs here: gemma. Pays here: qwen3.5-35b. No data yet: bonsai. Rarely pays here: qwen3.8, qwen3.6.',
  );
  assert.equal(
    LIMIT_NOTE,
    'While Autopilot is testing, your Mac serves only the models you chose. When Darkbloom turns Autopilot on, it can choose from any model you’ve downloaded; these are the ones that pay on this Mac.',
  );
  // Facts only: nothing tells the user to remove, keep or delete anything.
  for (const r of v.rows)
    assert.doesNotMatch(factLine(r), /\b(remove|keep|delete)\b/i);
});
