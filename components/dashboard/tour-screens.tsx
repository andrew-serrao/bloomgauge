'use client';
import { createContext, useContext, type ReactNode } from 'react';
import {
  EXAMPLE_LIGHTS,
  EXAMPLE_MODELS,
  exampleCalendar,
  type ExampleTier,
} from '@/lib/tour-example';
import type { TourExample } from '@/lib/tour-content';

// The example screens of the tour: small drawings of My Macs (the home), Control and Analysis
// with made-up numbers (lib/tour-example.ts), so a new Mac's empty tiles cannot
// break a step. They are pictures, not the live cards: nothing here reads this Mac, and nothing
// in them can be pressed (tour.tsx makes the whole picture inert). The piece a step is about
// carries `data-t`; the others dim and that one is outlined (tour.css).

/** The pieces the current step lights up. */
const Lit = createContext<readonly string[]>([]);
export const LitPieces = Lit.Provider;

/** A piece of an example screen: dims unless the step lights it. */
function T({
  id,
  className = '',
  as: Tag = 'div',
  children,
}: {
  id: string;
  className?: string;
  as?: 'div' | 'span';
  children?: ReactNode;
}) {
  const on = useContext(Lit).includes(id);
  return (
    <Tag data-t={id} className={`${className}${on ? ' on' : ''}`.trim()}>
      {children}
    </Tag>
  );
}

type ChipKind = '' | 'quiet' | 'fair' | 'good' | 'great' | 'borrowed' | 'own';
const Chip = ({
  kind = '',
  children,
}: {
  kind?: ChipKind;
  children: ReactNode;
}) => <span className={`tx-chip ${kind}`.trim()}>{children}</span>;
const Btn = ({
  primary,
  small,
  children,
}: {
  primary?: boolean;
  small?: boolean;
  children: ReactNode;
}) => (
  <span className={`tx-btn${primary ? ' primary' : ''}${small ? ' s' : ''}`}>
    {children}
  </span>
);

// --- drawing -------------------------------------------------------------------------------
const polar = (f: number, r: number): [number, number] => {
  const a = Math.PI * (1 - f);
  return [60 + r * Math.cos(a), 60 - r * Math.sin(a)];
};
const arc = (from: number, to: number) => {
  const [x1, y1] = polar(from, 50);
  const [x2, y2] = polar(to, 50);
  return `M${x1.toFixed(1)} ${y1.toFixed(1)} A50 50 0 0 1 ${x2.toFixed(1)} ${y2.toFixed(1)}`;
};
/** The Now gauge (earnings-pulse.tsx): this Mac's zones as one arc, and a dot at the rate. */
const GAUGE_ZONES = [
  ['quiet', 0, 0.3],
  ['fair', 0.3, 0.5],
  ['good', 0.5, 0.75],
  ['great', 0.75, 1],
] as const;
function ZoneGauge({ at }: { at: number }) {
  const [x, y] = polar(at, 50);
  return (
    <svg className="tx-dial-svg" viewBox="0 0 120 70" aria-hidden="true">
      {GAUGE_ZONES.map(([zone, from, to]) => (
        <path
          key={zone}
          className="tx-d-band"
          data-zone={zone}
          d={arc(from + 0.006, to - 0.006)}
        />
      ))}
      <circle className="tx-d-mark" cx={x.toFixed(1)} cy={y.toFixed(1)} r="5" />
    </svg>
  );
}
const line = (values: readonly number[], width: number, height: number) =>
  values
    .map(
      (v, i) =>
        `${((i * width) / (values.length - 1)).toFixed(1)},${(height - v * height).toFixed(1)}`,
    )
    .join(' ');

const GRAPH_PAY = [
  0.3, 0.35, 0.5, 0.4, 0.45, 0.6, 0.5, 0.55, 0.65, 0.5, 0.55, 0.6,
];
const PAY_DAY: readonly (readonly number[])[] = [
  [0.4, 0.45, 0.5, 0.48, 0.55, 0.6, 0.58, 0.62, 0.66, 0.6, 0.64, 0.7],
  [0.3, 0.32, 0.36, 0.4, 0.38, 0.42, 0.45, 0.4, 0.44, 0.48, 0.46, 0.5],
  [0.1, 0.12, 0.1, 0.14, 0.12, 0.1, 0.16, 0.14, 0.12, 0.15, 0.13, 0.12],
];

