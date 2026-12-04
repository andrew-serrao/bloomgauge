'use client';
import { useEffect, useState } from 'react';
import { bloomGitHubRepo } from '@/lib/website-links';
import { appTitle, validReleaseNotes, type ReleaseNotes } from '@/lib/release-notes';
import { useScreenActive } from './app-navigation';
import { WebsiteLinks } from './website-links';
import { LinkRow, StdCard, StdRows } from './std-rows';
import { saveStarChoice } from './star-prompt';

/** More › Help #about (beta 56): the version, what BloomGauge is, its links and the star. The
 * opt-in usage reports it held moved to More › Settings › Privacy, and Stay in touch is gone
 * (Andrew, Oct 6: "they can just dm me on slack"). 1.62 polish: a standard card; the links and
 * the star are rows. */
export function AboutBloom() {
  const active = useScreenActive();
  const [notes, setNotes] = useState<ReleaseNotes | null>(null);
  useEffect(() => {
    if (!active || notes) return;
    const control = new AbortController();
    fetch('/api/release-notes', { cache: 'no-store', signal: control.signal })
      .then((response) => (response.ok ? response.json() : null))
      .then((value: unknown) => {
        if (validReleaseNotes(value)) setNotes(value);
      })
      .catch(() => {
        /* The name alone stays shown. */
      });
    return () => control.abort();
  }, [active, notes]);
  return (
    <StdCard title={appTitle(notes)} className="help-panel help-about">
      <p className="help-card-text">
        BloomGauge (formerly Bloomkeeper) is an independent companion for
        Darkbloom. It is not made by or affiliated with Darkbloom or Eigen Labs.
      </p>
      <WebsiteLinks />
      <StdRows>
        <LinkRow
          label="Star on GitHub"
          line="A star helps other Darkbloom providers find BloomGauge."
          href={bloomGitHubRepo}
          // Starred from here: the one-time card on Overview doesn't ask again.
          onClick={() => void saveStarChoice('star')}
        />
      </StdRows>
    </StdCard>
  );
}
