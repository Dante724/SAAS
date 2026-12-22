// Guards two DESIGN.md rules across every screen's source, so they can't creep back in:
//  1. No text below 12px (text-2xs is 11px; arbitrary 9–11.5px sizes).
//  2. No "AI" icons (sparkles / magic wand). They make a work tool look generated.
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { describe, expect, it } from "vitest";

const SRC = join(__dirname);

function sourceFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) return sourceFiles(p);
    return /\.(tsx?|css)$/.test(name) && !/\.test\./.test(name) ? [p] : [];
  });
}

function offenders(pattern: RegExp): string[] {
  const hits: string[] = [];
  for (const file of sourceFiles(SRC)) {
    readFileSync(file, "utf8").split("\n").forEach((line, i) => {
      if (pattern.test(line)) hits.push(`${relative(SRC, file)}:${i + 1}`);
    });
  }
  return hits;
}

describe("design rules", () => {
  it("has no text smaller than 12px", () => {
    expect(offenders(/\btext-2xs\b|\btext-\[(?:[0-9]|10|11)(?:\.\d+)?px\]/)).toEqual([]);
  });

  it("uses no sparkle or magic-wand icons", () => {
    expect(offenders(/\bauto_awesome\b|\bSparkles\b|\bWand2?\b/)).toEqual([]);
  });
});