/** The Now card's chart: pay over the last hour, one line. */
function LastHour() {
  return (
    <svg className="tx-graph-svg" viewBox="0 0 300 64" aria-hidden="true">
      <line className="tx-g-axis" x1="0" y1="52" x2="300" y2="52" />
      <polyline
        className="tx-g-pay"
        fill="none"
        points={line(GRAPH_PAY, 300, 48)}
      />
      <text className="tx-g-lab" x="0" y="62">
        -60 m
      </text>
      <text className="tx-g-lab" x="140" y="62">
        -30 m
      </text>
      <text className="tx-g-lab" x="276" y="62">
        now
      </text>
    </svg>
  );
}
function Trends({
  first,
  second,
}: {
  first: readonly number[];
  second: readonly number[];
}) {
  return (
    <svg className="tx-graph-svg" viewBox="0 0 300 64" aria-hidden="true">
      <line className="tx-g-axis" x1="0" y1="56" x2="300" y2="56" />
      <polyline
        className="tx-g-pay"
        fill="none"
        points={line(first, 300, 50)}
      />
      <polyline
        className="tx-g-tok"
        fill="none"
        points={line(second, 300, 50)}
      />
    </svg>
  );
}

// --- My Macs (the home, Full view) -------------------------------------------------------------
// The Full home in the phone's order (home-glance.tsx): the status line, Totals, Your Macs, Now
// with its ¢/h gauge (tokens per hour is on Analysis › Activity since Andrew's pick for 1.62),
// What pays now, Your earning days and, in builds that have it, Reliability. The pieces of a
// card sit side by side, so a lit piece is never dimmed along with the rest of its card.
function NowCard() {
  return (
    <div className="tx-card">
      <div className="tx-row tx-between">
        <strong>Now</strong>
        <span className="tx-sm">This Mac · Gemma 4 26B</span>
      </div>
      <div className="tx-dials">
        <T id="dial" className="tx-dialbox">
          <ZoneGauge at={0.62} />
          <div className="tx-big">
            8.40¢<span className="tx-sm">/h</span>
          </div>
        </T>
      </div>
      <T id="verdict" className="tx-wordrow">
        <Chip kind="good">Good</Chip>
        <span className="tx-sm">2.3× usual for 5 PM</span>
      </T>
      <T id="dial">
        <LastHour />
        <div className="tx-sm">Last hour $0.09 · last paid 4s ago</div>
      </T>
    </div>
  );
}

const TOTALS: readonly [string, string, string][] = [
  ['Today', '$2.61', '≈$3.40 by end of day'],
  ['Last 7 days', '$17.95', ''],
  ['Balance', '$12.34', 'Withdraw ↗'],
  ['Earned in total', '$48.27', '1,203 jobs'],
];
function TotalsCard() {
  return (
    <T id="totals" className="tx-card">
      <strong>Totals</strong>
      <div className="tx-tiles2">
        {TOTALS.map(([lab, val, sub]) => (
          <div key={lab} className="tx-tile">
            <div className="lab">{lab}</div>
            <div className="val">{val}</div>
            <div className="subl">{sub}</div>
          </div>
        ))}
      </div>
    </T>
  );
}

const MACS: readonly [string, string, string][] = [
  ['This Mac', 'Serving · Gemma 4 26B', '8.40¢/h'],
  ['Studio', 'Serving · Qwen 3.8 27B', '6.2¢/h'],
];
function MacsCard() {
  return (
    <div className="tx-card">
      <div className="tx-row tx-between">
        <strong>Your Macs</strong>
        <span className="tx-sm">See all ›</span>
      </div>
      {MACS.map(([name, state, pay]) => (
        <div key={name} className="tx-macrow">
          <span>
            <strong>{name}</strong> <span className="tx-sm">{state}</span>
          </span>
          <span className="tx-pay">{pay}</span>
        </div>
      ))}
    </div>
  );
}

