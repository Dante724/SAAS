// Your photo (owner, 22 Dec 2026; like Orderry's User profile › Basic info › avatar). Each person
// sets or removes their own; teammates then see it in every person circle (lib/teamPhotos).
// The photo is shrunk on the device first (drops camera data), then cropped square by the server.
import { useRef, useState } from "react";
import { api } from "../api/client";
import { Avatar } from "../pages/orders/look";
import { shrinkPhoto } from "../go/lib/photos";
import { loadTeamPhotos } from "../lib/teamPhotos";
import Dialog from "./Dialog";
import { buttonClass } from "./Button";

export default function ProfilePhotoDialog({ me, onClose, onChanged }: {
  me: { id: string; name?: string | null; has_photo?: boolean };
  onClose: () => void;
  onChanged: () => void;
}) {
  const file = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState<"" | "up" | "rm">("");
  const [err, setErr] = useState("");

  async function done() { await loadTeamPhotos(true); onChanged(); }
  async function pick(f?: File | null) {
    if (!f) return;
    setErr(""); setBusy("up");
    try {
      const data = await shrinkPhoto(f);
      await api.put("/auth/me/photo", { data });
      await done();
    } catch (e: any) { setErr(e?.message || "Couldn't save the photo"); }
    finally { setBusy(""); if (file.current) file.current.value = ""; }
  }
  async function remove() {
    setErr(""); setBusy("rm");
    try { await api.del("/auth/me/photo"); await done(); }
    catch (e: any) { setErr(e?.message || "Couldn't remove the photo"); }
    finally { setBusy(""); }
  }

  return (
    <Dialog title="Your photo" sub="Your team sees it next to your name on jobs, tasks and the team list." onClose={onClose} size="sm"
      footer={<>
        <button type="button" onClick={() => file.current?.click()} disabled={!!busy} className={buttonClass("primary")}>
          {busy === "up" ? "Saving…" : me.has_photo ? "Change photo" : "Upload photo"}
        </button>
        {me.has_photo && (
          <button type="button" onClick={remove} disabled={!!busy} className={buttonClass("secondary")}>
            {busy === "rm" ? "Removing…" : "Remove photo"}
          </button>
        )}
        <button type="button" onClick={onClose} className={buttonClass("ghost", "md", "ml-auto")}>Close</button>
      </>}>
      <div className="flex items-center gap-4">
        <Avatar name={me.name} personId={me.id} size={72} />
        <p className="text-xs text-ink-tertiary">JPEG, PNG or WebP. We crop it to a circle and keep it small.</p>
      </div>
      {err && <p role="alert" className="mt-3 text-xs text-rose-600">{err}</p>}
      <input ref={file} type="file" accept="image/jpeg,image/png,image/webp" className="hidden" aria-label="Choose a photo"
        onChange={(e) => pick(e.target.files?.[0])} />
    </Dialog>
  );
}
