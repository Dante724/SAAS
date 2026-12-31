// Where a scanned label goes in Tekly Go.
//
// A label is either something the server must look up (an order barcode or number, a part's
// SKU/barcode, a device serial/IMEI/VIN, a ticket's tracking link — POST /api/scan/resolve), or a
// link that already names a job (a Tekly Go link, or a web-app "/orders?open=<id>" link), which we
// open without waiting on a round trip (the server is still told, in the background, so the scan
// is counted).

export type ScanResolve =
  | { matched: true; type: "order" | "product" | "asset"; id: string; label?: string; route?: string; is_estimate?: boolean; open_order?: { id: string; label?: string } | null }
  | { matched: true; type: "bin"; id: string; label?: string; route?: string }
  | { matched: false; code?: string; message?: string };

export type ScanTarget =
  | { kind: "job" | "part" | "asset"; path: string; label?: string }
  | { kind: "none"; code: string; message?: string };

/** Clean up what the camera or a keyboard-wedge scanner produced. */
export function normalizeCode(raw: string): string {
  // Wedge scanners often add a trailing CR/LF or tab; some QR generators pad with spaces.
  return (raw || "").replace(/[\r\n\t]+/g, "").trim();
}

/** A scanned link that already points at a job, if any. */
export function directTarget(code: string): ScanTarget | null {
  let u: URL;
  try { u = new URL(code, "https://x.invalid"); } catch { return null; }
  // Only links (absolute, or a path) count — a bare "WO-00012" parses as a relative path too.
  if (!/^(https?:\/\/|\/)/i.test(code)) return null;
  const go = u.pathname.match(/^\/go\/(job|part|asset)\/([^/?#]+)/);
  if (go) return { kind: go[1] as "job" | "part" | "asset", path: `/${go[1]}/${go[2]}` };
  const open = u.pathname.replace(/\/$/, "") === "/orders" ? u.searchParams.get("open") : null;
  if (open) return { kind: "job", path: `/job/${encodeURIComponent(open)}` };
  return null;
}

/** Turn the server's resolve answer into a Go route. */
export function targetFor(res: ScanResolve, code: string): ScanTarget {
  if (!res || !res.matched) return { kind: "none", code, message: res?.message };
  // Go has no bin page
  if (res.type === "bin") return { kind: "none", code, message: `That is bin ${res.label || code}. Open it in Teckli on a computer.` };
  const id = encodeURIComponent(res.id);
  if (res.type === "order") return { kind: "job", path: `/job/${id}`, label: res.label };
  if (res.type === "product") return { kind: "part", path: `/part/${id}`, label: res.label };
  // an item that is in for one open job: its sticker opens the job
  if (res.type === "asset" && res.open_order) return { kind: "job", path: `/job/${encodeURIComponent(res.open_order.id)}`, label: res.open_order.label };
  if (res.type === "asset") return { kind: "asset", path: `/asset/${id}`, label: res.label };
  return { kind: "none", code };
}

/** The whole scan → route step, with the network call injected (unit-tested). */
export async function routeScan(raw: string, resolve: (code: string) => Promise<ScanResolve>): Promise<ScanTarget> {
  const code = normalizeCode(raw);
  if (!code) return { kind: "none", code };
  const direct = directTarget(code);
  if (direct) {
    // Open the job without waiting, but still tell the server about the scan (the Go pilot counts
    // scans); a failure, offline included, never gets in the way.
    Promise.resolve().then(() => resolve(code)).catch(() => { /* silent: scan ping only; the job is already open */ });
    return direct;
  }
  return targetFor(await resolve(code), code);
}
