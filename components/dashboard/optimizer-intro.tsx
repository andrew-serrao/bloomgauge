'use client';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from '@/components/ui/dialog';
import { managerIntroPoints } from '@/lib/optimizer-intro';

/** What the Manager does. With onChoose it is the first-On step; without, it is read-only. */
export function OptimizerIntro({
  open,
  onClose,
  onChoose,
}: {
  open: boolean;
  onClose: () => void;
  onChoose?: () => void;
}) {
  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next) onClose();
      }}
    >
      <DialogContent className="support-report-dialog optimizer-intro">
        <DialogTitle>What the Manager does</DialogTitle>
        <DialogDescription>
          BloomGauge keeps this Mac on its best model and fixes problems without
          switching itself off.
        </DialogDescription>
        <ul className="optimizer-intro-points">
          {managerIntroPoints.map((p) => (
            <li key={p.title}>
              <strong>{p.title}.</strong> {p.text}
            </li>
          ))}
        </ul>
        <h3>Your options</h3>
        <p>
          Manual: you pick the models. Manager: BloomGauge keeps the best one
          running. Autopilot: Darkbloom manages which models are loaded. Every
          move passes memory and daily-limit checks.
        </p>
        <div className="optimizer-intro-actions">
          {onChoose ? (
            <>
              <button type="button" className="action" onClick={onChoose}>
                Turn the Manager on
              </button>
              <button type="button" className="text-link" onClick={onClose}>
                Not now
              </button>
            </>
          ) : (
            <button type="button" className="action" onClick={onClose}>
              Got it
            </button>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
