'use client';
import { useCallback, useEffect, useState } from 'react';
import { ArrowRight, Check } from 'lucide-react';
import {
  agreeAndSetUp,
  agreeRequest,
  chosenModel,
  consentBlocker,
  consentDetails,
  consentLines,
  consentTiming,
  gb,
  installNote,
  postSetup,
  readConsent,
  TERMS_LABEL,
  type ConsentModel,
  type DarkbloomConsent,
} from '@/lib/darkbloom-consent';
import { consentFor, keepEarningCopy } from '@/lib/setup-defaults';
import { forgetShared } from '@/lib/shared-get';
import { useSetupStepsAnswer } from './darkbloom-setup';

/** GET /api/darkbloom-setup/consent while `active`: read once, then again every 20 s (disk
 * space and the release can change while the screen is open). Mac only: the phone gets 404. */
export function useDarkbloomConsent(active: boolean) {
  const [consent, setConsent] = useState<DarkbloomConsent | null>(null),
    [error, setError] = useState(''),
    [loaded, setLoaded] = useState(false),
    [version, setVersion] = useState(0);
  useEffect(() => {
    if (!active) return;
    const control = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function read() {
      // The first read waits for Darkbloom's release and catalog (up to ~40 s).
      const request = new AbortController();
      const cancel = () => request.abort();
      control.signal.addEventListener('abort', cancel, { once: true });
      const deadline = setTimeout(cancel, 45000);
      let again = true;
      try {
        const response = await fetch('/api/darkbloom-setup/consent', {
          cache: 'no-store',
          signal: request.signal,
        });
        if (response.status === 404) {
          again = false; // not on this listener (the phone)
          return;
        }
        if (!response.ok)
          throw Error('BloomGauge couldn’t check Darkbloom’s latest release.');
        const value = readConsent(await response.json());
        if (!value) throw Error('Setup received an incomplete answer.');
        setConsent(value);
        setError('');
      } catch (e) {
        if (control.signal.aborted) return;
        setError(e instanceof Error ? e.message : 'Reconnecting…');
      } finally {
        clearTimeout(deadline);
        control.signal.removeEventListener('abort', cancel);
        if (!control.signal.aborted) {
          setLoaded(true);
          if (again) timer = setTimeout(read, 20000);
        }
      }
    }
    void read();
    return () => {
      control.abort();
      clearTimeout(timer);
    };
  }, [active, version]);
  const reload = useCallback(() => setVersion((n) => n + 1), []);
  return { consent, error, loaded, reload };
}

/** Sends the one consent. Resolves once the collector accepted it. */
export async function agreeToSetup(
  consent: DarkbloomConsent,
  model: ConsentModel | null,
  ticks: {
    openAtLogin: boolean;
    manager: boolean;
    keepLoaded: boolean;
    notifications: boolean;
  },
) {
  await postSetup(
    '/api/darkbloom-setup',
    agreeRequest(consent, model, ticks, crypto.randomUUID()),
  );
  forgetShared('/api/darkbloom-setup');
}

/** What BloomGauge will do, from the consent route: the only decision is the button. */
export function ConsentBlock({
  consent,
  modelId,
  onModel,
  disabled = false,
}: {
  consent: DarkbloomConsent;
  modelId: string | null;
  onModel: (id: string) => void;
  disabled?: boolean;
}) {
  const [changing, setChanging] = useState(false);
  const model = chosenModel(consent, modelId);
  const lines = consentLines(consent, model);
  const details = consentDetails(consent);
  return (
    <div className="darkbloom-consent" aria-label="What BloomGauge will do">
      <strong className="darkbloom-consent-title">
        {consent.needs.install
          ? 'Set up Darkbloom on this Mac'
          : 'Finish setting up Darkbloom'}
      </strong>
      <p className="darkbloom-consent-lead">BloomGauge will:</p>
      <ol>
        {lines.map((line) => (
          <li key={line.id}>
            {line.text}
            {line.id === 'model' && consent.models.length > 1 && (
              <>
                {' '}
                <button
                  type="button"
                  className="text-link darkbloom-change"
                  aria-expanded={changing}
                  disabled={disabled}
                  onClick={() => setChanging((v) => !v)}
                >
                  {changing ? 'Done' : 'Change'}
                </button>
              </>
            )}
            {line.id === 'start' && (
              <>
                {' '}
                <a
                  className="text-link"
                  href={consent.termsUrl}
                  target="_blank"
                  rel="noreferrer"
                >
                  {TERMS_LABEL}
                </a>
                .
              </>
            )}
          </li>
        ))}
      </ol>
      {changing && (
        <fieldset className="darkbloom-models" disabled={disabled}>
          <legend>Model</legend>
          {consent.models.map((m) => (
            <label key={m.id} className="setup-option">
              <input
                type="radio"
                name="darkbloom-model"
                checked={model?.id === m.id}
                onChange={() => onModel(m.id)}
              />
              <span>
                {m.name} · {gb(m.sizeGB)}
                {m.recommended ? ' · recommended' : ''}
                {m.downloaded ? ' · on this Mac' : ''}
              </span>
            </label>
          ))}
          <p className="darkbloom-models-note">
            BloomGauge recommends the model Macs like this one earn most with on
            a typical day. With the Manager on, it can switch later.
          </p>
        </fieldset>
      )}
      <p className="darkbloom-consent-note">{installNote(consent)}</p>
      <p className="darkbloom-consent-time">{consentTiming(consent, model)}</p>
      {details.length > 0 && (
        <details className="darkbloom-details">
          <summary>Details</summary>
          <dl>
            {details.map((d) => (
              <div key={d.label}>
                <dt>{d.label}</dt>
                <dd>
                  <code>{d.value}</code>
                </dd>
              </div>
            ))}
          </dl>
        </details>
      )}
    </div>
  );
}

