/** Selected products a stock document can't take, because Track inventory is off on them. */
export default function LeftOut({ n }: { n: number }) {
  if (n <= 0) return null;
  return <p role="status" className="mb-2 text-xs text-ink-secondary">{n === 1 ? "1 selected product isn't tracked in stock, so it was left out." : `${n} selected products aren't tracked in stock, so they were left out.`}</p>;
}
