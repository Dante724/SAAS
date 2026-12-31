import { useCallback, useEffect, useRef, useState } from "react";
import { useEditor, EditorContent } from "@tiptap/react";
import StarterKit from "@tiptap/starter-kit";
import Underline from "@tiptap/extension-underline";
import TaskList from "@tiptap/extension-task-list";
import TaskItem from "@tiptap/extension-task-item";
import Placeholder from "@tiptap/extension-placeholder";
import { M } from "../../components/Shell";

type Props = {
  html: string;
  onSave: (html: string, plain: string) => void;
};

export default function TaskRichEditor({ html, onSave }: Props) {
  const saved = useRef(html);
  const [focused, setFocused] = useState(false);
  const editor = useEditor({
    extensions: [
      StarterKit.configure({ heading: { levels: [2, 3] }, codeBlock: false, code: false, horizontalRule: false }),
      Underline,
      TaskList,
      TaskItem.configure({ nested: true }),
      Placeholder.configure({ placeholder: "Add details, checklists, or notes\u2026" }),
    ],
    content: html || "",
    editorProps: {
      attributes: { class: "task-rich-editor prose prose-xs focus:outline-none min-h-[4.5rem] max-h-[20rem] overflow-y-auto px-3 py-2.5 text-[13px] text-ink-primary leading-[1.65]" },
    },
    onFocus: () => setFocused(true),
    onBlur: () => setFocused(false),
  });

  useEffect(() => {
    if (!editor || editor.isDestroyed) return;
    if (html !== saved.current) {
      saved.current = html;
      const pos = editor.state.selection.anchor;
      editor.commands.setContent(html || "");
      try { editor.commands.focus(Math.min(pos, editor.state.doc.content.size)); } catch { /* noop */ }
    }
  }, [html, editor]);

  const flush = useCallback(() => {
    if (!editor || editor.isDestroyed) return;
    const h = editor.getHTML();
    const isEmpty = h === "<p></p>" || h === "";
    const next = isEmpty ? "" : h;
    if (next === saved.current) return;
    saved.current = next;
    onSave(next, editor.getText());
  }, [editor, onSave]);

  useEffect(() => { if (!focused && editor && !editor.isDestroyed) flush(); }, [focused, flush, editor]);

  if (!editor) return null;

  const tb = (icon: string, cmd: () => boolean, active: string, label: string, shortcut?: string) => (
    <button type="button" aria-label={label} title={shortcut ? `${label} (${shortcut})` : label}
      onMouseDown={(e) => { e.preventDefault(); cmd(); }}
      className={`w-7 h-7 rounded-md flex items-center justify-center transition-colors duration-100
        ${editor.isActive(active) ? "bg-primary/10 text-primary" : "text-ink-tertiary hover:text-ink-secondary hover:bg-slate-100"}`}>
      <M n={icon} c="text-[15px]" />
    </button>
  );

  const sep = <span className="w-px h-4 bg-slate-200/80 mx-0.5 flex-shrink-0" />;

  return (
    <div className={`rounded-lg border bg-white transition-all duration-200
      ${focused ? "border-primary/40 ring-2 ring-primary/10 shadow-sm" : "border-slate-200 hover:border-slate-300"}`}>
      <div className={`flex items-center gap-0.5 px-1.5 py-1 border-b transition-colors duration-200
        ${focused ? "border-slate-200 bg-slate-50/50" : "border-slate-100 bg-slate-50/30"}`}>
        {tb("format_bold", () => editor.chain().focus().toggleBold().run(), "bold", "Bold", "\u2318B")}
        {tb("format_italic", () => editor.chain().focus().toggleItalic().run(), "italic", "Italic", "\u2318I")}
        {tb("format_underlined", () => editor.chain().focus().toggleUnderline().run(), "underline", "Underline", "\u2318U")}
        {tb("format_strikethrough", () => editor.chain().focus().toggleStrike().run(), "strike", "Strikethrough")}
        {sep}
        {tb("format_list_bulleted", () => editor.chain().focus().toggleBulletList().run(), "bulletList", "Bullet list")}
        {tb("format_list_numbered", () => editor.chain().focus().toggleOrderedList().run(), "orderedList", "Numbered list")}
        {tb("checklist", () => editor.chain().focus().toggleTaskList().run(), "taskList", "To-do list")}
        {sep}
        {tb("format_quote", () => editor.chain().focus().toggleBlockquote().run(), "blockquote", "Quote")}
        {tb("title", () => editor.chain().focus().toggleHeading({ level: 3 }).run(), "heading", "Heading")}
      </div>
      <EditorContent editor={editor} />
    </div>
  );
}
