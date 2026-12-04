// Stall recovery as shown on the optimizer page: GET /api/optimizer `stallRecovery`
// (native/stall_control.py snapshot) plus its `stall-*` rows in `events`.
// A malformed snapshot hides the panel; it never rejects the optimizer response.

const record = (v: unknown): v is Record<string, unknown> =>
  !!v && typeof v === 'object' && !Array.isArray(v);
const finite = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v);
const optional = (v: unknown, check: (x: unknown) => boolean) =>
  v == null || check(v);
const text = (v: unknown) => typeof v === 'string';

const STALL_STEPS = ['probe', 'restart', 'escape', 'hold'] as const;
export type StallStep = (typeof STALL_STEPS)[number];
const LABELS: Record<StallStep, string> = {
  probe: 'Test request',
  restart: 'Restart on the same model',
  escape: 'Try another model',
  hold: 'Stop and notify you',
};
// The manager never escapes to another model: it holds the home model instead.
const MANAGER_LABELS: Record<StallStep, string> = {
  ...LABELS,
  hold: 'Hold the Manager’s model and notify you',
};
// Keep this Mac earning (the snapshot's keepsModel) keeps the model the user chose.
const KEEP_LABELS: Record<StallStep, string> = {
  ...LABELS,
  hold: 'Keep your model and notify you',
};
// A model became ready (or automatic control restarted) after the stall: a new ready
// period began, so the stall card is history, not news.
const READY_KINDS = new Set(['switched', 'recovered', 'resumed', 'started']);
// native/stall_recovery.py EPISODE_LIMIT_SECONDS: longer silences are ordinary quiet.
const EPISODE_SECONDS = 3 * 3600;
const RECENT_SECONDS = 86400;
const RECENT_CARD_SECONDS = 3600;

/** Macs like this one (same chip and memory, model and level) in Darkbloom's public
 * counters while this Mac got no work (native/stall_recovery.py peer_stall). */
export type StallPeers = {
  busy: boolean;
  peers: number;
  peerReqPerHour: number;
  seconds: number;
  windows: number;
  /** The peers used (peer_stall PEER_LEVELS): this cell, else the same chip at any memory,
   * else every Mac on the model (only for a Mac that usually gets work on it). */
  level: 'cell' | 'chip' | 'network';
};
// native/stall_recovery.py PEER_NOTE: the peer trigger in plain words.
export const PEER_NOTE = 'Macs like yours are getting work; this one isn’t.';
const PEER_NOTE_ASCII = "Macs like yours are getting work; this one isn't.";
/** 58 copy cut: the card's headline for the peer trigger (PEER_NOTE stays Python's words). */
export const PEER_HEADLINE = 'Similar Macs are earning · this one isn’t.';

export type StallSnapshot = {
  status?: string;
  /** What started the episode: this Mac's own steady work stopping, or its peers. */
  trigger?: string | null;
  peers?: StallPeers | null;
  step?: string | null;
  reason?: string | null;
  model?: string | null;
  silenceSeconds?: number | null;
  requiredSeconds?: number | null;
  baselineJobsPerMinute?: number | null;
  demandHeld?: boolean | null;
  episodeStart?: number | null;
  taken?: string[];
  nudge?: { kind: string; ok: boolean; code: string } | null;
  /** Keep this Mac earning runs the ladder on the model the user chose: no other model. */
  keepsModel?: boolean;
  /** B23 (native/stall_recovery.py base_lost): Darkbloom pays this Mac no base reward.
   * `since`: when the base reward stopped. Present for its restart and notice (trigger
   * 'base') and while its one restart holds the ladder. */
  base?: { since?: number | null } | null;
  at: number;
  fresh: boolean;
};
export type StallEvent = {
  at: number;
  kind: string;
  model?: string | null;
  detail: string;
};

export function validStallSnapshot(v: unknown): v is StallSnapshot {
  if (!record(v) || !finite(v.at) || typeof v.fresh !== 'boolean') return false;
  if (
    !['status', 'step', 'reason', 'model', 'trigger'].every((k) =>
      optional(v[k], text),
    )
  )
    return false;
  if (
    ![
      'silenceSeconds',
      'requiredSeconds',
      'baselineJobsPerMinute',
      'episodeStart',
    ].every((k) => optional(v[k], finite))
  )
    return false;
  if (!optional(v.demandHeld, (x) => typeof x === 'boolean')) return false;
  if (!optional(v.taken, (x) => Array.isArray(x) && x.every(text)))
    return false;
  return optional(
    v.nudge,
    (x) =>
      record(x) && text(x.kind) && typeof x.ok === 'boolean' && text(x.code),
  );
}

