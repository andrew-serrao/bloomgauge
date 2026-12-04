'use client';
// The owner's Fair, Good and Great under Model demand's zones (Andrew, Oct 27): the levels the
// words use stay where the owner sets them, and until then there are no words. Suggested levels
// per chip and memory wait for enough shared user data. The Pulse meter and Control → Manager's
// rule read the same levels (lib/pay-zones.ts cardYardstick).
import { useState, type FormEvent } from 'react';
import { readPayLevels, type LevelSet, type PayLevels } from '@/lib/pay-zones';

const NAMES = ['fair', 'good', 'great'] as const;
const WORD = { fair: 'Fair', good: 'Good', great: 'Great' } as const;

/** $/h as cents a person would type: "1¢", "0.4¢", "2.5¢". */
export function levelCents(usdPerHour: number) {
  return `${Number((usdPerHour * 100).toFixed(2))}¢`;
}

/** "Fair 5¢ · Good 10¢ · Great 15¢ an hour". */
export function levelsText(levels: LevelSet) {
  return `${NAMES.map((n) => `${WORD[n]} ${levelCents(levels[n])}`).join(' · ')} an hour`;
}

/** The three typed ¢/h as $/h, or an error in words. */
export function typedLevels(
  typed: Record<(typeof NAMES)[number], string>,
): LevelSet | string {
  const out: Partial<LevelSet> = {};
  for (const n of NAMES) {
    const v = Number(typed[n].trim());
    if (!typed[n].trim() || !Number.isFinite(v) || v <= 0)
      return `Type ${WORD[n]} in cents per hour, above 0.`;
    out[n] = Math.round(v * 100) / 10000;
  }
  const { fair, good, great } = out as LevelSet;
  if (!(good > fair)) return 'Good must be above Fair.';
  if (!(great > good)) return 'Great must be above Good.';
  if (great > 10) return 'Great must be at most $10 an hour.';
  return { fair, good, great };
}

const typedFrom = (levels: LevelSet | null | undefined) =>
  levels
    ? {
        fair: String(Number((levels.fair * 100).toFixed(2))),
        good: String(Number((levels.good * 100).toFixed(2))),
        great: String(Number((levels.great * 100).toFixed(2))),
      }
    : { fair: '', good: '', great: '' };

async function post(levels: LevelSet | null): Promise<PayLevels> {
  const control = new AbortController();
  const timer = setTimeout(() => control.abort(), 12000);
  try {
    const res = await fetch('/api/pay-levels', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-Bloom-Action': 'pay-levels',
      },
      body: JSON.stringify({ levels }),
      signal: control.signal,
    });
    const result: unknown = await res.json();
    const read = readPayLevels(result);
    if (!res.ok || !read)
      throw Error(
        result &&
          typeof result === 'object' &&
          'error' in result &&
          typeof result.error === 'string'
          ? result.error
          : 'Could not save your levels. Refresh before trying again.',
      );
    return read;
  } finally {
    clearTimeout(timer);
  }
}

export function PayLevelsLine({
  levels,
  onSaved,
}: {
  levels: PayLevels | null;
  onSaved: (levels: PayLevels) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [typed, setTyped] = useState(typedFrom(null));
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState('');
  // An older collector sends no levels: nothing to show or save.
  if (!levels) return null;
  const { mine } = levels;

  async function save(value: LevelSet | null) {
    setSaving(true);
    setMessage('');
    try {
      onSaved(await post(value));
      setEditing(false);
    } catch (e) {
      setMessage(e instanceof Error ? e.message : 'Could not save your levels.');
    } finally {
      setSaving(false);
    }
  }
  function submit(e: FormEvent) {
    e.preventDefault();
    const value = typedLevels(typed);
    if (typeof value === 'string') setMessage(value);
    else void save(value);
  }
  function open() {
    setTyped(typedFrom(mine));
    setMessage('');
    setEditing(true);
  }

  return (
    <div className="pay-levels">
      {!editing && (
        <p className="pay-levels-line">
          {mine ? (
            <>
              <strong>Your levels:</strong> {levelsText(mine)}
            </>
          ) : (
            <strong>Set what a Fair, Good and Great hour is for you to rate the zones.</strong>
          )}{' '}
          <button type="button" className="text-link" onClick={open}>
            {mine ? 'Change' : 'Set levels'}
          </button>
        </p>
      )}
      {editing && (
        <form className="pay-levels-form" onSubmit={submit}>
          <p className="pay-levels-ask">
            What is a fair, good and great hour for you, in cents per hour?
          </p>
          <div className="pay-levels-inputs">
            {NAMES.map((n) => (
              <label key={n}>
                {WORD[n]} from
                <span>
                  <input
                    inputMode="decimal"
                    type="number"
                    min="0"
                    step="any"
                    required
                    value={typed[n]}
                    onChange={(e) => setTyped({ ...typed, [n]: e.target.value })}
                  />
                  ¢/h
                </span>
              </label>
            ))}
          </div>
          <p className="pay-levels-hint">
            They stay until you change them. The Pulse meter uses them too.
          </p>
          <div className="pay-levels-actions">
            <button type="submit" className="small-button" disabled={saving}>
              {saving ? 'Saving…' : 'Save levels'}
            </button>
            <button
              type="button"
              className="text-link"
              disabled={saving}
              onClick={() => setEditing(false)}
            >
              Cancel
            </button>
          </div>
        </form>
      )}
      {message && (
        <p className="notice" role="status">
          {message}
        </p>
      )}
    </div>
  );
}
