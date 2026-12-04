/**
 * BloomGauge's mark, "Bloom Dial" (logo option A, Andrew Oct 1): a solid five-petal lime
 * flower whose face is a dark gauge with a needle, on a forest tile. The same shapes as
 * public/bloom-icon.svg and native/BloomMark.swift (the app and menu bar icons).
 *
 * The brand colours are fixed on purpose: the mark looks the same in the light and dark
 * themes, so this file stays out of the theme tokens (tools/theme-palette.mjs).
 */
const FOREST = '#173b2e';
const LIME = '#d9ee8c';
// Petal centres on a 1024-unit canvas (option A: scale 0.94, centred optically).
const PETALS: [number, number][] = [
  [512, 319.3],
  [714.04, 466.09],
  [636.87, 703.61],
  [387.13, 703.61],
  [309.96, 466.09],
];

export function BloomMark({
  size = 24,
  className,
}: {
  size?: number;
  className?: string;
}) {
  return (
    <svg
      className={className}
      viewBox="0 0 1024 1024"
      width={size}
      height={size}
      aria-hidden="true"
      focusable="false"
    >
      <rect width="1024" height="1024" rx="230" fill={FOREST} />
      <g fill={LIME}>
        {PETALS.map(([cx, cy]) => (
          <circle key={`${cx},${cy}`} cx={cx} cy={cy} r="165.44" />
        ))}
        <circle cx="512" cy="531.74" r="201.16" />
      </g>
      <path
        d="M371.09 672.65 A199.28 199.28 0 1 1 652.91 672.65"
        fill="none"
        stroke={FOREST}
        strokeWidth="58.28"
        strokeLinecap="round"
      />
      <g fill={FOREST}>
        <circle cx="512" cy="531.74" r="43.24" />
        <circle cx="637.37" cy="459.36" r="16.92" />
        <polygon points="540.07,564.63 648.35,472.23 631.71,443.41 497.55,490.99" />
        <circle cx="512" cy="531.74" r="58.28" />
      </g>
      <circle cx="512" cy="531.74" r="19.74" fill={LIME} />
    </svg>
  );
}
