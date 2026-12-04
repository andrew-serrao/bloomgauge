// Phone access words and checks for the Phone access screen (native/remote.py has the last word).

/** Setup on a Tailscale-tagged Mac: the one sentence beside the login field. */
export const TAGGED_LOGIN_WHY =
  'This Mac is tagged in Tailscale, so it has no owner account. Enter the Tailscale login your phone uses; only that login can open this dashboard.';

/** A typed login worth sending: name@example.com, name@github, name@passkey (remote.py
 * allowed_login then checks Tailscale knows it). */
export function plainLogin(text: string): boolean {
  const login = text.trim();
  return login.length <= 254 && /^[^\s@]{1,128}@[^\s@]{1,125}$/.test(login);
}

/** The line Phone access shows while a device is refused as not the owner (or, on a tagged
 * Mac, not the allowed login). Only the refused login's domain is ever known here. */
export function refusedLine(
  domain: string | null,
  tagged: boolean,
  allowed: string | undefined,
): string {
  const who = domain ? `an account ending in @${domain}` : 'another account';
  if (tagged) {
    const login = allowed || 'the login you allowed';
    return `A device signed in to Tailscale with ${who} was refused: only ${login} can open this dashboard. Sign in on that device with ${login}, or turn off phone access and enable it again with the right login.`;
  }
  const owner = allowed || 'this Mac’s Tailscale account';
  return `A device signed in to Tailscale with ${who} was refused: only ${owner} can open this dashboard. On that device, sign in to Tailscale as ${owner}, then reload the page.`;
}

/** The Tailscale Serve ports Phone access setup offers; 8443 is the default and every setup
 * from before the choice (native/remote.py PHONE_PORTS). */
export const PHONE_PORTS = [8443, 443, 10000] as const;
export const DEFAULT_PHONE_PORT = 8443;
/** Serve takes any HTTPS port (only Funnel is held to 443, 8443 and 10000); a custom one is
 * 1024–65535 and never Tailscale's own web interface port, 5252. */
export const CUSTOM_PORT_MIN = 1024;
export const CUSTOM_PORT_MAX = 65535;
const RESERVED_PORTS: readonly number[] = [5252];

/** The explicit set of ports phone access (and another Mac's address) may use
 * (remote.py allowed_port, App.swift bloomPeerPort). */
export function allowedPhonePort(port: unknown): port is number {
  return (
    typeof port === 'number' &&
    Number.isInteger(port) &&
    !RESERVED_PORTS.includes(port) &&
    ((PHONE_PORTS as readonly number[]).includes(port) ||
      (port >= CUSTOM_PORT_MIN && port <= CUSTOM_PORT_MAX))
  );
}

/** A custom port as typed in setup (digits only), or null. */
export function customPort(text: string): number | null {
  const value = text.trim();
  if (!/^[1-9][0-9]{0,4}$/.test(value)) return null;
  const port = Number(value);
  return allowedPhonePort(port) ? port : null;
}

/** The port setup starts on: 8443, unless another service already uses it here. */
export function startingPort(inUse: readonly number[] = []): number {
  return (
    PHONE_PORTS.find((port) => !inUse.includes(port)) ?? DEFAULT_PHONE_PORT
  );
}

/** Another Mac's address as My Macs saves it (native/machines.py origin): exactly
 * "https://<mac>.<tailnet>.ts.net:<port>" with an allowed port. */
export function isPeerOrigin(value: unknown): value is string {
  if (typeof value !== 'string') return false;
  const match =
    /^https:\/\/[a-z0-9-]+\.[a-z0-9-]+\.ts\.net:([1-9][0-9]{0,4})$/.exec(value);
  return !!match && allowedPhonePort(Number(match[1]));
}

/** The pasted address as an origin with its port ("https://studio.tail.ts.net:8443"), whatever
 * path or trailing slash came with it; no port is HTTPS's 443. The text itself when it isn't a
 * URL (machines.py then says). */
export function normalizeOrigin(value: string): string {
  const text = value.trim();
  try {
    const url = new URL(text);
    if (url.protocol === 'https:' && url.hostname)
      return `https://${url.hostname}:${url.port || '443'}`;
    return url.origin && url.origin !== 'null' ? url.origin : text;
  } catch {
    return text;
  }
}

/** Phone access setup: the sentence by the port choice. */
export const PORT_WHY =
  'Use another port if something else on this Mac already uses 8443 in Tailscale.';
