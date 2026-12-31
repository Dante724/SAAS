import { useId } from "react";

// The Teckli logo: a folded-ribbon "T", then "Teckli" with blue arms on the k and a blue dot on the i.
// On light surfaces the ribbon runs blue to navy and the letters are slate; on dark (html.dark) the
// ribbon is silver over light blue and the letters are white.
// The website draws the same paths (website/src/partials/sprite.html), and /static/icons/teckli-mark.svg
// and the PWA icons are the mark on a navy tile, so keep them in step.

const BAR = "M221 380L288 287Q302 267 326 267H647L582 361Q568 380 546 380Z";
const STEM = "M424 380H490V526L346 634V474C346 428 382 402 424 380Z";
const LETTERS = "M666 352H851Q854 352 854 355V390Q854 393 851 393H782V566Q782 569 779 569H737Q734 569 734 566V393H666Q663 393 663 390V355Q663 352 666 352Z M1003 500H880C886 522 903 536 928 536C945 536 958 530 968 520Q971 517 974 520L992 541Q994 544 992 546C976 563 953 572 924 572C869 572 833 536 833 486C833 436 870 399 920 399C969 399 1005 434 1005 488Q1005 500 1003 500ZM879 472H961C958 449 943 435 921 435C898 435 882 449 879 472Z M1181 428Q1183 430 1181 433L1160 455Q1157 458 1154 455C1144 444 1131 438 1115 438C1088 438 1069 458 1069 486C1069 513 1088 532 1115 532C1131 532 1143 526 1153 515Q1156 512 1159 514L1180 537Q1182 540 1180 543C1164 562 1141 572 1112 572C1060 572 1022 536 1022 486C1022 436 1060 399 1112 399C1141 399 1165 409 1181 428Z M1203 348H1249V569H1203ZM1411 348H1457V569H1411ZM1500 416H1546V569H1500Z";
const K_UP = "M1249 482L1323 402H1382L1306 482Z";
const K_DOWN = "M1249 482H1306L1382 569H1323Z";

function Ribbon({ id }: { id: string }) {
  return (
    <>
      <defs>
        <linearGradient id={`${id}b`} gradientUnits="userSpaceOnUse" x1="235" y1="370" x2="600" y2="290">
          <stop offset="0" stopColor="#004bff" /><stop offset=".5" stopColor="#0030b4" /><stop offset="1" stopColor="#001257" />
        </linearGradient>
        <linearGradient id={`${id}s`} gradientUnits="userSpaceOnUse" x1="0" y1="380" x2="0" y2="610">
          <stop offset="0" stopColor="#003bd0" /><stop offset="1" stopColor="#004dff" />
        </linearGradient>
        <linearGradient id={`${id}v`} gradientUnits="userSpaceOnUse" x1="235" y1="0" x2="640" y2="0">
          <stop offset=".25" stopColor="#fff" /><stop offset="1" stopColor="#a9b5c8" />
        </linearGradient>
      </defs>
      <g className="dark:hidden"><path fill={`url(#${id}b)`} d={BAR} /><path fill={`url(#${id}s)`} d={STEM} /></g>
      <g className="hidden dark:block"><path fill={`url(#${id}v)`} d={BAR} /><path fill="#7aa7ff" d={STEM} /></g>
    </>
  );
}

function Letters() {
  return (
    <>
      <path className="fill-[#3d4759] dark:fill-white" fillRule="evenodd" d={LETTERS} />
      <path className="fill-[#0047f5] dark:fill-[#7aa7ff]" d={K_UP} />
      <path className="fill-[#0037c4] dark:fill-[#5b8df5]" d={K_DOWN} />
      <circle className="fill-[#0043dc] dark:fill-[#7aa7ff]" cx="1521" cy="368" r="28" />
    </>
  );
}

const useSvgId = () => useId().replace(/:/g, "");

/** The "T" alone, in a square box. */
export function TeckliMark({ size = 32, className = "" }: { size?: number; className?: string }) {
  const id = useSvgId();
  return (
    <svg width={size} height={size} viewBox="219 235.5 430 430" className={`shrink-0 ${className}`} aria-hidden="true">
      <Ribbon id={id} />
    </svg>
  );
}

/** The name alone, for places that set it beside a separate mark. */
export function TeckliWordmark({ height = 16, className = "" }: { height?: number; className?: string }) {
  return (
    <svg width={Math.round((height * 890) / 234)} height={height} viewBox="661 339 890 234" className={`shrink-0 ${className}`} aria-hidden="true">
      <Letters />
    </svg>
  );
}

/** The full logo: mark and name in one drawing. */
export function TeckliLogo({ size = 32, className = "" }: { size?: number; className?: string }) {
  const id = useSvgId();
  return (
    <svg width={Math.round((size * 1332) / 371)} height={size} viewBox="219 265 1332 371" className={`shrink-0 ${className}`} aria-hidden="true">
      <Ribbon id={id} />
      <Letters />
    </svg>
  );
}