/** What pays now (what-pays-now.tsx): the answer, the serving model's load, then Pay now, over
 * time. */
function PaysCard() {
  const [best] = EXAMPLE_MODELS;
  return (
    <div className="tx-card">
      <T id="pays" className="tx-stack">
        <strong>What pays now</strong>
        <div>
          <strong>{best.name} pays best now, ≈8.1¢/h.</strong>{' '}
          <span className="tx-sm">You’re serving it.</span>
        </div>
      </T>
      <T id="load" className="tx-loadrow">
        {best.name}: Load 0.41 · 1.2× usual
      </T>
      <T id="pays" className="tx-stack">
        <div className="tx-sm">Expected pay by model</div>
        <svg className="tx-graph-svg" viewBox="0 0 300 64" aria-hidden="true">
          <line className="tx-g-axis" x1="0" y1="56" x2="300" y2="56" />
          {PAY_DAY.map((values, i) => (
            <polyline
              key={i}
              className={`tx-g-model ${EXAMPLE_MODELS[i].color}`}
              fill="none"
              points={line(values, 300, 50)}
            />
          ))}
        </svg>
        <div className="tx-legend">
          {EXAMPLE_MODELS.map((model) => (
            <span key={model.name}>
              <i className={`tx-swatch ${model.color}`} /> {model.name}
            </span>
          ))}
        </div>
        <div className="tx-sm">Compare models ›</div>
      </T>
    </div>
  );
}

/** A day's tier in the zone words (daily-earnings.tsx earningsZoneWord): the old great and
 * outstanding tiers both read Great, and no tier is purple or gold. */
const DAY_ZONE: Record<ExampleTier, 'quiet' | 'fair' | 'good' | 'great'> = {
  quiet: 'quiet',
  steady: 'fair',
  good: 'good',
  great: 'great',
  outstanding: 'great',
};
const WEEKDAYS = ['M', 'T', 'W', 'T', 'F', 'S', 'S'];
/** "$1.52" out of the example legend's "$1.52+ steady". */
const price = (text: string) => text.match(/\$[\d.]+/)?.[0] ?? '';
function EarningDays({ today }: { today: Date }) {
  const calendar = exampleCalendar(today);
  const [quiet, fair, good, great] = calendar.legend.map((item) =>
    price(item.text),
  );
  return (
    <T id="days" className="tx-card">
      <div className="tx-row tx-between">
        <strong>Your earning days</strong>
        <span className="tx-sm">Last 30d ▾</span>
      </div>
      <div className="tx-sm">{calendar.summary}</div>
      <div className="tx-cal7">
        {WEEKDAYS.map((d, i) => (
          <span key={i} className="h">
            {d}
          </span>
        ))}
        {Array.from({ length: calendar.offset }, (_, i) => (
          <div key={`blank-${i}`} className="tx-cell blank" />
        ))}
        {calendar.days.map((day, i) => (
          <div
            key={i}
            className={`tx-cell${day.tier ? ` z-${DAY_ZONE[day.tier]}` : ''}${day.today ? ' today' : ''}`}
          >
            <span className="n">{day.label}</span>
            <span className="u">{`$${day.amount.toFixed(2)}`}</span>
          </div>
        ))}
      </div>
      <div className="tx-legend">
        <span>
          <span className="tx-sw quiet" />
          Quiet: under {quiet}
        </span>
        <span>
          <span className="tx-sw fair" />
          Fair: {fair}+
        </span>
        <span>
          <span className="tx-sw good" />
          Good: {good}+
        </span>
        <span>
          <span className="tx-sw great" />
          Great: {great}+
        </span>
      </div>
    </T>
  );
}

/** Reliability (guardian-why.tsx ReliabilityCard), last on a phone's Full home (on a Mac, the
 * side column under Your Macs), only in builds that have it: no step lights it, and a build
 * without it never draws it. */
