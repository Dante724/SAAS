// Employee photos (owner, 22 Dec 2026; like Orderry's personal avatar). The whole shop's photos
// come in one call (GET /staff/photos → {employee_id: small data URL}) and are kept for the
// session, so a list of jobs never fetches one picture per row. A person without a photo keeps
// their initials circle.
import { useSyncExternalStore } from "react";
import { api } from "../api/client";

let photos: Record<string, string> = {};
let loading: Promise<void> | null = null;
const listeners = new Set<() => void>();
const emit = () => listeners.forEach((l) => l());

export function loadTeamPhotos(force = false): Promise<void> {
  if (loading && !force) return loading;
  loading = api.get<Record<string, string>>("/staff/photos")
    .then((r) => { photos = r && typeof r === "object" ? r : {}; emit(); })
    .catch(() => { /* no photos: everyone shows initials */ });
  return loading;
}

function subscribe(l: () => void) {
  listeners.add(l);
  if (!loading) void loadTeamPhotos();
  return () => { listeners.delete(l); };
}

/** The photo (a data URL) for this employee, or undefined. */
const noSubscribe = () => () => {};
export function useTeamPhoto(personId?: string | null): string | undefined {
  // A circle without an employee id (a customer) never asks for photos.
  return useSyncExternalStore(personId ? subscribe : noSubscribe, () => (personId ? photos[personId] : undefined));
}

/** For tests: forget the cache. */
export function resetTeamPhotos() { photos = {}; loading = null; emit(); }
