import { Check } from 'lucide-react';
import { firstWeekText, type FirstWeekView } from '@/lib/first-week';

/** The card's face: a title, the day, and one bar per thing that is still learning. */
export function FirstWeekPanel({
  view,
  onHide,
}: {
  view: FirstWeekView;
  onHide: () => void;
}) {
  return (
    <section className="first-week" aria-label={firstWeekText.title}>
      <div className="first-week-head">
        <strong>{firstWeekText.title}</strong>
        <span className="first-week-day">{firstWeekText.day(view.day)}</span>
        <button
          type="button"
          className="first-week-hide"
          aria-label={firstWeekText.hideLabel}
          onClick={onHide}
        >
          {firstWeekText.hide}
        </button>
      </div>
      <ul className="first-week-rows">
        {view.rows.map((row) => (
          <li
            key={row.id}
            className="first-week-row"
            data-ready={row.ready ? 'true' : 'false'}
          >
            <div className="first-week-line">
              <span>{row.label}</span>
              <span className="first-week-status">
                {row.ready && <Check size={14} aria-hidden="true" />}
                {row.status}
              </span>
            </div>
            <div
              className="first-week-bar"
              role="progressbar"
              aria-label={row.label}
              aria-valuemin={0}
              aria-valuemax={row.need}
              aria-valuenow={row.have}
              aria-valuetext={row.detail}
            >
              <span style={{ width: `${(row.have / row.need) * 100}%` }} />
            </div>
          </li>
        ))}
      </ul>
      <p className="first-week-note">{firstWeekText.limit}</p>
    </section>
  );
}