function ReliabilityCard() {
  return (
    <div className="tx-card">
      <strong>Reliability</strong>
      <div className="tx-tiles2">
        {[
          ['Ready · 24 h', '98%'],
          ['Ready · 7 d', '96%'],
        ].map(([lab, val]) => (
          <div key={lab} className="tx-tile">
            <div className="lab">{lab}</div>
            <div className="val">{val}</div>
          </div>
        ))}
      </div>
    </div>
  );
}

function OverviewExample({
  today,
  guardian,
}: {
  today: Date;
  guardian: boolean;
}) {
  return (
    <>
      <div className="tx-row tx-sm">
        <span className="tx-dot" />
        <span>
          <strong>All good</strong> · 2 of 2 Macs earning
        </span>
      </div>
      <TotalsCard />
      <MacsCard />
      <NowCard />
      <PaysCard />
      <EarningDays today={today} />
      {guardian && <ReliabilityCard />}
    </>
  );
}

// --- Control ---------------------------------------------------------------------------------
// Control › Now as it is (optimizer-tab.tsx): the status, the switch lights, the three Mac
// buttons, the mode card (THIS MAC: modes, models, the Confirm bar), then Go to.
const MODES = [
  ['Manual', 'You pick'],
  ['Manager', 'Keeps best'],
  ['Autopilot', 'Darkbloom'],
] as const;
const PICKS: readonly [string, string, string, ChipKind][] = [
  ['Gemma 4 26B', '$0.081/h', 'Good', 'good'],
  ['Qwen 3.8 27B', '$0.052/h', 'Fair', 'fair'],
  ['GPT-OSS 20B', '', 'No data', ''],
];
function ControlExample({
  switchText,
  pick = 'Gemma 4 26B',
  lights,
}: {
  switchText?: string;
  pick?: string;
  lights?: boolean;
}) {
  return (
    <>
      <T id="status" className="tx-card">
        <div className="tx-head">
          <span className="tx-dot" />
          <span className="tx-who">
            <strong>Working on a request · 8 min</strong>
            <span>Gemma 4 26B · Manager</span>
          </span>
        </div>
      </T>
      {lights && (
        <T id="lights" className="tx-card">
          <div className="tx-row tx-between">
            <div>
              <div className="tx-eyebrow">Model switch</div>
              <strong>Switching to Qwen 3.8 27B</strong>
            </div>
            <span className="tx-sm">2:41</span>
          </div>
          <div className="tx-lrow">
            {EXAMPLE_LIGHTS.map((light) => (
              <div key={light.name} className="l">
                <span className={`led ${light.state}`.trim()} />
                {light.name}
              </div>
            ))}
          </div>
          <div className="tx-sm">Test · decoding the test answer</div>
        </T>
      )}
      <T id="buttons" className="tx-mac3">
        <Btn small>Restart BloomGauge</Btn>
        <Btn small>Restart Darkbloom</Btn>
        <Btn small>Test my Mac</Btn>
      </T>
      <div className="tx-card tx-ctl">
        <div className="tx-body">
          <div className="tx-eyebrow">This Mac</div>
          <T id="modes">
            <div className="tx-seg">
              {MODES.map(([name, hint]) => (
                <span key={name} className="segb" data-on={name === 'Manager'}>
                  {name}
                  <small>{hint}</small>
                </span>
              ))}
            </div>
          </T>
          <T id="model">
            <div className="tx-lbl">Model</div>
            <div className="tx-list">
              {PICKS.map(([name, pay, word, kind]) => (
                <div key={name} className="opt" data-on={name === pick}>
                  <span className="tick">{name === pick ? '✓' : ''}</span>
                  <span className="nm">{name}</span>
                  {pay && <span className="tx-pay">{pay}</span>}
                  <Chip kind={kind}>{word}</Chip>
                </div>
              ))}
            </div>
          </T>
          {switchText && (
            <T id="switch" className="tx-confirm">
              <p>{switchText}</p>
              <div className="tx-two">
                <Btn small>Cancel</Btn>
                <Btn small primary>
                  Confirm
                </Btn>
              </div>
            </T>
          )}
        </div>
      </div>
      <div className="tx-sepl">Go to</div>
      <T id="goto" className="tx-card">
        <strong>Manager Switching Rules</strong>
        <span className="tx-sm">When the Manager may switch, by load and by hour</span>
      </T>
    </>
  );
}

