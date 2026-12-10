// One way to say "your role is missing a permission", everywhere something is greyed out.
// The word is "permission", as on Settings › Team › Roles ("Find a permission…"). Names are the
// labels the role editor shows, in curly quotes.

/** A permission name in curly quotes: “Manage inventory”. */
export const permName = (name: string) => `“${name}”`;

/** Long form, for a LockNote or a tooltip: Needs the “X” permission. Ask the owner to add it to your role.
 *  With `what` (when the note sits under several controls): Export CSV needs the “X” permission. … */
export const needsPermission = (name: string, what?: string) =>
  `${what ? `${what} needs` : "Needs"} the ${permName(name)} permission. Ask the owner to add it to your role.`;

/** Short form, for a menu item's sub-line: Needs “X” */
export const needsPermissionShort = (name: string) => `Needs ${permName(name)}`;
