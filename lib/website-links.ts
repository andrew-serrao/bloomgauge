export const bloomWebsite = {
  home: 'https://bloomgauge.io/',
  changelog: 'https://bloomgauge.io/changelog',
  setup: 'https://bloomgauge.io/guide',
  support: 'https://bloomgauge.io/support',
  privacy: 'https://bloomgauge.io/privacy',
} as const;

/** More › Help › About (beta 56): the in-app Guide replaced the setup guide's link here. */
export const bloomWebsiteLinks = [
  { label: 'BloomGauge website', href: bloomWebsite.home },
  // Pass 3 (DESIGN.md §6): release notes have one name, What's new.
  { label: 'What’s new in every version', href: bloomWebsite.changelog },
  { label: 'Privacy notice', href: bloomWebsite.privacy },
  { label: 'Support website', href: bloomWebsite.support },
] as const;

/** Email support, next to the links (the Mac app opens exactly this address). */
export const supportEmail = 'mailto:support@bloomgauge.io';

/** The public repository page. The Mac app opens exactly this URL in the default browser
 * (native/App.swift isBloomHelpLink); any other GitHub page stays blocked. */
export const bloomGitHubRepo = 'https://github.com/andrew-serrao/bloomgauge';