function RulesCard() {
  return (
    <T id="rules" className="tx-card">
      <div className="tx-eyebrow">Control</div>
      <strong>Manager Switching Rules</strong>
      <div className="tx-sm">
        This Mac · M5 Pro 48 GB · runs Gemma 4 26B ($0.073/h usual)
      </div>
      <div className="tx-seg">
        <span className="segb" data-on="true">
          Off
        </span>
        <span className="segb" data-on="false">
          Custom rules
        </span>
      </div>
      <div className="tx-sm">
        Off: the Manager runs the recommended model. Custom rules add switches on
        load.
      </div>
      <div className="tx-list">
        <div className="opt">
          <span className="nm">Runs</span>
          <span className="tx-pay">Gemma 4 26B · Recommended</span>
        </div>
        <div className="opt">
          <span className="nm">Last 7 days with this setup</span>
          <span className="tx-pay">simulated</span>
        </div>
      </div>
      <div className="tx-sm">
        Choosing Custom rules shows a replay: what last week would have earned
        against staying put.
      </div>
    </T>
  );
}

const MORE_CONTROLS: readonly [string, string][] = [
  ['Manager Switching Rules', 'When the Manager may switch, by load and by hour'],
  ['Manager history', 'Every switch and why'],
  ['What’s new', 'Changes in this version'],
  ['Models held at once', 'Under More: how many models Darkbloom keeps loaded'],
  ['End trial · Stop Darkbloom', 'On the mode card'],
];
function MoreCard() {
  return (
    <T id="more" className="tx-card">
      <div className="tx-eyebrow">Control · Now</div>
      <strong>Go to, and the rest</strong>
      {MORE_CONTROLS.map(([name, hint]) => (
        <div key={name} className="tx-mrow">
          <strong>{name}</strong>
          <span className="tx-sm">{hint}</span>
        </div>
      ))}
    </T>
  );
}

// --- Analysis --------------------------------------------------------------------------------
const MODEL_ROWS: readonly [string, string, string, string, string, boolean][] =
  [
    ['blue', 'Gemma 4 26B', '0.16 ↓', '9.6¢', '9.9¢', true],
    ['purple', 'Qwen 3.5 35B', '0.42', '6.1¢', '4.0¢', false],
    ['amber', 'GPT-OSS 20B', '2.1 ↑', '2.6¢', '3.1¢', false],
  ];
