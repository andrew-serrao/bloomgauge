'use client';
import { useEffect, useRef, useState, type ReactNode } from 'react';
import { ArrowRight, Check, X } from 'lucide-react';
import { BloomMark } from './bloom-mark';
import {
  macOSMajor,
  macRequirements,
  type RequirementStatus,
} from '@/lib/setup-requirements';
import {
  loginItemNote,
  sendSetup,
  setupBridge,
  type LoginItemState,
} from '@/lib/setup-bridge';
import {
  consentFor,
  usageDataLine,
  setUpAnyway,
  setUpAnywayNote,
  darkbloomCheck,
  finishPlan,
  keepEarningCopy,
  keepLoadedOffer,
  laterNote,
  SETUP_PRIVACY_URL,
  setupButtonLabel,
  updateFirst,
  updateFirstNoteFor,
  keepLoadedDetailFor,
  type KeepLoadedOffer,
} from '@/lib/setup-defaults';
import { BASE_REWARD_NOTICE_27, NEW_SETUP_REQUIRES_27 } from '@/lib/macos27';
import {
  agreement,
  backLabel,
  changeLabel,
  earningsLink,
  chooserNew,
  chooserTitle,
  chooserViewer,
  doneLabel,
  EXISTING_PROVIDER_KEEP_EARNING_TICKED,
  existingButton,
  existingHistoryLine,
  existingOptionsLine,
  existingOptionsLineOn,
  existingProviderPress,
  existingStatusLine,
  existingTitle,
  flowCountInputs,
  locationStep,
  moveFailed,
  setupFlow,
  signInLabel,
  viewerBody,
  viewerConnect,
  viewerDefaultName,
  viewerFields,
  viewerHelp,
  viewerIneligible,
  viewerSkip,
  viewerTitle,
  watchNotOpened,
  whyLabel,
  type SetupFlow,
} from '@/lib/setup-flow';
import { modelLabel } from '@/lib/model-label';
import { setupEarningsText } from '@/lib/earnings-feed';
// The pasted address as an origin with its port, whatever path came with it (lib/phone-access).
import { normalizeOrigin } from '@/lib/phone-access';
import { sharedGet } from '@/lib/shared-get';
import {
  bloomgaugeChannelUrl,
  darkbloomSlackInviteUrl,
  setupCommunityCopy,
} from '@/lib/community';
import {
  agreeAndSetUp,
  chosenModel,
  consentBlocker,
  diskShortfall,
  setsUpDarkbloom,
} from '@/lib/darkbloom-consent';
import { postSignIn, startRequest } from '@/lib/darkbloom-signin';
import {
  checkResult,
  mainButton,
  readSetupCountsView,
  sendSetupCounts,
  setupCountsCopy,
  type CountsBody,
  type CountsButton,
  type SetupCountsView,
} from '@/lib/setup-counts';
import { UpdateSettings } from './update-settings';
import { SoftwareUpdate } from './software-update';
import { BaseRewardSetupLine } from './macos27';
import { GuardianWhy } from './optional-parts';
import { TourSetupStep } from './tour';
import { PhoneSetupStep } from './phone-setup';
import { useAppLocation } from './update-notice';
import {
  agreeToSetup,
  ConsentBlock,
  useDarkbloomConsent,
} from './darkbloom-consent';
import {
  observeSupportCondition,
  recordSupportIssue,
  setSupportContext,
} from '@/lib/support-issues';
import { useSetupTourStep } from '@/lib/tour-store';
import { phoneStepWanted } from '@/lib/phone-setup';
import { usePhoneFacts } from '@/lib/phone-setup-store';

type Setup = {
  completed: boolean;
  localOnly: boolean;
  compatible?: boolean;
  macOS?: string;
  architecture?: string;
  chip?: string;
  memoryGB?: number;
  providerInstalled?: boolean;
  loginPresent?: boolean;
  earningsConnected?: boolean;
  earningsConnection?: {
    status: string;
    detail: string;
    /** Failing on Darkbloom's side (native/setup.py): lib/earnings-feed's words. */
    darkbloomSide?: boolean;
  };
  providerOnline?: boolean;
  /** The served model's id while Darkbloom runs one (flow A's status line). */
  providerModel?: string;
  mode?: string;
  /** The isolated setup preview: Darkbloom setup is shown, never started. */
  preview?: boolean;
  /** A test build (native/installation.py test_build): it shares no usage data. */
  testBuild?: boolean;
};

/** Darkbloom's Terms, for the agreement line outside in-app setup (the consent route's
 * default; lib/darkbloom-consent readConsent). */
const DARKBLOOM_TERMS_URL = 'https://darkbloom.dev/terms.html';

