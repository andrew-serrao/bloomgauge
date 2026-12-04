'use client';
import { requestAnalysisCompare } from '@/lib/analysis-intent';
import { autopilotOwnsModels } from '@/lib/autopilot';
import { useAppNavigation, useScreenActive } from './app-navigation';
import { useAutopilotView } from './autopilot-card';
import { NavRow, StdRows } from './std-rows';

/** 1.61 A4: a link on the Model demand tile and the Earnings outlook, named for the Analysis page
 * it opens, Best model (1.62; Compare by load in 1.61), on its best-at-each-load table with `model` among the
 * columns (lib/analysis-intent.ts). Shown once this Mac's
 * Autopilot reading says it is not enrolled: an enrolled Mac's Models tab is the Autopilot notice
 * and the tile, with no Analysis to open (autopilotOwnsModels). 1.62 polish: the card's one
 * link, a row at its foot ("Compare models ›"). */
export function CompareByLoadLink({ model }: { model?: string | null }) {
  const { navigate } = useAppNavigation();
  const [autopilot] = useAutopilotView(useScreenActive());
  if (!autopilot || autopilotOwnsModels(autopilot)) return null;
  return (
    <StdRows foot>
      <NavRow
        label="Compare models"
        line="Pay by model, in Analysis › Models."
        onClick={() => {
          requestAnalysisCompare(model ?? null);
          navigate('history');
        }}
      />
    </StdRows>
  );
}