export type StallStepView = {
  step: StallStep;
  label: string;
  state: 'done' | 'skipped' | 'upcoming';
  at?: number;
  note?: string;
};
export type StallView = {
  state: 'active' | 'recent';
  model: string | null;
  since: number | null;
  headline: string;
  detail: string | null;
  steps: StallStepView[];
};

const minutes = (seconds: number) => Math.max(1, Math.round(seconds / 60));
// A night without the base reward runs for hours: "5 h 46 min", not "346 min".
const longMinutes = (seconds: number) => {
  const total = minutes(seconds);
  if (total < 60) return `${total} min`;
  const h = Math.floor(total / 60),
    m = total % 60;
  return m ? `${h} h ${m} min` : `${h} h`;
};

/** The peer evidence, or null when it is missing or malformed (it never hides the card). */
export function stallPeers(v: unknown): StallPeers | null {
  if (!record(v) || typeof v.busy !== 'boolean') return null;
  const nonNegative = (x: unknown): x is number => finite(x) && x >= 0;
  return nonNegative(v.peers) &&
    nonNegative(v.peerReqPerHour) &&
    nonNegative(v.seconds) &&
    nonNegative(v.windows)
    ? {
        busy: v.busy,
        peers: v.peers,
        peerReqPerHour: v.peerReqPerHour,
        seconds: v.seconds,
        windows: v.windows,
        level: v.level === 'chip' || v.level === 'network' ? v.level : 'cell',
      }
    : null;
}
const withoutPeerNote = (reason: string) =>
  [PEER_NOTE, PEER_NOTE_ASCII].reduce(
    (text, note) => (text.startsWith(note) ? text.slice(note.length).trim() : text),
    reason,
  );

/**
 * What to show, or null when there is nothing to report: no stall now, and the last
 * one ended (work came back, or a model became ready again after it) or is over a
 * day old. Under the manager (`manager: true`) the "Try another model" step is not
 * part of the ladder unless an older episode actually took it.
 */