/** Turns on Keep my model loaded through guardian_idle's own on-path (it waits for Darkbloom). */
async function turnOnKeepLoaded() {
  const response = await fetch('/api/optimizer/control', {
    method: 'POST',
    cache: 'no-store',
    signal: AbortSignal.timeout(8000),
    headers: {
      'Content-Type': 'application/json',
      'X-Bloom-Action': 'optimizer',
    },
    body: JSON.stringify({
      action: 'keep-loaded',
      requestId: crypto.randomUUID(),
      enabled: true,
    }),
  });
  if (!response.ok) throw Error('Keep my model loaded was not saved.');
}

/** Flow C's Connect: the same My Macs add (POST /api/machines, native/machines.py). */
async function connectMac(name: string, url: string) {
  const response = await fetch('/api/machines', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'X-Bloom-Action': 'machines',
    },
    body: JSON.stringify({ action: 'add', name, url }),
    signal: AbortSignal.timeout(12000),
  });
  const value = (await response.json().catch(() => null)) as {
    saved?: boolean;
    error?: string;
  } | null;
  if (!response.ok || value?.saved !== true)
    throw Error(
      typeof value?.error === 'string'
        ? value.error
        : 'Could not connect that Mac. Check the address and try again.',
    );
}

/** First launch, as separate flows (lib/setup-flow.ts): step 0 when the app runs from outside
 * Applications; then, by detection, A (Darkbloom is on this Mac: one short screen, one press,
 * nothing in Darkbloom changes), a chooser between B (BloomGauge sets Darkbloom up: today's
 * screen, text, button, consent, Getting ready and setup counts, unchanged; Andrew, Oct 5:
 * fewer words is for the app, not setup) and C (watch another Mac), or C directly on a Mac
 * that can't earn. Nothing touches Darkbloom before a press. */
