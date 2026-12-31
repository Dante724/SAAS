/** Words typed before there was an editor, or on a phone, as the editor's own markup. */
export const plainToHtml = (text: string) => text.split("\n")
  .map((l) => `<p>${l.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")}</p>`).join("");
