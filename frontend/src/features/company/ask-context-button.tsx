/**
 * "Attach this evidence to my question" — the one action that repeats across
 * market tiles, business claims, and graph nodes and edges.
 *
 * It reads as an icon rather than a repeated text link: five identical
 * "Ask EquityLens" labels in a row is noise, and the arrow glyph they used to
 * carry implied navigation when the button actually adds a context chip to the
 * composer. The accessible name still names the specific thing being attached,
 * so assistive tech gets more detail than the old visible label gave.
 *
 * Placement rule: the icon sits at the top-right of the thing it attaches, so
 * the parent needs `position: relative`.
 */
export function AskContextButton({
  label,
  onClick,
}: {
  label: string;
  onClick: () => void;
}) {
  return (
    <button
      aria-label={label}
      className="ask-context"
      title={label}
      type="button"
      onClick={onClick}
    >
      <svg aria-hidden="true" fill="none" height="15" viewBox="0 0 16 16" width="15">
        <path
          d="M2 3.4A1.4 1.4 0 0 1 3.4 2h9.2A1.4 1.4 0 0 1 14 3.4v6.2a1.4 1.4 0 0 1-1.4 1.4H6.6L3.2 13.8V11h-.2A1.4 1.4 0 0 1 2 9.6V3.4Z"
          stroke="currentColor"
          strokeLinejoin="round"
          strokeWidth="1.3"
        />
        <path
          d="M8 5v3.4M6.3 6.7h3.4"
          stroke="currentColor"
          strokeLinecap="round"
          strokeWidth="1.3"
        />
      </svg>
    </button>
  );
}