const NETWORK_NOW: readonly [string, string][] = [
  ['Macs online', '1,240'],
  ['Requests running', '310'],
  ['Requests · 24 h', '2.4M'],
  ['Tokens · 24 h', '1.1B'],
];
// One row of bars per model, each on its own scale: the tallest bar of a row fills it.
const DEMAND_ROWS: readonly [string, string, readonly number[]][] = [
  [
    'All models',
    'all',
    [0.6, 0.64, 0.6, 0.7, 0.72, 0.78, 0.82, 0.7, 0.74, 0.8, 0.84, 0.8, 0.9, 1],
  ],
  [
    'Gemma 4 26B',
    'b0',
    [1, 0.9, 0.95, 0.8, 0.7, 0.6, 0.55, 0.5, 0.45, 0.4, 0.42, 0.35, 0.3, 0.28],
  ],
  [
    'Qwen 3.5 35B',
    'b1',
    [0.1, 0.12, 0.1, 0.15, 0.2, 0.5, 1, 0.4, 0.2, 0.12, 0.1, 0.12, 0.1, 0.1],
  ],
];
function NetworkExample() {
  return (
    <T id="a-network" className="tx-card">
      <strong>Network now</strong>
      <div className="tx-tiles2">
        {NETWORK_NOW.map(([lab, val]) => (
          <div key={lab} className="tx-tile">
            <div className="lab">{lab}</div>
            <div className="val">{val}</div>
          </div>
        ))}
      </div>
      <strong>Network demand</strong>
      <div className="tx-zsub">
        A row of bars for each model. The last 7 days: up 12% on the 7 before.
      </div>
      <svg className="tx-graph-svg" viewBox="0 0 300 102" aria-hidden="true">
        {DEMAND_ROWS.map(([name, tone, values], r) => (
          <g key={name}>
            <text className="tx-g-lab" x="0" y={r * 34 + 10}>
              {name}
            </text>
            <line
              className="tx-g-axis"
              x1="0"
              y1={r * 34 + 31}
              x2="300"
              y2={r * 34 + 31}
            />
            {values.map((v, i) => (
              <rect
                key={i}
                className={`tx-bar ${tone}`}
                x={i * 21.4 + 3}
                y={(r * 34 + 30 - v * 15).toFixed(1)}
                width="15"
                height={(v * 15).toFixed(1)}
              />
            ))}
          </g>
        ))}
      </svg>
    </T>
  );
}
function ActivityExample() {
  return (
    <T id="a-activity" className="tx-card">
      <strong>Is demand reaching your Mac?</strong>
      <div className="tx-zsub">Gemma 4 26B · last 24 hours</div>
      <Trends
        first={[
          0.3, 0.35, 0.5, 0.55, 0.5, 0.6, 0.65, 0.6, 0.7, 0.66, 0.6, 0.64,
        ]}
        second={[
          0.2, 0.25, 0.4, 0.5, 0.42, 0.5, 0.58, 0.5, 0.6, 0.55, 0.5, 0.52,
        ]}
      />
      <div className="tx-tiles2">
        {[
          ['This Mac · paid ¢/h', '9.9¢'],
          ['This Mac · requests served', '184'],
        ].map(([lab, val]) => (
          <div key={lab} className="tx-tile">
            <div className="lab">{lab}</div>
            <div className="val">{val}</div>
          </div>
        ))}
      </div>
    </T>
  );
}
function AnalysisExample({
  which,
}: {
  which: 'models' | 'table' | 'views' | 'network' | 'activity';
}) {
  if (which === 'network') return <NetworkExample />;
  if (which === 'activity') return <ActivityExample />;
  if (which === 'models')
    return (
      <T id="a-models" className="tx-card">
        <strong>Which model pays best</strong>
        <div className="tx-zsub">
          Gemma 4 26B pays best now. About 9.6¢ an hour at today’s load. You’re
          serving it.
        </div>
        <table className="tx-tbl">
          <thead>
            <tr>
              <th>Model</th>
              <th>Load</th>
              <th>Pays now</th>
              <th>You</th>
            </tr>
          </thead>
          <tbody>
            {MODEL_ROWS.map(([color, name, load, now, you, serving]) => (
              <tr key={name}>
                <td>
                  <i className={`tx-swatch ${color}`} /> {name}{' '}
                  {serving && <Chip>Serving</Chip>}
                </td>
                <td className="num">{load}</td>
                <td className="num">{now}</td>
                <td className="num">{you}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <div className="tx-zsub">
          The Model menu above opens one model’s page.
        </div>
      </T>
    );
  if (which === 'views')
    return (
      <T id="a-views" className="tx-card">
        <strong>Gemma 4 26B</strong>
        <div className="tx-tiles2">
          {[
            ['Load now', '0.16', 'usual 0.2–0.6'],
            ['Pays now', '9.6¢', 'estimate per hour'],
            ['You', '9.9¢', '241 h in the period'],
          ].map(([lab, val, sub]) => (
            <div key={lab} className="tx-tile">
              <div className="lab">{lab}</div>
              <div className="val">{val}</div>
              <div className="subl">{sub}</div>
            </div>
          ))}
        </div>
        <Trends
          first={[
            0.35, 0.4, 0.38, 0.45, 0.5, 0.55, 0.5, 0.52, 0.6, 0.58, 0.5, 0.48,
          ]}
          second={[
            0.3, 0.42, 0.36, 0.5, 0.58, 0.6, 0.48, 0.55, 0.66, 0.6, 0.46, 0.5,
          ]}
        />
        <div className="tx-zsub">
          Then pay at each load and over time. When it pays you and every period
          behind it are folded below.
        </div>
      </T>
    );
  return (
    <T id="a-table" className="tx-card">
      <strong>Best model at each load</strong>
      <div className="tx-seg2">
        <span className="segb" data-on="true">
          Macs like yours
        </span>
        <span className="segb" data-on="false">
          Your Mac
        </span>
      </div>
      <table className="tx-tbl">
        <thead>
          <tr>
            <th>Load</th>
            <th>Gemma</th>
            <th>Qwen</th>
            <th>GPT-OSS</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <td>
              Right now
              <br />
              <span className="tx-sm">0.52 · 0.31 · 0.2</span>
            </td>
            <td className="num best">7.2¢</td>
            <td className="num">4.8¢</td>
            <td className="num rough">1.1¢</td>
          </tr>
          <tr>
            <td>0.25 to 0.5</td>
            <td className="num">4.1¢</td>
            <td className="num best">4.4¢</td>
            <td className="num">–</td>
          </tr>
          <tr>
            <td>0.5 to 0.75</td>
            <td className="num best">6.3¢</td>
            <td className="num">5.2¢</td>
            <td className="num rough">2.0¢</td>
          </tr>
          <tr>
            <td>0.75 to 1</td>
            <td className="num">7.8¢</td>
            <td className="num best">8.1¢</td>
            <td className="num">–</td>
          </tr>
          <tr>
            <td>Usual load</td>
            <td className="num">0.1–0.6</td>
            <td className="num">0.1–0.5</td>
            <td className="num">0.05–0.3</td>
          </tr>
        </tbody>
      </table>
      <div className="tx-legend">
        <span>
          <span className="tx-sw best" />
          Best at that load
        </span>
        <span>Gray: rough</span>
        <span>– No data</span>
      </div>
    </T>
  );
}

// --- Make it pay -----------------------------------------------------------------------------
const QUIET_STEPS: readonly [string, string][] = [
  [
    'Look for the banner',
    'Darkbloom network problem … Not your Mac. If you see it, wait.',
  ],
  [
    'Restart Darkbloom',
    'A few minutes without work. Base reward skips about one payment.',
  ],
  [
    'Test my Mac',
    'One test request through Darkbloom, to see if work reaches you.',
  ],
];
function HabitsExample() {
  return (
    <T id="flow" className="tx-card">
      <div className="tx-eyebrow">Quiet for 15 minutes?</div>
      <strong>Try in this order</strong>
      <div className="tx-flow">
        {QUIET_STEPS.map(([name, hint], i) => (
          <div key={name} className="tx-fstep">
            <span className="no">{i + 1}</span>
            <div>
              <strong>{name}</strong>
              <span className="tx-sm">{hint}</span>
            </div>
          </div>
        ))}
      </div>
    </T>
  );
}

/** The example screen a step shows. `today` sets the calendar's dates (the real date by default);
 * `guardian`: this build has the Guardian parts, so the home draws Reliability last. */
export function TourExampleScreen({
  example,
  today,
  guardian = false,
}: {
  example: TourExample;
  today: Date;
  guardian?: boolean;
}) {
  switch (example.kind) {
    case 'overview':
      return <OverviewExample today={today} guardian={guardian} />;
    case 'control':
      return (
        <ControlExample
          switchText={example.switchText}
          pick={example.pick}
          lights={example.lights}
        />
      );
    case 'rules':
      return <RulesCard />;
    case 'more':
      return <MoreCard />;
    case 'analysis':
      return <AnalysisExample which={example.which} />;
    case 'habits':
      return <HabitsExample />;
  }
}
