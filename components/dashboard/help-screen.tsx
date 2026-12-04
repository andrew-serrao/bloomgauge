'use client';
// More › Help (beta 56; Andrew, Tue Oct 6): Actions first, then Troubleshooting, the Guide and
// About (BK Onboarding's HELP-GUIDE-PRIVACY-B56.md). Ids kept from earlier builds: #feedback
// (Help & feedback: the actions and App updates), #guide, #about; new: #troubleshooting.
// 1.62 polish: standard cards; Report a problem is the one filled button, the rest are rows.
// Activity log (event logging, Part B): a closed fold under Export my data, opened by its row.
import './help-privacy.css';
import { useAppNavigation } from './app-navigation';
import { GuardianWhy } from './optional-parts';
import { UpdateSettings } from './update-settings';
import { DarkbloomSignIn } from './darkbloom-signin';
import { SupportDiagnostics } from './support-diagnostics';
import { ExportData } from './export-data';
import { ActivityLog } from './activity-log';
import { Guide, Troubleshooting } from './guide';
import { AboutBloom } from './about-bloom';
import { LinkRow, NavRow, StdCard, StdRows } from './std-rows';
import { openSupportReport } from '@/lib/support-issues';
import { bloomgaugeChannelUrl, darkbloomSlackInviteUrl } from '@/lib/community';

/** Report a problem first, then rows: Why not earning? (builds that have it) · Activity log (opens
 * the fold below) · Ask in Slack ·
 * Join the Darkbloom Slack · Sign in to Darkbloom (only while the login is missing or
 * expired). App updates follows as its own card. The privacy switches are in More ›
 * Settings, so Help no longer points there (1.62 redesign spec). */
export function HelpActions() {
  const { navigate } = useAppNavigation();
  return (
    <StdCard title="Help & feedback" className="help-panel help-actions">
      <div className="help-action-buttons">
        <button
          type="button"
          className="action help-action-primary"
          onClick={() => openSupportReport('manual', 'help')}
        >
          Report a problem
        </button>
      </div>
      <StdRows foot>
        {GuardianWhy && (
          <NavRow
            label="Why not earning?"
            line="Each link Darkbloom checks before it pays."
            onClick={() => navigate('why')}
          />
        )}
        <NavRow
          label="Activity log"
          line="Everything BloomGauge did on this Mac."
          onClick={() => navigate('help#activity-log')}
        />
        <LinkRow
          label="Ask in Slack"
          line="Opens #bloomgauge in the Darkbloom Slack."
          href={bloomgaugeChannelUrl}
        />
        <LinkRow
          label="Join the Darkbloom Slack"
          line="Free. Join first if you’re not in it yet."
          href={darkbloomSlackInviteUrl}
        />
      </StdRows>
      <DarkbloomSignIn source="why" className="notice darkbloom-signin" />
    </StdCard>
  );
}

/** The whole screen, top to bottom. */
export function HelpScreen() {
  return (
    <>
      <section id="feedback" className="screen-section">
        <HelpActions />
        <UpdateSettings embedded />
        <ExportData />
        <ActivityLog />
      </section>
      <section id="troubleshooting" className="screen-section">
        <Troubleshooting>
          <SupportDiagnostics />
        </Troubleshooting>
      </section>
      <section id="guide" className="screen-section">
        <Guide />
      </section>
      <section id="about" className="screen-section">
        <AboutBloom />
      </section>
    </>
  );
}
