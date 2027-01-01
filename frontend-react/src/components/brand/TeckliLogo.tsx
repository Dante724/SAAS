// The Teckli logo, drawn from the owner's artwork: three linked wrench arms, and "Teckli" with a blue dot on the i.
// On light surfaces the symbol is blue and the name navy; on dark (html.dark) the symbol is light blue and the name white.
// The website draws the same paths (website/src/partials/sprite.html), and /static/icons/teckli-mark.svg and the
// PWA icons are the symbol on a navy tile, so keep them in step.

const ARMS = "M942.5 723.5L1103.9 1003A52 52 0 0 1 1058.8 1081L577 1081M547 827L1093 827A52 52 0 0 0 1138 749L1132.5 739.5M492.9 932.7L170.1 932.7A52 52 0 0 1 125.1 854.7L366 437.4M601 538.4L328 1011.3A52 52 0 0 0 373 1089.3L384 1089.3M536.5 438.7L697.9 159.2A52 52 0 0 1 788 159.2L1028.9 576.5M823.9 729.5L550.9 256.6A52 52 0 0 0 460.8 256.6L455.3 266.1";
const RINGS = [[907, 662], [564, 933], [501, 500]];
const NAME = "M51 40H332V92H219V404H162V92H51ZM541 291H342C344 337 374 365 416 365C451 365 477 349 490 320L531 343C511 387 468 412 416 412C340 412 287 357 287 276C287 196 340 139 415 139C490 139 541 192 541 271ZM343 248H486C481 210 454 187 415 187C376 187 348 211 343 248ZM816 238L763 250C754 210 728 187 692 187C643 187 612 222 612 276C612 330 643 365 692 365C729 365 757 341 766 301L818 313C804 375 755 412 692 412C611 412 557 356 557 276C557 195 611 139 692 139C756 139 803 176 816 238ZM846 40H900V248L1008 147H1080L952 270L1083 404H1012L905 296H900V404H846ZM1099 40H1154V404H1099ZM1200 147H1255V404H1200Z";

function Symbol() {
  return (
    <g fill="none" className="stroke-[#174ac2] dark:stroke-[#7fa8ff]">
      <path strokeWidth="80" d={ARMS} />
      {RINGS.map(([x, y]) => <circle key={x} cx={x} cy={y} r="71.5" strokeWidth="63" />)}
    </g>
  );
}

function Name() {
  return (
    <>
      <path className="fill-[#071633] dark:fill-white" fillRule="evenodd" d={NAME} />
      <circle className="fill-[#174ac2] dark:fill-[#7fa8ff]" cx="1228" cy="77" r="37" />
    </>
  );
}

/** The symbol alone, in a square box. */
export function TeckliMark({ size = 32, className = "" }: { size?: number; className?: string }) {
  return (
    <svg width={size} height={size} viewBox="75 48 1120 1120" className={`shrink-0 ${className}`} aria-hidden="true">
      <Symbol />
    </svg>
  );
}

/** The name alone, for places that set it beside a separate symbol. */
export function TeckliWordmark({ height = 16, className = "" }: { height?: number; className?: string }) {
  return (
    <svg width={Math.round((height * 1216) / 374)} height={height} viewBox="50 39 1216 374" className={`shrink-0 ${className}`} aria-hidden="true">
      <Name />
    </svg>
  );
}

/** The full logo: symbol and name in one drawing. */
export function TeckliLogo({ size = 24, className = "" }: { size?: number; className?: string }) {
  return (
    <svg width={Math.round((size * 4625) / 1037)} height={size} viewBox="80 90 4625 1037" className={`shrink-0 ${className}`} aria-hidden="true">
      <Symbol />
      <g transform="translate(1537.5 53.5) scale(2.5)"><Name /></g>
    </svg>
  );
}
