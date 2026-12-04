'use client';
import './help-privacy.css';
import type { ReactNode } from 'react';
import { guideFor, type GuideStep } from '@/lib/guide-content';
import { GuardianWhy } from './optional-parts';
import { StdCard } from './std-rows';

/** The Guide for this build: the same content as bloomgauge.io/guide, less what this build
 * doesn't have (the "Why not earning?" screen and the Reliability card are Guardian's,
 * private for now). */
const guide = () => guideFor(GuardianWhy !== null);

/** A section's steps: named ones ("Today", "Off") as a short list, the rest as paragraphs. */
function Steps({ steps }: { steps: GuideStep[] }) {
  const blocks: ReactNode[] = [];
  let terms: GuideStep[] = [];
  const flush = () => {
    if (!terms.length) return;
    blocks.push(
      <ul key={`terms-${blocks.length}`} className="guide-terms">
        {terms.map((step) => (
          <li key={step.title}>
            <strong>{step.title}</strong>: {step.text}
          </li>
        ))}
      </ul>,
    );
    terms = [];
  };
  for (const step of steps) {
    if (step.title) {
      terms.push(step);
      continue;
    }
    flush();
    blocks.push(<p key={`text-${blocks.length}`}>{step.text}</p>);
  }
  flush();
  return <>{blocks}</>;
}

/** More › Help #troubleshooting: the symptoms as closed rows; each opens to its cause and the
 * fixes to try in order. `children`: rows that follow (the diagnostics report). 1.62 polish:
 * a standard card, its title plain. */
export function Troubleshooting({ children }: { children?: ReactNode }) {
  const { problems } = guide();
  return (
    <StdCard title="Troubleshooting" className="help-panel">
      <div className="help-rows">
        {problems.map((problem) => (
          <details
            key={problem.id}
            id={'fix-' + problem.id}
            className="help-row"
          >
            <summary>{problem.symptom}</summary>
            <p>{problem.cause}</p>
            <ol>
              {problem.fixes.map((fix, index) => (
                <li key={index}>{fix}</li>
              ))}
            </ol>
          </details>
        ))}
        {children}
      </div>
    </StdCard>
  );
}

/** More › Help #guide: about 800 words in closed sections, title only until opened. */
export function Guide() {
  const { sections } = guide();
  return (
    <StdCard title="Guide" className="help-panel">
      <div className="help-rows">
        {sections.map((section) => (
          <details
            key={section.id}
            id={'guide-' + section.id}
            className="help-row"
          >
            <summary>{section.title}</summary>
            <p>{section.summary}</p>
            <Steps steps={section.steps} />
            {section.note && <p className="footnote">{section.note}</p>}
            {section.link && (
              <p className="footnote">
                <a
                  className="text-link"
                  href={section.link.href}
                  target="_blank"
                  rel="noreferrer"
                >
                  {section.link.label} ↗
                </a>
              </p>
            )}
          </details>
        ))}
      </div>
    </StdCard>
  );
}
