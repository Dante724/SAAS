// The pen of the drawn symbols: shapes on a 24px grid as path data.

/** A rounded box. */
export const box = (x: number, y: number, w: number, h: number, r: number) =>
  `M${x + r} ${y}h${w - 2 * r}a${r} ${r} 0 0 1 ${r} ${r}v${h - 2 * r}a${r} ${r} 0 0 1 ${-r} ${r}h${-(w - 2 * r)}a${r} ${r} 0 0 1 ${-r} ${-r}v${-(h - 2 * r)}a${r} ${r} 0 0 1 ${r} ${-r}z`;
export const ring = (x: number, y: number, r: number) => `M${x - r} ${y}a${r} ${r} 0 1 1 ${2 * r} 0a${r} ${r} 0 1 1 ${-2 * r} 0z`;
export const dot = (x: number, y: number) => `M${x} ${y}h.01`;
export const dots = (...at: [number, number][]) => at.map(([x, y]) => dot(x, y)).join("");

export type Drawing = { fill: string; lines: string[] };
/** The outline is also the light area. */
export const solid = (outline: string, ...lines: string[]): Drawing => ({ fill: outline, lines: [outline, ...lines] });
/** Several outlines that are all light. */
export const parts = (outlines: string[], ...lines: string[]): Drawing => ({ fill: outlines.join(""), lines: [...outlines, ...lines] });
