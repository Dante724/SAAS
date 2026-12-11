// P2-10: Receipt. Take a photo of a receipt and record the expense with it attached, in one save
// (POST /finance/expenses with the photo inline; the server stores the photo and the expense in one
// transaction, so neither exists without the other). Needs "Record expenses"; the photo then opens
// only for people with finance rights.
import { useEffect, useRef, useState } from "react";
import { Camera } from "lucide-react";
import { api } from "../../api/client";
import { PrimaryButton, GoButton, Sheet, goField } from "./ui";
import { useToast } from "../lib/useGo";
import { newKey, shrinkPhoto } from "../lib/photos";

/** The request body: the expense and its receipt photo together. */
export function receiptBody(amount: string, what: string, photo: string) {
  return { description: what.trim() || "Receipt", amount: Number(amount), receipt: { data: photo, name: "receipt.jpg", mime: "image/jpeg" } };
}
export const canSaveReceipt = (amount: string, photo: string | null) => !!photo && Number(amount) > 0;

export default function ReceiptSheet({ open, onClose, startWithCamera = true }: { open: boolean; onClose: () => void; startWithCamera?: boolean }) {
  const toast = useToast();
  const cam = useRef<HTMLInputElement>(null);
  const key = useRef(newKey());
  const [photo, setPhoto] = useState<string | null>(null);
  const [amount, setAmount] = useState("");
  const [what, setWhat] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setPhoto(null); setAmount(""); setWhat(""); setErr(null); key.current = newKey();
  }, [open]);

  async function took(f?: File) {
    if (!f) return;
    try { setPhoto(await shrinkPhoto(f)); setErr(null); }
    catch (e: any) { setErr(e?.message || "That photo couldn't be read. Try again."); }
    finally { if (cam.current) cam.current.value = ""; }
  }
  async function save() {
    if (!canSaveReceipt(amount, photo) || busy) return;
    setBusy(true); setErr(null);
    try {
      await api.postOnce("/finance/expenses", receiptBody(amount, what, photo!), key.current);
      toast({ title: "Receipt saved", body: "The expense is recorded with its photo." });
      onClose();
    } catch (e: any) { setErr(e?.message || "The receipt wasn't saved. Try again."); }
    finally { setBusy(false); }
  }

  return (
    <Sheet open={open} onClose={onClose} title="Receipt">
      <div className="space-y-3 px-2">
        <input ref={cam} type="file" accept="image/*" capture="environment" className="hidden" aria-label="Take a photo of the receipt"
          onChange={(e) => took(e.target.files?.[0])} />
        {photo
          ? <button type="button" onClick={() => cam.current?.click()} className="block w-full overflow-hidden rounded-xl border border-slate-200" aria-label="Retake the photo">
              <img src={photo} alt="Receipt" className="max-h-56 w-full object-contain bg-slate-50" />
            </button>
          : <button type="button" onClick={() => cam.current?.click()} autoFocus={startWithCamera}
              className="flex h-40 w-full flex-col items-center justify-center gap-2 rounded-xl border-2 border-dashed border-slate-300 text-ink-secondary active:bg-slate-50">
              <Camera size={28} aria-hidden /><span className="text-go-body font-semibold">Take a photo</span>
            </button>}
        <label className="block">
          <span className="block text-go-sub font-semibold text-ink-secondary mb-1">Amount</span>
          <input inputMode="decimal" type="number" min="0" step="0.01" value={amount} onChange={(e) => setAmount(e.target.value)} className={goField("tabular-nums")} placeholder="0.00" />
        </label>
        <label className="block">
          <span className="block text-go-sub font-semibold text-ink-secondary mb-1">What for</span>
          <input value={what} onChange={(e) => setWhat(e.target.value)} maxLength={500} className={goField()} placeholder="e.g. Screws from the hardware shop" />
        </label>
        {err && <p role="alert" className="text-go-sub text-rose-700">{err}</p>}
        <div className="flex gap-2 pt-1">
          <PrimaryButton onClick={save} disabled={!canSaveReceipt(amount, photo) || busy} className="flex-1">{busy ? "Saving…" : "Save receipt"}</PrimaryButton>
          <GoButton onClick={onClose}>Cancel</GoButton>
        </div>
      </div>
    </Sheet>
  );
}
