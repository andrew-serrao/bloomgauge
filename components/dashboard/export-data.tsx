'use client';
import { useSaveCsv } from './save-csv';
import { ActionRow, StdCard, StdRows } from './std-rows';

const zone = () => Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';

/** Help › "Export my data": this Mac's own records as CSV files the user saves: daily earnings by
 * model, the hourly snapshots, and the activity log. Nothing is uploaded. Saves through the same
 * Mac Save panel as the diagnostics report (save-csv.ts). */
export function ExportData() {
  const { busy, message, save } = useSaveCsv();
  const tz = () => encodeURIComponent(zone());
  return (
    <StdCard
      title="Export my data"
      className="help-export"
      info="CSV files saved on this Mac. Nothing is uploaded."
    >
      <StdRows label="Exports">
        <ActionRow
          label="Daily earnings"
          line="By model, for as long as this Mac has kept them."
          action="Export"
          actionLabel="Export daily earnings"
          busy={busy}
          onAction={() =>
            save(
              '/api/export/earnings?timezone=' + tz(),
              'No earnings to export yet.',
            )
          }
        />
        <ActionRow
          label="Hourly snapshots"
          line="One row per hour for 30 days: what the Mac did and earned."
          action="Export"
          actionLabel="Export hourly snapshots"
          busy={busy}
          onAction={() =>
            save(
              '/api/activity/export?what=hours&timezone=' + tz(),
              'No hourly snapshots to export yet.',
            )
          }
        />
        <ActionRow
          label="Activity log"
          line="Everything BloomGauge did for 30 days."
          action="Export"
          actionLabel="Export activity log"
          busy={busy}
          onAction={() =>
            save(
              '/api/activity/export?what=log&timezone=' + tz(),
              'No activity to export yet.',
            )
          }
        />
      </StdRows>
      {message && (
        <p className="footnote" role="status">
          {message}
        </p>
      )}
    </StdCard>
  );
}
