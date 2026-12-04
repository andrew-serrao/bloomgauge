import { FactsChip, FactsText, useModelFacts } from './model-facts';
import { factsFor } from '@/lib/network-demand';
import type { ModelStanding } from '@/lib/optimizer-manager';
import { modelColor } from '@/lib/model-earnings';
import {
  CHIP,
  firstJobSource,
  firstJobText,
  hoursText,
  macsText,
  ownText,
  peerText,
  standingLine,
} from '@/lib/model-standing';

/**
 * Manager Switching Rules → every model in a few words: what it earns on this Mac, what others
 * like it earn, and what it is waiting for (model_standing.py). The same words for the Manager's
 * pay test and your load rules, so "why not this model?" always has an answer.
 */
export function ModelStandingTable({
  standing,
  name,
}: {
  standing: ModelStanding;
  name: (id: string) => string;
}) {
  // Darkbloom's last day for each model (1.64): facts beside what each lane says, deciding nothing.
  const facts = useModelFacts();
  return (
    <div className="model-standing">
      {standing.note && <p className="model-standing-note">{standing.note}</p>}
      <table>
        <caption className="sr-only">
          Models and what each is waiting for
        </caption>
        <thead>
          <tr>
            <th scope="col">Model</th>
            <th scope="col">Your Mac</th>
            <th scope="col">Others</th>
          </tr>
        </thead>
        <tbody>
          {standing.rows.map((r) => {
            const line = standingLine(r);
            const own = ownText(r);
            const peer = peerText(r);
            const first = firstJobText(r);
            return (
              <tr key={r.model} data-state={r.state}>
                <td className="model-standing-model">
                  <span className="model-standing-name">
                    <i
                      style={{ background: modelColor(r.model) }}
                      aria-hidden="true"
                    />
                    {name(r.model)}
                    {CHIP[r.state] && <em>{CHIP[r.state]}</em>}
                    <FactsChip facts={factsFor(facts, r.model)} />
                  </span>
                  {line && line !== standing.note && <small>{line}</small>}
                  <FactsText facts={factsFor(facts, r.model)} />
                  {first && (
                    <small className="model-standing-first">
                      First paid job in about {first} ({firstJobSource(r)})
                    </small>
                  )}
                </td>
                <td>
                  {own ?? '–'}
                  {own && r.ownHours != null && (
                    <small>{hoursText(r.ownHours)}</small>
                  )}
                </td>
                <td>
                  {peer ?? '–'}
                  {peer && r.peerMacs != null && (
                    <small>{macsText(r.peerMacs)}</small>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      <p className="model-standing-foot">
        Your Mac: last 7 days. Others: Macs like yours, last hour. First paid
        job: the wait after a switch before work arrives. Darkbloom: its label
        for the model over the last 24 hours, a fact about the network that
        changes nothing here.
      </p>
    </div>
  );
}
