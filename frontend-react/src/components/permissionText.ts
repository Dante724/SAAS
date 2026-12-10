// One way to say "your role is missing a permission", everywhere something is greyed out.
// The word is "permission", as on Settings › Team › Roles ("Find a permission…"). Names are the
// labels the role editor shows, in curly quotes. The long form goes in lock notes and tooltips;
// the short form only in a menu item's sub-line.

/** A permission name in curly quotes: “Manage inventory”. */
export const permName = (name: string) => `“${name}”`;

const andList = (xs: string[]) => (xs.length < 2 ? xs.join("") : `${xs.slice(0, -1).join(", ")} and ${xs[xs.length - 1]}`);
const ask = (n: number) => `Ask the owner to add ${n === 1 ? "it" : "them"} to your role.`;

/** Long form: Needs the “X” permission. Ask the owner to add it to your role.
 *  With `what` (a note under one or more controls): Adjust qty and Archive need the “X” permission. … */
export function needsPermission(name: string, what?: string | string[]): string {
  if (!what) return `Needs the ${permName(name)} permission. ${ask(1)}`;
  return needsPermissions([{ name, what: Array.isArray(what) ? what : [what] }]);
}

/** Several missing permissions in one sentence, each control named once: "Adjust qty and Archive
 *  need the “A” permission; Archive also needs “B”. Ask the owner to add them to your role." */
export function needsPermissions(rows: { name: string; what: string[] }[]): string {
  const seen = new Set<string>(), first: string[] = [], also: string[] = [];
  const verb = (xs: string[]) => (xs.length === 1 ? "needs" : "need");
  for (const r of rows) {
    const fresh = r.what.filter((w) => !seen.has(w)), again = r.what.filter((w) => seen.has(w));
    if (fresh.length) first.push(`${andList(fresh)} ${verb(fresh)} the ${permName(r.name)} permission`);
    if (again.length) also.push(`${andList(again)} also ${verb(again)} ${permName(r.name)}`);
    fresh.forEach((w) => seen.add(w));
  }
  return `${[...first, ...also].join("; ")}. ${ask(rows.length)}`;
}

/** Short form, for a menu item's sub-line: Needs “X” */
export const needsPermissionShort = (name: string) => `Needs ${permName(name)}`;
