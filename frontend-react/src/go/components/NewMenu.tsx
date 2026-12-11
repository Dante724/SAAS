// The "+" button: bottom-right, in thumb reach above the tab bar, on Today, Tasks and Inquiries.
// Opens a short sheet: New job · New estimate · New inquiry · New task (each shown only if the role may)
// · Receipt (P2-10: photo and expense in one save; greyed with the reason without "Record expenses").
import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { Camera, ClipboardList, FileText, ListTodo, PhoneIncoming, Plus } from "lucide-react";
import { useMe } from "../../context/Me";
import { FAB_CLASS, Sheet } from "./ui";
import TaskSheet from "./TaskSheet";
import InquirySheet from "./InquirySheet";
import ReceiptSheet from "./ReceiptSheet";
import { needsPermissionShort } from "../../components/permissionText";

export default function NewMenu() {
  const nav = useNavigate();
  const { can } = useMe();
  const [open, setOpen] = useState(false);
  const [task, setTask] = useState(false);
  const [inquiry, setInquiry] = useState(false);
  const [receipt, setReceipt] = useState(false);
  const mayReceipt = can("can_create_expenses");
  const rows = [
    can("can_create_tickets") && { key: "job", label: "New job", hint: "Book in a repair", Icon: ClipboardList, go: () => nav("/new/job") },
    can("can_create_tickets") && can("can_create_estimates") && { key: "est", label: "New estimate", hint: "Quote before the work", Icon: FileText, go: () => nav("/new/estimate") },
    { key: "inq", label: "New inquiry", hint: "Someone asked about a repair", Icon: PhoneIncoming, go: () => setInquiry(true) },
    { key: "task", label: "New task", hint: "For you or a teammate", Icon: ListTodo, go: () => setTask(true) },
    { key: "receipt", label: "Receipt", hint: mayReceipt ? "Photo a receipt and record the expense" : needsPermissionShort("Record expenses"),
      Icon: Camera, go: () => setReceipt(true), disabled: !mayReceipt },
  ].filter(Boolean) as { key: string; label: string; hint: string; Icon: typeof Plus; go: () => void; disabled?: boolean }[];

  return (
    <>
      <button onClick={() => setOpen(true)} aria-label="New"
        className={`fixed z-30 right-[calc(env(safe-area-inset-right)+1rem)] ${FAB_CLASS} rounded-full bg-primary text-white shadow-xs inline-flex items-center justify-center active:bg-primary-container transition-colors`}>
        <Plus size={28} />
      </button>
      <Sheet open={open} onClose={() => setOpen(false)} title="New">
        <div className="space-y-1">
          {rows.map((r) => (
            <button key={r.key} onClick={() => { setOpen(false); r.go(); }} disabled={r.disabled}
              className="w-full min-h-[3.75rem] flex items-center gap-3 rounded-xl px-3 text-left active:bg-slate-100 disabled:cursor-not-allowed disabled:active:bg-transparent">
              <span className={`flex h-10 w-10 items-center justify-center rounded-lg ${r.disabled ? "bg-slate-100 text-ink-disabled" : "bg-blue-50 text-primary"}`}><r.Icon size={20} /></span>
              <span className="flex-1">
                <span className={`block text-go-body font-semibold ${r.disabled ? "text-ink-disabled" : "text-ink-primary"}`}>{r.label}</span>
                <span className="block text-go-sub text-ink-secondary">{r.hint}</span>
              </span>
            </button>
          ))}
        </div>
      </Sheet>
      <TaskSheet open={task} onClose={() => setTask(false)} />
      <InquirySheet open={inquiry} onClose={() => setInquiry(false)} />
      <ReceiptSheet open={receipt} onClose={() => setReceipt(false)} />
    </>
  );
}
