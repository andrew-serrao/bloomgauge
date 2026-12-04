'use client';
import { useAppNavigation } from './app-navigation';
import { PRIVACY_PLACE, PRIVACY_TARGET, privacyMovedLine } from '@/lib/privacy';

/** The one line Offline notices' card keeps: "Privacy switches are in More → Settings →
 * Privacy →". Help's two copies were cut (1.62 redesign spec). */
export function PrivacyMovedLink() {
  const { navigate } = useAppNavigation();
  return (
    <p className="footnote privacy-moved">
      {privacyMovedLine}{' '}
      <button
        type="button"
        className="text-link"
        onClick={() => navigate(PRIVACY_TARGET)}
      >
        {PRIVACY_PLACE} →
      </button>
    </p>
  );
}