/** Overview, for a Mac that didn't set Darkbloom up at first launch: the same consent, with
 * the two keep-earning lines that apply here, and the one button. */
export function OverviewConsentCard({ onAgreed }: { onAgreed: () => void }) {
  const { consent, error: readError, loaded } = useDarkbloomConsent(true);
  const [modelId, setModelId] = useState<string | null>(null),
    [manager, setManager] = useState(true),
    [keepLoaded, setKeepLoaded] = useState(true),
    [saving, setSaving] = useState(false),
    [error, setError] = useState('');
  // "See the setup steps" lands here (or on the read error in its place) once it shows.
  const answerRef = useSetupStepsAnswer();
  if (!loaded || !consent) {
    return readError ? (
      <p ref={answerRef} className="notice darkbloom-setup-memory">
        {readError}
      </p>
    ) : null;
  }
  const model = chosenModel(consent, modelId);
  const blocker = consentBlocker(consent, model);
  const managerOn = consent.available.manager && manager;
  return (
    <section
      ref={answerRef}
      className="panel darkbloom-setup"
      aria-labelledby="darkbloom-consent-title"
    >
      <div className="darkbloom-setup-heading">
        <div>
          <h2 id="darkbloom-consent-title">Get this Mac earning</h2>
        </div>
      </div>
      <ConsentBlock
        consent={consent}
        modelId={modelId}
        onModel={setModelId}
        disabled={saving}
      />
      {(consent.available.manager || consent.available.keepLoaded) && (
        <div className="darkbloom-consent-ticks">
          {consent.available.manager && (
            <label className="setup-option">
              <input
                type="checkbox"
                checked={manager}
                disabled={saving}
                onChange={(e) => setManager(e.target.checked)}
              />
              <span>
                {keepEarningCopy.manager.title}
                <small>{keepEarningCopy.manager.detail}</small>
              </span>
            </label>
          )}
          {consent.available.keepLoaded && (
            <label className="setup-option">
              <input
                type="checkbox"
                checked={keepLoaded}
                disabled={saving}
                onChange={(e) => setKeepLoaded(e.target.checked)}
              />
              <span>
                {keepEarningCopy.keepLoaded.title}
                <small>{keepEarningCopy.keepLoaded.detail}</small>
              </span>
            </label>
          )}
        </div>
      )}
      {blocker && <p className="notice darkbloom-setup-memory">{blocker}</p>}
      <div className="darkbloom-consent-actions">
        <p className="footnote">{consentFor(managerOn)}</p>
        <button
          type="button"
          className="setup-primary"
          disabled={saving || !!blocker}
          onClick={async () => {
            setSaving(true);
            setError('');
            try {
              await agreeToSetup(consent, model, {
                openAtLogin: false,
                manager: managerOn,
                keepLoaded,
                notifications: false,
              });
              onAgreed();
            } catch (e) {
              setError(
                e instanceof Error ? e.message : 'Setup couldn’t start.',
              );
            } finally {
              setSaving(false);
            }
          }}
        >
          {saving ? 'Starting…' : agreeAndSetUp}
          {saving ? <Check size={18} /> : <ArrowRight size={18} />}
        </button>
      </div>
      {error && (
        <p className="notice darkbloom-setup-memory" role="alert">
          {error}
        </p>
      )}
    </section>
  );
}