export function stallView(
  snapshot: unknown,
  events: unknown,
  now: number,
  { manager = false }: { manager?: boolean } = {},
): StallView | null {
  const s = validStallSnapshot(snapshot) ? snapshot : null;
  const keeps = !manager && s?.keepsModel === true;
  const labels = manager ? MANAGER_LABELS : keeps ? KEEP_LABELS : LABELS;
  const rows: StallEvent[] = (Array.isArray(events) ? events : []).filter(
    (e): e is StallEvent =>
      record(e) &&
      finite(e.at) &&
      text(e.kind) &&
      e.kind.startsWith('stall-') &&
      text(e.detail) &&
      optional(e.model, text),
  )
    // A restart the switch checks kept refusing ('unstarted') fills the restart step.
    .map((e) => (e.kind === 'stall-unstarted' ? { ...e, kind: 'stall-restart' } : e));
  const active =
    !!s && s.fresh && s.status === 'stalled' && finite(s.episodeStart);
  let episode: StallEvent[];
  if (active) {
    episode = rows.filter((e) => e.at >= (s!.episodeStart as number));
  } else {
    // The latest episode only. Steps never repeat within one, and run in ladder
    // order, so walking back in time a step at or after the earliest one already
    // seen (or a gap longer than an episode) belongs to an earlier episode.
    const recent = rows
      .filter((e) => now - e.at <= RECENT_SECONDS)
      .sort((a, b) => b.at - a.at);
    const ladder = recent.filter((e) =>
      STALL_STEPS.includes(e.kind.slice(6) as StallStep),
    );
    if (!ladder.length) return null;
    const steps: StallEvent[] = [ladder[0]];
    let lowest = STALL_STEPS.indexOf(ladder[0].kind.slice(6) as StallStep);
    for (const e of ladder.slice(1)) {
      const index = STALL_STEPS.indexOf(e.kind.slice(6) as StallStep);
      if (
        index >= lowest ||
        steps[steps.length - 1].at - e.at > EPISODE_SECONDS
      )
        break;
      steps.push(e);
      lowest = index;
    }
    const start = steps[steps.length - 1].at;
    // Nudge replies (and other notes) arrive after their step.
    episode = recent.filter((e) => e.at >= start);
  }
  const done = new Map<StallStep, StallEvent>();
  for (const e of [...episode].sort((a, b) => a.at - b.at)) {
    const step = e.kind.slice(6) as StallStep;
    if (STALL_STEPS.includes(step) && !done.has(step)) done.set(step, e);
  }
  for (const taken of active ? (s!.taken ?? []) : []) {
    const step = taken === 'unstarted' ? 'restart' : taken;
    if (STALL_STEPS.includes(step as StallStep) && !done.has(step as StallStep))
      done.set(step as StallStep, {
        at: s!.at,
        kind: 'stall-' + step,
        detail: '',
      });
  }
  const nudge = [...episode]
    .sort((a, b) => b.at - a.at)
    .find((e) => e.kind === 'stall-nudge');
  const last = Math.max(
    -1,
    ...STALL_STEPS.map((step, i) => (done.has(step) ? i : -1)),
  );
  const steps: StallStepView[] = STALL_STEPS.filter(
    (step) => (!manager && !keeps) || step !== 'escape' || done.has(step),
  ).map((step) => {
    const i = STALL_STEPS.indexOf(step);
    const event = done.get(step);
    if (event)
      return {
        step,
        label: labels[step],
        state: 'done',
        at: event.at,
        note:
          step === 'probe'
            ? nudge?.detail ||
              (active && s!.nudge
                ? s!.nudge.ok
                  ? 'Served.'
                  : `Failed (${s!.nudge.code}).`
                : undefined)
            : undefined,
      };
    return {
      step,
      label: labels[step],
      state: i < last ? 'skipped' : 'upcoming',
    };
  });
  const model =
    (active ? s!.model : null) ?? episode.find((e) => e.model)?.model ?? null;
  if (active) {
    const silence = finite(s!.silenceSeconds)
      ? `${minutes(s!.silenceSeconds)} min`
      : 'several minutes';
    const base = record(s!.base) ? s!.base : null;
    if (s!.trigger === 'base' || base) {
      // B23: Darkbloom stopped paying the base reward; the reason says what BloomGauge did.
      const since = finite(base?.since) && base.since <= s!.at ? base.since : null;
      return {
        state: 'active',
        model,
        since: s!.episodeStart ?? null,
        steps,
        headline:
          since == null
            ? 'No base reward from Darkbloom.'
            : `No base reward for ${longMinutes(s!.at - since)}.`,
        detail: s!.reason ?? null,
      };
    }
    const peers = stallPeers(s!.peers);
    if (s!.trigger === 'peers' && peers?.busy) {
      // Macs like this one are getting work: say so first, in plain words.
      const reason = withoutPeerNote(s!.reason ?? '');
      return {
        state: 'active',
        model,
        since: s!.episodeStart ?? null,
        steps,
        headline: PEER_HEADLINE,
        // The reason names the peers by the level used (same cell, same chip, the network).
        detail: reason || null,
      };
    }
    return {
      state: 'active',
      model,
      since: s!.episodeStart ?? null,
      steps,
      headline: `No work for ${silence}.`,
      detail: s!.reason ?? null,
    };
  }
  // Work came back ('quiet' with a short silence is trickling work, not a stall):
  // the episode is over, so the card goes away.
  const flowing =
    !!s &&
    s.fresh &&
    (finite(s.silenceSeconds)
      ? s.silenceSeconds < 300
      : s.status === 'ok' || s.status === undefined);
  if (flowing) return null;
  const ended = Math.max(...episode.map((e) => e.at));
  // A finished episode is news for an hour at most; after that it is history.
  if (now - ended > RECENT_CARD_SECONDS) return null;
  const readyAgain = (Array.isArray(events) ? events : []).some(
    (e) =>
      record(e) &&
      finite(e.at) &&
      e.at > ended &&
      text(e.kind) &&
      (READY_KINDS.has(e.kind) ||
        (e.kind === 'manager' &&
          text(e.detail) &&
          /\b(is ready again|became ready)\b/i.test(e.detail))),
  );
  if (readyAgain) return null;
  const gaveUp = done.has('hold');
  return {
    state: 'recent',
    model,
    since: Math.min(...episode.map((e) => e.at)),
    steps,
    headline: gaveUp
      ? manager
        ? 'Held the Manager’s model.'
        : keeps
          ? 'Kept your model.'
          : 'Stopped trying.'
      : 'No steady work right now.',
    detail: null,
  };
}