export function FirstLaunch({ children }: { children: ReactNode }) {
  const [data, setData] = useState<Setup | null>(null),
    [error, setError] = useState(''),
    [saving, setSaving] = useState(false);
  const [openAtLogin, setOpenAtLogin] = useState(true),
    [loginState, setLoginState] = useState<LoginItemState | null>(null),
    [keepLoaded, setKeepLoaded] = useState<KeepLoadedOffer | null>(null),
    // null: the flow's default (ticked for a new provider; flow A's constant for an existing
    // one) until the person changes it under Change.
    [keepLoadedTicked, setKeepLoadedTicked] = useState<boolean | null>(null),
    [managerTicked, setManagerTicked] = useState<boolean | null>(null),
    [modelId, setModelId] = useState<string | null>(null);
  // The chooser's pick (no Darkbloom on a Mac that can earn), Change and Why? open or not.
  // "Set up on macOS 26 anyway" pressed: its line and the agree button show (BK Onboarding).
  const [anyway, setAnyway] = useState(false);
  const [pick, setPick] = useState<'new' | 'viewer' | null>(null),
    [changing, setChanging] = useState(false),
    [why, setWhy] = useState(false);
  // Step 0: "Not now" keeps today's Overview notice; "Move and reopen" asks the app.
  const location = useAppLocation();
  const [stayHere, setStayHere] = useState(false),
    [moving, setMoving] = useState(false);
  // Flow C's fields.
  const [macName, setMacName] = useState(''),
    [macUrl, setMacUrl] = useState(''),
    // Flow C: the Mac is in My Macs but its dashboard couldn't open here; Continue finishes
    // setup without adding it again.
    [watchFailed, setWatchFailed] = useState(false);
  // Anonymous setup counts: one more pre-ticked line, on a new install only
  // (native/setup_counts.py). Nothing is sent before a press on this screen with it ticked.
  const [counts, setCounts] = useState<SetupCountsView | null>(null),
    [countsTicked, setCountsTicked] = useState(true);
  const countedChecks = useRef('');
  // One request at a time, in order: an untick always reaches the collector before what
  // follows it.
  const countsChain = useRef<Promise<unknown>>(Promise.resolve());
  const sendCounts = (body: CountsBody) => {
    countsChain.current = countsChain.current.then(() => sendSetupCounts(body));
  };
  // Set once the collector accepted "Agree and set up": a retry of the rest never agrees twice.
  const agreed = useRef(false);
  const app = typeof window !== 'undefined' && !!setupBridge();
  useEffect(() => {
    const control = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function read() {
      const request = new AbortController();
      const cancel = () => request.abort();
      control.signal.addEventListener('abort', cancel, { once: true });
      const deadline = setTimeout(() => request.abort(), 12000);
      try {
        const response = await fetch('/api/setup', {
          signal: request.signal,
          cache: 'no-store',
        });
        if (!response.ok) throw Error('Setup could not connect to BloomGauge.');
        const result = (await response.json()) as Setup;
        if (
          !result ||
          typeof result.completed !== 'boolean' ||
          typeof result?.localOnly !== 'boolean'
        )
          throw Error('Setup received an incomplete response.');
        observeSupportCondition('connection', 'setup', false);
        if (!result.completed) {
          setSupportContext('setup');
          if (
            result.loginPresent &&
            result.earningsConnection?.status === 'sign_in_required'
          )
            recordSupportIssue('setup', 'setup');
        }
        setData((previous) => (previous?.completed ? previous : result));
        setError('');
        if (!result.completed) timer = setTimeout(read, 5000);
      } catch (e) {
        if (!control.signal.aborted) {
          observeSupportCondition('connection', 'setup', true);
          setError(e instanceof Error ? e.message : 'Reconnecting…');
          timer = setTimeout(read, 5000);
        }
      } finally {
        clearTimeout(deadline);
        control.signal.removeEventListener('abort', cancel);
      }
    }
    void read();
    return () => {
      control.abort();
      clearTimeout(timer);
      observeSupportCondition('connection', 'setup', false);
    };
  }, []);
  const setupOpen = !!data && !data.completed && !data.localOnly;
  // Step 0 first (Applications); then, for a new Mac, the tour as a recommended step with Skip
  // (lib/tour-store.ts useSetupTourStep: asked once), and only then the flows below.
  const step0 = setupOpen && app ? locationStep(location, stayHere) : null;
  const tourStep = useSetupTourStep(setupOpen && !step0);
  // The last step (1.62), once BloomGauge's own setup is done: see "Set up on your phone"
  // (components/dashboard/phone-setup.tsx). The Mac is read while setup is open, so the answer is
  // there when the main button is pressed; `phoneAfter` keeps the step up after `completed`.
  const phoneFacts = usePhoneFacts(setupOpen && !data?.preview);
  const [phoneAfter, setPhoneAfter] = useState(false);
  useEffect(() => {
    if (!setupOpen) return;
    let cancelled = false;
    // Open at Login's current state, from the app (nothing outside it).
    void sendSetup('status').then((reply) => {
      if (!cancelled && reply) setLoginState(reply.openAtLogin);
    });
    // Keep my model loaded exists only in builds with it (GET /api/optimizer/control).
    sharedGet('/api/optimizer/control', 2500)
      .then((value) => {
        if (!cancelled) setKeepLoaded(keepLoadedOffer(value));
      })
      .catch(() => {
        /* No setting to offer. */
      });
    // The counts line shows only where the collector says this install counts.
    void (async () => {
      for (let attempt = 0; attempt < 3 && !cancelled; attempt++) {
        const view = await readSetupCountsView(AbortSignal.timeout(8000));
        if (cancelled) return;
        if (view) {
          setCounts(view);
          setCountsTicked(view.on);
          return;
        }
        await new Promise((resolve) => setTimeout(resolve, 3000));
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [setupOpen]);
  // NEW_SETUP_REQUIRES_27 (lib/macos27.ts): a new provider needs macOS 27; below it the
  // check fails, the chooser stays and Software Update is flow B's main button.
  const checks = data
    ? macRequirements(
        {
          architecture: data.architecture,
          chip: data.chip,
          macOS: data.macOS,
          memoryGB: data.memoryGB,
          darkbloomInstalled: data.providerInstalled,
        },
        { requires27: NEW_SETUP_REQUIRES_27 },
      )
    : null;
  const canEarn = checks?.canEarn ?? true;
  // Detection picks the flow (lib/setup-flow.ts); the chooser's pick fills in B or C.
  const route = setupOpen
    ? setupFlow({ darkbloomInstalled: !!data?.providerInstalled, canEarn })
    : null;
  const flow: SetupFlow | null = route === 'chooser' ? pick : route;
  const existing = flow === 'existing';
  // Flow A: unticked by default (watch only); new providers: ticked, as today.
  const defaultTicked = existing ? EXISTING_PROVIDER_KEEP_EARNING_TICKED : true;
  const managerWanted = managerTicked ?? defaultTicked;
  const keepLoadedWanted = keepLoadedTicked ?? defaultTicked;
  const managerOn = canEarn && managerWanted;
  const primaryUpdate =
    !!checks && updateFirst(checks.softwareUpdate, !!data?.providerInstalled);
  // BloomGauge sets Darkbloom up itself on a Mac that passes every check (macOS 27 or later:
  // below that, the update comes first), and only in flow B.
  const offerSetup =
    setupOpen && !!checks && checks.canEarn && checks.softwareUpdate === null;
  const {
    consent,
    loaded: consentLoaded,
    error: consentError,
    reload: reloadConsent,
  } = useDarkbloomConsent(setupOpen && (offerSetup || route === 'existing'));
  const inApp = flow === 'new' && offerSetup && setsUpDarkbloom(consent);
  const waitingForConsent =
    flow === 'new' && offerSetup && !consentLoaded && !consentError;
  const model = inApp && consent ? chosenModel(consent, modelId) : null;
  const blocker = inApp && consent ? consentBlocker(consent, model) : null;
  // Below macOS 27 the quiet way on names this Mac's macOS; its press shows the agree button.
  const anywayConfirm = existing ? existingButton : setupButtonLabel;
  const agreeLabel = primaryUpdate
    ? setUpAnyway(macOSMajor(data?.macOS))
    : inApp
      ? agreeAndSetUp
      : existing
        ? existingButton
        : setupButtonLabel;
  // The requirement checks as counts, queued in the collector until a ticked press. The disk
  // check is known once the consent shows what setup would download.
  const diskShort = !offerSetup
    ? false
    : waitingForConsent
      ? null
      : !!consent && inApp && diskShortfall(consent, model) != null;
  const checksResult =
    counts?.available && countsTicked && checks
      ? checkResult(checks.rows, diskShort)
      : null;
  useEffect(() => {
    const key = checksResult ? JSON.stringify(checksResult) : '';
    if (key === countedChecks.current) return;
    countedChecks.current = key;
    if (checksResult) sendCounts({ action: 'checks', ...checksResult });
  });
  /** A press on this screen, with the counts line as it is (best-effort; nothing waits). */
  function countPress(button: CountsButton) {
    if (counts?.available)
      sendCounts({ action: 'press', button, on: countsTicked });
  }
  async function finish() {
    countPress(
      mainButton(
        flowCountInputs(flow ?? 'new', { inApp, canEarn, primaryUpdate }),
      ),
    );
    setSaving(true);
    setError('');
    const viewer = flow === 'viewer';
    try {
      // Flow A: BloomGauge's own setup completes and nothing in Darkbloom changes (no in-app
      // setup; Manager and Keep my model loaded only as ticked under Change).
      const press = existing
        ? existingProviderPress({
            managerTicked: managerOn,
            keepLoadedTicked: keepLoadedWanted,
          })
        : null;
      // "Agree and set up": the one consent goes first, exactly as shown (model, release,
      // ticks). If Darkbloom's release changed meanwhile, nothing starts and the screen
      // shows the new one.
      if (inApp && consent && !agreed.current && !data?.preview && !press) {
        await agreeToSetup(consent, model, {
          openAtLogin: openAtLogin || loginState === 'on',
          manager: managerOn,
          keepLoaded: keepLoadedWanted || !!keepLoaded?.on,
          notifications: true,
        });
        agreed.current = true;
      }
      // The main button is the consent: no separate checkbox.
      const response = await fetch('/api/setup', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-Bloom-Action': 'setup',
        },
        // Manager on (ticked by default for a new provider): the collector turns it on now if
        // Darkbloom is serving a model, else the first time this Mac serves
        // (native/setup_manager.py). Off: nothing, ever.
        // Flow C (a Mac that only watches): nothing is turned on, here or below.
        body: JSON.stringify({
          action: 'complete',
          understood: true,
          manager: viewer ? false : managerOn,
          flow: flow ?? 'new',
        }),
        signal: AbortSignal.timeout(12000),
      });
      const result = (await response.json()) as {
        completed?: boolean;
        error?: string;
      };
      if (!response.ok || result?.completed !== true)
        throw Error(result?.error || 'Could not finish setup.');
      // The same press turns on what stayed ticked. None of it holds up the dashboard for
      // long, and a setting that fails stays reachable where it always is.
      const plan = finishPlan({
        app,
        loginState,
        openAtLogin,
        // In-app setup turns Keep my model loaded on itself, before Darkbloom's first start.
        keepLoaded: canEarn && !inApp && !viewer ? keepLoaded : null,
        keepLoadedTicked: press ? press.keepLoaded : keepLoadedWanted,
      });
      await Promise.allSettled([
        plan.native && !viewer ? sendSetup('finish', plan.native, 4000) : null,
        // Quietly best-effort: it stays one tick away in Control → Now.
        plan.keepLoaded ? turnOnKeepLoaded() : null,
      ]);
      // A Mac that only watches another (flow C) has nothing to set up on a phone.
      setPhoneAfter(!viewer && phoneStepWanted(phoneFacts, !!data?.preview));
      setData((d) => (d ? { ...d, completed: true } : d));
    } catch (e) {
      recordSupportIssue('setup', 'setup');
      if (inApp && !agreed.current) reloadConsent(); // e.g. a newer release: show it
      setError(e instanceof Error ? e.message : 'Could not finish setup.');
    } finally {
      setSaving(false);
    }
  }
  /** Flow A, not signed in: starts Darkbloom's sign-in (the beta 48 button), then opens the
   * dashboard, where the code to check shows. Only this press touches Darkbloom. */
  async function signIn() {
    setSaving(true);
    setError('');
    try {
      if (!data?.preview) await postSignIn(startRequest(crypto.randomUUID()));
    } catch (e) {
      setSaving(false);
      setError(e instanceof Error ? e.message : 'Could not start signing in.');
      return;
    }
    await finish();
  }
  /** Flow C's Connect: adds the Mac (My Macs' add), finishes setup, then asks the app to show
   * that Mac's own dashboard in this window as home (App.swift startWatching). In a browser,
   * or an older app, the dashboard opens here with the Mac in My Macs. */
  async function connect() {
    setSaving(true);
    setError('');
    const name = macName.trim() || viewerDefaultName;
    const url = normalizeOrigin(macUrl);
    try {
      await connectMac(name, url);
    } catch (e) {
      setSaving(false);
      setError(e instanceof Error ? e.message : 'Could not connect that Mac.');
      return;
    }
    // Watch before finishing: finish() closes this screen, so a message set after it is
    // never seen. A Mac that couldn't open here keeps setup open with Continue.
    if (!data?.preview && app) {
      const reply = await sendSetup('watch', { url, name }, 8000);
      if (!reply?.watching) {
        setSaving(false);
        setWatchFailed(true);
        setError(watchNotOpened(name));
        return;
      }
    }
    await finish();
  }
  /** Step 0's button: the app copies itself into Applications and reopens from there. */
  async function move() {
    setMoving(true);
    setError('');
    const reply = await sendSetup('move-to-applications', {}, 30000);
    if (!reply?.moved) {
      setMoving(false);
      setError(moveFailed);
    }
    // Moved: the app quits and reopens from Applications; this window goes with it.
  }
  if (data?.completed && !phoneAfter) return <>{children}</>;
  const status = data
    ? existingStatusLine({
        online: !!data.providerOnline,
        model: data.providerModel ? modelLabel(data.providerModel) : '',
        loginPresent: !!data.loginPresent,
        unverified: consent?.mode === 'leave-alone',
      })
    : null;
  // Flow B's Darkbloom rows, as today (before sign-in one row, not two pending dots).
  const darkbloom = darkbloomCheck({
    installed: !!data?.providerInstalled,
    online: !!data?.providerOnline,
    loginPresent: !!data?.loginPresent,
    earningsConnected: !!data?.earningsConnected,
    inApp,
    canEarn,
    // Below macOS 27 the update comes first; BloomGauge's own setup follows it (no command).
    afterUpdate: primaryUpdate,
  });
  const problemRows = checks
    ? checks.rows.filter((row) => row.status !== 'good')
    : [];
  const termsHref = (inApp && consent?.termsUrl) || DARKBLOOM_TERMS_URL;
  const changeButton = (
    <button
      type="button"
      className="text-link setup-change"
      aria-expanded={changing}
      disabled={saving}
      onClick={() => setChanging((v) => !v)}
    >
      {changing ? doneLabel : changeLabel}
    </button>
  );
  // The keep-earning lines, the counts line and updates: on flow B's screen as today, and
  // behind Change on flow A's.
  const keepFieldset = (
    <fieldset className="setup-keep">
      <legend>{keepEarningCopy.heading}</legend>
      {app && loginState !== 'preview' && (
        <label className="setup-option">
          <input
            type="checkbox"
            checked={openAtLogin || loginState === 'on'}
            disabled={saving || loginState === 'on'}
            onChange={(e) => setOpenAtLogin(e.target.checked)}
          />
          <span>
            {keepEarningCopy.openAtLogin.title}
            {loginState === 'on' ? ' · on' : ''}
            <small>{keepEarningCopy.openAtLogin.detail}</small>
          </span>
        </label>
      )}
      {app && loginState === 'preview' && (
        <label className="setup-option">
          <input type="checkbox" checked disabled />
          <span>
            {keepEarningCopy.openAtLogin.title}
            <small>
              {keepEarningCopy.openAtLogin.detail} {loginItemNote('preview')}
            </small>
          </span>
        </label>
      )}
      {canEarn && (
        <label className="setup-option">
          <input
            type="checkbox"
            checked={managerWanted}
            disabled={saving}
            onChange={(e) => setManagerTicked(e.target.checked)}
          />
          <span>
            {keepEarningCopy.manager.title}
            <small>{keepEarningCopy.manager.detail}</small>
          </span>
        </label>
      )}
      {keepLoaded && canEarn && (
        <label className="setup-option">
          <input
            type="checkbox"
            checked={keepLoadedWanted || keepLoaded.on}
            disabled={saving || keepLoaded.on}
            onChange={(e) => setKeepLoadedTicked(e.target.checked)}
          />
          <span>
            {keepEarningCopy.keepLoaded.title}
            {keepLoaded.on ? ' · on' : ''}
            <small>{keepLoadedDetailFor(BASE_REWARD_NOTICE_27)}</small>
          </span>
        </label>
      )}
      {app && (
        <p className="setup-option-note">{keepEarningCopy.notifications}</p>
      )}
      {counts?.available && (
        <label className="setup-option">
          <input
            type="checkbox"
            checked={countsTicked}
            disabled={saving}
            onChange={(e) => {
              const on = e.target.checked;
              setCountsTicked(on);
              // Unticked: the collector clears what it queued, at once.
              sendCounts({ action: 'set', on });
            }}
          />
          <span>
            {setupCountsCopy.title}
            <small>{setupCountsCopy.detail}</small>
          </span>
        </label>
      )}
      <UpdateSettings onboarding />
    </fieldset>
  );
  const options = changing && (
    <>
      {keepFieldset}
      <p className="setup-option-note">{consentFor(managerOn)}</p>
    </>
  );
  // Flows A and C: the one short agreement line. Flow B keeps today's consent paragraph.
  const agreementLine = (
    <p className="setup-consent-line setup-agreement">
      {agreement.lead}{' '}
      <a
        className="text-link"
        href={termsHref}
        target="_blank"
        rel="noreferrer"
      >
        {agreement.terms}
      </a>
      . {!data?.testBuild && agreement.usage}{' '}
      <a
        className="text-link"
        href={SETUP_PRIVACY_URL}
        target="_blank"
        rel="noreferrer"
      >
        {agreement.privacy} ↗
      </a>
    </p>
  );
  const mainAction = primaryUpdate ? (
    <div className="setup-actions-update">
      <SoftwareUpdate tone="primary" onPress={() => countPress('update')} />
      {anyway ? (
        <>
          <p className="setup-anyway-note" aria-live="polite">
            {setUpAnywayNote}
          </p>
          <button
            type="button"
            className="secondary-button setup-anyway"
            disabled={saving}
            onClick={() => void finish()}
          >
            {saving ? 'Saving…' : anywayConfirm}
          </button>
        </>
      ) : (
        <button
          type="button"
          className="text-link setup-continue"
          disabled={saving}
          onClick={() => setAnyway(true)}
        >
          {agreeLabel}
        </button>
      )}
    </div>
  ) : (
    <button
      className="setup-primary"
      disabled={saving || waitingForConsent || !!blocker}
      onClick={() => void finish()}
    >
      {saving
        ? inApp
          ? 'Starting…'
          : 'Saving…'
        : waitingForConsent
          ? 'Checking…'
          : agreeLabel}
      <ArrowRight size={18} />
    </button>
  );
  return (
    <main className="setup-shell">
      <div className="setup-brand">
        <BloomMark size={32} /> BloomGauge <span>FOR MAC · PRIVATE BETA</span>
      </div>
      <section className="setup-card" aria-label="Set up BloomGauge">
        {phoneAfter ? (
          <PhoneSetupStep
            preview={!!data?.preview}
            linkAvailable={!!data?.preview || !!phoneFacts?.browserAvailable}
            onClose={() => setPhoneAfter(false)}
          />
        ) : !data ? (
          <>
            <h1>Getting BloomGauge ready.</h1>
            <p>Checking the local service on your Mac…</p>
          </>
        ) : data.localOnly ? (
          <>
            <h1>Start on your Mac.</h1>
            <p>
              Open BloomGauge on the Mac to finish setup. Your account
              connection stays on that device.
            </p>
          </>
        ) : step0 ? (
          <>
            <h1>{step0.title}</h1>
            <p>{step0.body}</p>
            <div className="setup-actions">
              <button
                type="button"
                className="text-link setup-continue"
                disabled={moving}
                onClick={() => setStayHere(true)}
              >
                {step0.later}
              </button>
              <button
                className="setup-primary"
                disabled={moving}
                onClick={() => void move()}
              >
                {moving ? 'Moving…' : step0.button}
                <ArrowRight size={18} />
              </button>
            </div>
          </>
        ) : tourStep.show ? (
          <TourSetupStep
            guardian={GuardianWhy !== null}
            onStart={tourStep.start}
            onSkip={tourStep.skip}
          />
        ) : flow === null ? (
          <>
            <h1>{chooserTitle}</h1>
            <div className="setup-choices">
              <button
                type="button"
                className="setup-choice"
                onClick={() => setPick('new')}
              >
                <strong>{chooserNew.title}</strong>
                <span>{chooserNew.detail}</span>
              </button>
              <button
                type="button"
                className="setup-choice"
                onClick={() => setPick('viewer')}
              >
                <strong>{chooserViewer.title}</strong>
                <span>{chooserViewer.detail}</span>
              </button>
            </div>
          </>
        ) : flow === 'existing' ? (
          <>
            <h1>{existingTitle}</h1>
            <p className="setup-status">
              {status?.text}
              {status?.signIn && (
                <>
                  {' '}
                  <button
                    type="button"
                    className="text-link"
                    disabled={saving}
                    onClick={() => void signIn()}
                  >
                    {signInLabel}
                  </button>
                </>
              )}
            </p>
            {/* Darkbloom 0.9.18: no base reward below macOS 27, when BK Guardian says so and
                BASE_REWARD_NOTICE_27 is on (components/dashboard/macos27.tsx). */}
            <BaseRewardSetupLine active={setupOpen} macOS={data.macOS} />
            <p className="setup-option-note">{existingHistoryLine}</p>
            {/* An unverified Darkbloom is watched only (BK Onboarding): no options, no Change. */}
            {!(consent?.mode === 'leave-alone') && (
              <p className="setup-options-line">
                {managerOn || (keepLoadedWanted && !!keepLoaded)
                  ? existingOptionsLineOn
                  : existingOptionsLine}{' '}
                {changeButton}
              </p>
            )}
            {!(consent?.mode === 'leave-alone') && options}
            {agreementLine}
            <div className="setup-actions">
              <span />
              {mainAction}
            </div>
          </>
        ) : flow === 'new' ? (
          <>
            <div className="eyebrow">SETUP</div>
            <h1>Get this Mac earning.</h1>
            <p>
              BloomGauge shows your Darkbloom earnings and keeps this Mac
              serving. Your history stays on this Mac.{' '}
              <a
                className="text-link"
                href={earningsLink.href}
                target="_blank"
                rel="noreferrer"
              >
                {earningsLink.label} ↗
              </a>
            </p>
            <MacChecks checks={checks!} inlineUpdate={!primaryUpdate} />
            <div className="setup-checks">
              <CheckRow
                good={darkbloom.good}
                title="Darkbloom"
                detail={
                  waitingForConsent
                    ? 'Checking Darkbloom’s latest release…'
                    : darkbloom.detail
                }
                link={waitingForConsent ? undefined : darkbloom.link}
              />
              {darkbloom.showEarnings && (
                <CheckRow
                  good={!!data.earningsConnected}
                  title="Confirmed earnings"
                  detail={
                    setupEarningsText(data.earningsConnection) ||
                    (data.earningsConnected
                      ? 'Connected to your existing Darkbloom login.'
                      : 'Login found. Checking the earnings connection…')
                  }
                />
              )}
            </div>
            {inApp && consent && (
              <ConsentBlock
                consent={consent}
                modelId={modelId}
                onModel={setModelId}
                disabled={saving}
              />
            )}
            {keepFieldset}
            <p className="setup-consent-line">
              {consentFor(managerOn)} {!data.testBuild && usageDataLine}{' '}
              <a
                className="text-link"
                href={SETUP_PRIVACY_URL}
                target="_blank"
                rel="noreferrer"
              >
                Privacy notice ↗
              </a>
            </p>
            <div className="setup-actions">
              <p className="footnote">
                {primaryUpdate
                  ? updateFirstNoteFor(NEW_SETUP_REQUIRES_27)
                  : laterNote}
                {route === 'chooser' && (
                  <>
                    {' '}
                    <button
                      type="button"
                      className="text-link setup-continue"
                      disabled={saving}
                      onClick={() => setPick(null)}
                    >
                      {backLabel}
                    </button>
                  </>
                )}
              </p>
              {mainAction}
            </div>
            {blocker && (
              <p className="notice setup-blocker" role="status">
                {blocker}
              </p>
            )}
          </>
        ) : (
          <>
            <h1>{viewerTitle}</h1>
            {!canEarn && (
              <>
                <p className="setup-options-line">
                  {viewerIneligible}{' '}
                  <button
                    type="button"
                    className="text-link setup-change"
                    aria-expanded={why}
                    onClick={() => setWhy((v) => !v)}
                  >
                    {why ? doneLabel : whyLabel}
                  </button>
                </p>
                {why && (
                  <div
                    className="setup-checks"
                    aria-label="What Darkbloom needs"
                  >
                    {problemRows.map((row) => (
                      <CheckRow
                        key={row.id}
                        status={row.status}
                        title={row.title}
                        detail={row.detail}
                        link={row.link}
                      />
                    ))}
                    {checks?.softwareUpdate && (
                      <SoftwareUpdate
                        required={checks.softwareUpdate === 'required'}
                      />
                    )}
                  </div>
                )}
              </>
            )}
            <p>{viewerBody}</p>
            <form
              className="mac-add-form setup-connect"
              onSubmit={(e) => {
                e.preventDefault();
                void (watchFailed ? finish() : connect());
              }}
            >
              <label>
                Address
                <input
                  type="url"
                  value={macUrl}
                  onChange={(e) => setMacUrl(e.target.value)}
                  maxLength={220}
                  placeholder={viewerFields.address}
                  autoComplete="off"
                  spellCheck={false}
                  disabled={saving}
                />
              </label>
              <label>
                Name (optional)
                <input
                  value={macName}
                  maxLength={48}
                  onChange={(e) => setMacName(e.target.value)}
                  placeholder={viewerFields.name}
                  autoComplete="off"
                  disabled={saving}
                />
              </label>
              <button
                className="setup-primary"
                disabled={saving || !macUrl.trim()}
              >
                {saving ? 'Checking…' : watchFailed ? 'Continue' : viewerConnect}
                <ArrowRight size={18} />
              </button>
            </form>
            <p className="footnote">
              {viewerHelp.lead}{' '}
              <a
                className="text-link"
                href={viewerHelp.href}
                target="_blank"
                rel="noreferrer"
              >
                {viewerHelp.label} ↗
              </a>
            </p>
            {agreementLine}
            <div className="setup-actions">
              {route === 'chooser' ? (
                <button
                  type="button"
                  className="text-link setup-continue"
                  disabled={saving}
                  onClick={() => setPick(null)}
                >
                  {backLabel}
                </button>
              ) : (
                <span />
              )}
              <button
                type="button"
                className="text-link setup-continue"
                disabled={saving}
                onClick={() => void finish()}
              >
                {saving ? 'Saving…' : viewerSkip}
              </button>
            </div>
          </>
        )}
        {error && (
          <p className="notice" role="alert">
            {error}
          </p>
        )}
      </section>
      <p className="setup-footer">
        Independent companion for Darkbloom. Your account and history stay on
        this Mac. {setupCommunityCopy.lead}{' '}
        <a
          className="text-link"
          href={darkbloomSlackInviteUrl}
          target="_blank"
          rel="noopener noreferrer"
        >
          {setupCommunityCopy.invite}
        </a>{' '}
        {setupCommunityCopy.middle}{' '}
        <a
          className="text-link"
          href={bloomgaugeChannelUrl}
          target="_blank"
          rel="noopener noreferrer"
        >
          {setupCommunityCopy.channel}
        </a>
      </p>
    </main>
  );
}

/** Can this Mac earn with Darkbloom? Chip, memory and macOS, with Software Update below 27. */
function MacChecks({
  checks,
  inlineUpdate,
}: {
  checks: ReturnType<typeof macRequirements>;
  /** Software Update under the macOS check (not when it is the main button). */
  inlineUpdate: boolean;
}) {
  return (
    <>
      <div className="setup-checks" aria-label="What Darkbloom needs">
        {checks.rows.map((row) => (
          <CheckRow
            key={row.id}
            status={row.status}
            title={row.title}
            detail={row.detail}
            link={row.link}
            need={row.need}
          />
        ))}
      </div>
      {checks.softwareUpdate && inlineUpdate && (
        <SoftwareUpdate required={checks.softwareUpdate === 'required'} />
      )}
    </>
  );
}

function CheckRow({
  good,
  status,
  title,
  detail,
  link,
  need,
}: {
  good?: boolean;
  status?: RequirementStatus;
  title: string;
  detail: string;
  /** After the detail, or (`inline`) in place of its label inside the detail. */
  link?: { href: string; label: string; inline?: boolean };
  /** The requirement, as a chip beside the title ("macOS 27 or later"). */
  need?: string;
}) {
  const state = status ?? (good ? 'good' : 'pending');
  const anchor = link && (
    <a
      className="text-link"
      href={link.href}
      target="_blank"
      rel="noreferrer"
    >
      {link.label} ↗
    </a>
  );
  const at = link?.inline ? detail.indexOf(link.label) : -1;
  return (
    <div className="setup-check">
      <span
        className={state === 'unknown' || state === 'warn' ? 'pending' : state}
      >
        {state === 'good' ? (
          <Check size={16} />
        ) : state === 'bad' ? (
          <X size={16} />
        ) : state === 'warn' ? (
          <span>!</span>
        ) : (
          <span>·</span>
        )}
      </span>
      <div>
        <strong>
          {title}
          {need && <span className="setup-need">{need}</span>}
        </strong>
        {at >= 0 ? (
          <p>
            {detail.slice(0, at)}
            {anchor}
            {detail.slice(at + link!.label.length)}
          </p>
        ) : (
          <p>
            {detail}
            {link && !link.inline && <> {anchor}</>}
          </p>
        )}
      </div>
    </div>
  );
}
