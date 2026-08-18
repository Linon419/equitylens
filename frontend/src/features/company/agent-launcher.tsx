import type { CompanyChatCopy } from "./copy";

export function AgentLauncher({
  copy,
  onOpen,
}: {
  copy: CompanyChatCopy;
  onOpen: () => void;
}) {
  return (
    <button
      aria-label={copy.launcher}
      className="agent-launcher"
      type="button"
      onClick={onOpen}
    >
      <span aria-hidden="true" className="agent-launcher__robot">
        <svg fill="none" viewBox="0 0 48 48">
          <path d="M24 12V7" />
          <circle cx="24" cy="5" fill="currentColor" r="2" stroke="none" />
          <rect height="26" rx="10" width="32" x="8" y="12" />
          <path d="M8 24H5M43 24h-3" />
          <path d="M17 23h.01M31 23h.01" strokeWidth="4" />
          <path d="M19 30c3 2 7 2 10 0" />
        </svg>
      </span>
      <span aria-hidden="true" className="agent-launcher__status" />
      <span aria-hidden="true" className="agent-launcher__badge">AGENT</span>
    </button>
  );
}
