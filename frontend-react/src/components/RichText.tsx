// Rich-text for a task's description — a small ProseMirror/TipTap editor and a read-only renderer
// over the SAME schema the server validates (headings 2–3, bold/italic/strike/inline-code, bullet
// and numbered lists, quote, code block). It is lazy-loaded (dynamic import) so TipTap stays out of
// the main bundle; only opening a task pulls it in.
//
// The editor emits ProseMirror JSON (editor.getJSON()), which is exactly what the Tasks API stores
// in description_doc and re-validates against its allowlist — so the client can never save a shape
// the server rejects. The server also sanitises on the way back out (defence in depth).
import { useEditor, EditorContent } from "@tiptap/react";
import StarterKit from "@tiptap/starter-kit";
import { useEffect } from "react";

import { M } from "./Shell";
import type { ProseMirrorDoc } from "../pages/tasks/taskModel";

// Headings limited to 2 and 3 (the allowlist; no H1 — a task body isn't a page title).
const EXTENSIONS = [StarterKit.configure({ heading: { levels: [2, 3] } })];

// Shared prose styling for both the editor surface and the read-only view, so a saved note looks
// the same whether you're editing it or not.
const PROSE =
  "prose-task text-xs leading-relaxed text-ink-primary " +
  "[&_h2]:text-sm [&_h2]:font-semibold [&_h2]:text-ink-primary [&_h2]:mt-3 [&_h2]:mb-1 " +
  "[&_h3]:text-xs [&_h3]:font-semibold [&_h3]:text-ink-secondary [&_h3]:mt-2 [&_h3]:mb-1 " +
  "[&_p]:my-1 [&_ul]:list-disc [&_ul]:pl-5 [&_ol]:list-decimal [&_ol]:pl-5 [&_li]:my-0.5 " +
  "[&_blockquote]:border-l-2 [&_blockquote]:border-slate-200 [&_blockquote]:pl-3 [&_blockquote]:text-ink-secondary " +
  "[&_pre]:bg-slate-900 [&_pre]:text-slate-100 [&_pre]:rounded-lg [&_pre]:p-3 [&_pre]:overflow-x-auto [&_pre]:text-[11px] " +
  "[&_code]:bg-slate-100 [&_code]:rounded [&_code]:px-1 [&_code]:py-0.5 [&_strong]:font-semibold";

function isEmptyDoc(doc?: ProseMirrorDoc | null): boolean {
  if (!doc || !doc.content || doc.content.length === 0) return true;
  // a single empty paragraph counts as empty (TipTap's initial state)
  return doc.content.length === 1 && doc.content[0].type === "paragraph"
    && !(doc.content[0].content && doc.content[0].content.length);
}

function ToolbarButton({ label, icon, run, active }: {
  label: string; icon: string; run: () => void; active: boolean;
}) {
  return (
    <button type="button" aria-label={label} aria-pressed={active} title={label}
      onMouseDown={(e) => e.preventDefault()} onClick={run}
      className={`w-7 h-7 rounded-lg flex items-center justify-center text-ink-secondary hover:bg-slate-200/70 ${active ? "bg-primary/10 text-primary" : ""}`}>
      <M n={icon} c="text-base" />
    </button>
  );
}

/** The editing surface with a compact toolbar. Calls onChange with fresh ProseMirror JSON as you
 *  type; the caller decides when to save (TaskPanel saves on blur). */
export function RichTextEditor({ value, onChange, onBlur, placeholder }: {
  value?: ProseMirrorDoc | null;
  onChange: (doc: ProseMirrorDoc) => void;
  onBlur?: () => void;
  placeholder?: string;
}) {
  const editor = useEditor({
    extensions: EXTENSIONS,
    content: value && !isEmptyDoc(value) ? (value as any) : "",
    editorProps: {
      attributes: {
        class: `${PROSE} min-h-[5rem] w-full rounded-lg glass-input px-3 py-2 focus:outline-none focus-visible:ring-2 focus-visible:ring-primary/40`,
        "aria-label": placeholder || "Description",
      },
    },
    onUpdate: ({ editor: ed }) => onChange(ed.getJSON() as ProseMirrorDoc),
    onBlur: () => onBlur?.(),
  });
  // keep the editor in step if the task is reloaded underneath it (e.g. after another save)
  useEffect(() => {
    if (!editor) return;
    const current = JSON.stringify(editor.getJSON());
    const next = JSON.stringify(value && !isEmptyDoc(value) ? value : { type: "doc", content: [{ type: "paragraph" }] });
    if (current !== next && !editor.isFocused) editor.commands.setContent(value && !isEmptyDoc(value) ? (value as any) : "");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [value, editor]);
  if (!editor) return null;
  const B = (label: string, icon: string, run: () => void, active: boolean) =>
    <ToolbarButton label={label} icon={icon} run={run} active={active} />;
  return (
    <div>
      <div className="flex items-center gap-0.5 mb-1.5 flex-wrap" role="toolbar" aria-label="Text formatting">
        {B("Bold", "format_bold", () => editor.chain().focus().toggleBold().run(), editor.isActive("bold"))}
        {B("Italic", "format_italic", () => editor.chain().focus().toggleItalic().run(), editor.isActive("italic"))}
        {B("Strikethrough", "strikethrough_s", () => editor.chain().focus().toggleStrike().run(), editor.isActive("strike"))}
        <span className="w-px h-5 bg-slate-200 mx-1" aria-hidden="true" />
        {B("Heading", "title", () => editor.chain().focus().toggleHeading({ level: 2 }).run(), editor.isActive("heading", { level: 2 }))}
        {B("Subheading", "text_fields", () => editor.chain().focus().toggleHeading({ level: 3 }).run(), editor.isActive("heading", { level: 3 }))}
        <span className="w-px h-5 bg-slate-200 mx-1" aria-hidden="true" />
        {B("Bullet list", "format_list_bulleted", () => editor.chain().focus().toggleBulletList().run(), editor.isActive("bulletList"))}
        {B("Numbered list", "format_list_numbered", () => editor.chain().focus().toggleOrderedList().run(), editor.isActive("orderedList"))}
        {B("Quote", "format_quote", () => editor.chain().focus().toggleBlockquote().run(), editor.isActive("blockquote"))}
        {B("Code block", "code", () => editor.chain().focus().toggleCodeBlock().run(), editor.isActive("codeBlock"))}
      </div>
      <EditorContent editor={editor} />
    </div>
  );
}

/** Read-only render of a saved description doc. Uses a non-editable editor so the markup matches
 *  the editor exactly and nothing from the doc can run (TipTap renders text, not raw HTML). */
export function RichTextView({ doc }: { doc?: ProseMirrorDoc | null }) {
  const editor = useEditor({
    editable: false,
    extensions: EXTENSIONS,
    content: doc && !isEmptyDoc(doc) ? (doc as any) : "",
    editorProps: { attributes: { class: PROSE } },
  });
  useEffect(() => {
    if (editor) editor.commands.setContent(doc && !isEmptyDoc(doc) ? (doc as any) : "");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [doc, editor]);
  if (!editor || isEmptyDoc(doc)) return null;
  return <EditorContent editor={editor} />;
}

export { isEmptyDoc };

// Default export is the editor, so TaskPanel can React.lazy(() => import("./RichText")).
export default RichTextEditor;
