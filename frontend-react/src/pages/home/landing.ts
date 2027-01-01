// A role can open somewhere other than Home (a technician on My work). That is where they land
// when they sign in or open the app; clicking Home afterwards must show Home, not bounce them.
// Signing in and opening the app are full page loads, so Home is then the first entry of the
// visit (the router calls its key "default"); a click on Home never is.
const STAY = "ros_home_stay";
export function landingRedirect(dest: string | null | undefined, locationKey: string, stayed: boolean): string | null {
  if (!dest || dest === "/" || !dest.startsWith("/") || dest.startsWith("//")) return null;
  return locationKey === "default" && !stayed ? dest : null;
}
export const stayedOnHome = () => { try { return sessionStorage.getItem(STAY) === "1"; } catch { return false; } };
/** Home was opened on purpose: a reload of this tab keeps it. */
export const rememberHome = (on: boolean) => { try { on ? sessionStorage.setItem(STAY, "1") : sessionStorage.removeItem(STAY); } catch { /* private mode */ } };
