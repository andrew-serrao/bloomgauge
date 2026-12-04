"use client";
// More › Settings › Let your agent make changes (lib/agent-access.ts, native/agent_access.py).
// One switch, off by default; the Mac only (the phone gets no answer and shows no row).
import "./browser-view.css";
import { useEffect, useRef, useState } from "react";
import { Check, Copy } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  AGENT_ACCESS_ACTION,
  AGENT_ACCESS_PATH,
  agentAccessCopy as copy,
  readAgentAccess,
  type AgentAccess,
} from "@/lib/agent-access";
import { useScreenActive } from "./app-navigation";

export function AgentAccessSetting() {
  const active = useScreenActive();
  const [view, setView] = useState<AgentAccess | null>(null),
    [busy, setBusy] = useState(false),
    [error, setError] = useState(""),
    [copied, setCopied] = useState(false);
  const box = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (!active) return;
    const control = new AbortController();
    fetch(AGENT_ACCESS_PATH, { cache: "no-store", signal: control.signal })
      .then((response) => (response.ok ? response.json() : null))
      .then((value: unknown) => setView(readAgentAccess(value)))
      .catch(() => {
        /* No row until the Mac answers. */
      });
    return () => control.abort();
  }, [active]);
  if (!view) return null;
  const change = (enabled: boolean) => {
    setBusy(true);
    setError("");
    fetch(AGENT_ACCESS_PATH, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Bloom-Action": AGENT_ACCESS_ACTION,
      },
      body: JSON.stringify({ enabled }),
      signal: AbortSignal.timeout(10000),
    })
      .then(async (response) => {
        const next = response.ok
          ? readAgentAccess(await response.json())
          : null;
        if (!next) throw Error(copy.notSaved);
        setView(next);
      })
      .catch(() => setError(copy.notSaved))
      .finally(() => setBusy(false));
  };
  const copyCommand = async () => {
    if (!view.command) return;
    try {
      await navigator.clipboard.writeText(view.command);
      setCopied(true);
      setTimeout(() => setCopied(false), 2500);
    } catch {
      box.current?.focus();
      box.current?.select();
      setError(copy.selected);
    }
  };
  return (
    <div id="agent-access" className="settings-row browser-view-setting">
      <label className="support-auto-setting">
        <input
          type="checkbox"
          role="switch"
          aria-checked={view.enabled}
          checked={view.enabled}
          disabled={busy}
          onChange={(event) => change(event.target.checked)}
        />
        <span>
          <strong>{copy.title}</strong>
          <small>
            {view.enabled ? copy.on : copy.off} {error}
          </small>
        </span>
      </label>
      {view.command && (
        <div className="phone-address browser-view-link">
          <label htmlFor="agent-access-command">{copy.commandLabel}</label>
          <div>
            <Input
              id="agent-access-command"
              ref={box}
              value={view.command}
              readOnly
              onFocus={(event) => event.target.select()}
            />
            <Button variant="outline" onClick={copyCommand}>
              {copied ? <Check /> : <Copy />}
              {copied ? copy.copied : copy.copy}
            </Button>
          </div>
          <p className="footnote">{copy.note}</p>
        </div>
      )}
    </div>
  );
}
