import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";

import { describe, expect, it } from "vitest";

function loadStylesheet(entryPath: string): string {
  const source = readFileSync(entryPath, "utf8");
  const baseDir = dirname(entryPath);
  return source.replace(/@import\s+"(\.\/[^"]+)";/g, (_match, relPath: string) =>
    loadStylesheet(resolve(baseDir, relPath)),
  );
}

const globalsPath = resolve(process.cwd(), "src/app/globals.css");
const styles = loadStylesheet(globalsPath);
const localeLayout = readFileSync(
  resolve(process.cwd(), "src/app/[lang]/layout.tsx"),
  "utf8",
);

describe("supply-chain graph accessibility styles", () => {
  it("loads the React Flow base stylesheet through the application module graph", () => {
    expect(localeLayout).toContain('import "@xyflow/react/dist/style.css";');
  });

  it("removes graph motion when the browser requests reduced motion", () => {
    expect(styles).toContain("@media (prefers-reduced-motion: reduce)");
    expect(styles).toContain(".supply-chain-toolbar input::after");
    expect(styles).toContain(".supply-chain-node.is-focus button { transition: none; }");
    expect(styles).toContain(".supply-chain-node.is-focus button { transform: none; }");
  });

  it("caps the mobile chat sheet and removes its reduced-motion animation", () => {
    expect(styles).toContain("@media (max-width: 767px)");
    expect(styles).toContain("max-height: 92dvh");
    expect(styles).toContain(".chat-research-progress__waiting > span,");
    expect(styles).toContain(".chat-workbench {\n    animation: none;");
  });
});
