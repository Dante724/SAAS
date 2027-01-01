import { api } from "../api/client";

/** Every row of a list the server hands out 200 at a time. */
export async function fetchAll<T>(path: string, size = 200): Promise<T[]> {
  const out: T[] = [];
  for (let skip = 0; ; skip += size) {
    const r = await api.get<{ items?: T[]; total?: number }>(`${path}${path.includes("?") ? "&" : "?"}skip=${skip}&limit=${size}`);
    const got = r.items || [];
    out.push(...got);
    if (got.length < size || out.length >= (r.total ?? Infinity)) return out;
  }
}
