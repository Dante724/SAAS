// Laying Overview out without holes. Blocks are wide (two thirds) or narrow (one third).
// A wide and a narrow block that follow each other share a row; a block with no partner
// takes the whole row, so leaving one out (no right, switched off) never leaves a gap.
export type Packed = { id: string; span: 1 | 2 | 3 };
export function packRows(items: { id: string; wide: boolean }[]): Packed[][] {
  const rows: Packed[][] = [];
  for (let i = 0; i < items.length; i++) {
    const a = items[i], b = items[i + 1];
    if (b && a.wide !== b.wide) { rows.push([{ id: a.id, span: a.wide ? 2 : 1 }, { id: b.id, span: b.wide ? 2 : 1 }]); i++; }
    else rows.push([{ id: a.id, span: 3 }]);
  }
  return rows;
}
