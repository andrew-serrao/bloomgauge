import { bloomWebsiteLinks, supportEmail } from '@/lib/website-links';
import { LinkRow, StdRows } from './std-rows';

/** BloomGauge online (More › Help › About): each page a row that opens outside the app, and
 * the support email (1.62 polish). */
export function WebsiteLinks() {
  return (
    <nav className="website-links" aria-label="BloomGauge website links">
      <StdRows foot>
        {bloomWebsiteLinks.map((link) => (
          <LinkRow key={link.href} label={link.label} href={link.href} />
        ))}
        <LinkRow label="Email support" href={supportEmail} />
      </StdRows>
    </nav>
  );
}
