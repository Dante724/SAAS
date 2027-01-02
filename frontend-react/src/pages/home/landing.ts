// A role can open somewhere other than Home (a technician on My work). That is where they land
// when they sign in or open the app; clicking Home afterwards must show Home, not bounce them.
// Signing in and opening the app are full page loads, so Home is then the first entry of the
// visit (the router calls its key "default"); a click on Home never is.
const STAY = "ros_home_stay";
export function landingRedirect(dest: string | null | undefined, locationKey: string, stayed: boolean): string | null {
  if (!dest || dest === "/" || !dest.startsWith("/") || dest.startsWith("//")) return null;
  return locationKey === "default" && !stayed ? dest : null;
}
// The note is one person's, for one sign-in: it carries their id, and it is dropped when they
// sign out, when the session ends (401) and when anyone signs in, so the next person in the same
// browser tab lands on their own role's page.
export const stayedOnHome = (who?: string | null) => { try { return !!who && sessionStorage.getItem(STAY) === who; } catch { return false; } };
/** Home was opened on purpose: a reload of this tab keeps it. */
export const rememberHome = (on: boolean, who?: string | null) => { try { on && who ? sessionStorage.setItem(STAY, who) : sessionStorage.removeItem(STAY); } catch { /* private mode */ } };
export const forgetHome = () => rememberHome(false);
