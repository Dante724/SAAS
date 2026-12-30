import { describe, expect, it } from "vitest";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import ts from "typescript";

// Naming rule (owner-approved, Dec 2026): the list of people and businesses is "Contacts"; the person
// a job, sale, invoice or appointment is for is the "Customer". The word "client" is never shown.
// Code names stay as they are (/clients routes, client_id keys, ClientDrawer, {Client Name} template
// keys), so this guard reads only text: string literals, template-literal text and JSX text.
//
// It flags:
//   - "Client" / "Clients" (capital C) in any string or JSX text;
//   - lowercase "client(s)" in JSX text, or in a string that reads like a sentence (has a space).
// Single-word lowercase strings ("client", "/clients?limit=", "cn-client") are keys, ids and paths.
// A string compared with ===/!== is a value being matched (an old stored "Client"), not shown text.

const SRC = join(__dirname, "..");

// Text shown on purpose. Keep this list short and say why.
const ALLOWED = new Set([
  "X-Tekly-Client",   // HTTP header name sent to our own API, never shown
  "Client ID",        // SSO (OpenID) settings: the identity provider's own field name, copied from its console
  "Client secret",    // same
]);

function files(dir: string): string[] {
  return readdirSync(dir).flatMap((n) => {
    const p = join(dir, n);
    if (statSync(p).isDirectory()) return files(p);
    return /\.tsx?$/.test(p) && !/\.(test|spec|fixture)\.|\.d\.ts$/.test(p) ? [p] : [];
  });
}

/** Template variable keys ({Client Name}, {client_phone}) are keys, not words: drop them first. */
const stripKeys = (t: string) => t.replace(/\{[^{}\s][^{}]*\}/g, "");

function offenders(text: string, isJsx: boolean): boolean {
  const t = stripKeys(text);
  if (ALLOWED.has(t.trim())) return false;
  if (/\bClients?\b/.test(t)) return true;
  if (/\bclients?\b/.test(t) && (isJsx || /\s/.test(t.trim()))) return true;
  return false;
}

function scan(): string[] {
  const out: string[] = [];
  for (const file of files(SRC)) {
    const src = readFileSync(file, "utf8");
    if (!/client/i.test(src)) continue;
    const sf = ts.createSourceFile(file, src, ts.ScriptTarget.Latest, true, file.endsWith(".tsx") ? ts.ScriptKind.TSX : ts.ScriptKind.TS);
    const visit = (n: ts.Node) => {
      let text: string | null = null;
      let jsx = false;
      if (ts.isStringLiteral(n) || ts.isNoSubstitutionTemplateLiteral(n)) {
        const p = n.parent;
        const compared = p && ts.isBinaryExpression(p) && [ts.SyntaxKind.EqualsEqualsEqualsToken, ts.SyntaxKind.ExclamationEqualsEqualsToken,
          ts.SyntaxKind.EqualsEqualsToken, ts.SyntaxKind.ExclamationEqualsToken].includes(p.operatorToken.kind);
        if (!compared && !(p && (ts.isImportDeclaration(p) || ts.isExportDeclaration(p) || ts.isExternalModuleReference(p) || ts.isLiteralTypeNode(p)))) text = n.text;
      } else if (ts.isTemplateHead(n) || ts.isTemplateMiddle(n) || ts.isTemplateTail(n)) text = n.text;
      else if (ts.isJsxText(n)) { text = n.getText(); jsx = true; }
      if (text && offenders(text, jsx)) {
        const line = sf.getLineAndCharacterOfPosition(n.getStart()).line + 1;
        out.push(`${relative(SRC, file)}:${line}: ${JSON.stringify(text.trim()).slice(0, 120)}`);
      }
      ts.forEachChild(n, visit);
    };
    visit(sf);
  }
  return out;
}

describe("the word \"client\" stays out of the UI", () => {
  it("flags what it should and nothing else", () => {
    expect(offenders("New client", false)).toBe(true);
    expect(offenders("Client", false)).toBe(true);
    expect(offenders(" Pick a client ", true)).toBe(true);
    expect(offenders("client", false)).toBe(false);
    expect(offenders("/clients?limit=200", false)).toBe(false);
    expect(offenders("Hi {Client First Name}, it's ready", false)).toBe(false);
    expect(offenders("Client ID", false)).toBe(false);
  });
  it("no screen says Client or client (use Contact or Customer)", () => {
    expect(scan()).toEqual([]);
  }, 30_000);   // parses every source file
});
