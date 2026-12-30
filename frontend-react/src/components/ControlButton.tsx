import { forwardRef, type ButtonHTMLAttributes, type ReactNode } from "react";

// The work order's control: 34px high, 6px corners, 14px medium, with a 1px ring.
// `touch` makes it 44px high for a phone layout.
export type ControlVariant = "main" | "plain";

const BASE = "inline-flex shrink-0 items-center justify-center gap-1.5 whitespace-nowrap rounded-md text-sm font-medium transition-colors select-none disabled:cursor-not-allowed disabled:bg-slate-100 disabled:text-ink-disabled disabled:shadow-none";
const VARIANT: Record<ControlVariant, string> = {
  main: "bg-primary text-white shadow-control-main hover:bg-primary-container active:bg-primary",
  plain: "bg-white text-ink-primary shadow-control hover:bg-slate-50 active:bg-slate-100",
};

export function controlClass(variant: ControlVariant = "plain", touch = false, extra = "") {
  return [BASE, VARIANT[variant], touch ? `h-11 ${variant === "main" ? "px-4" : "px-3"}` : "hit44 h-[34px] px-3", extra].filter(Boolean).join(" ");
}

type Props = ButtonHTMLAttributes<HTMLButtonElement> & { variant?: ControlVariant; touch?: boolean; icon?: ReactNode; busy?: boolean };

const ControlButton = forwardRef<HTMLButtonElement, Props>(function ControlButton(
  { variant = "plain", touch = false, icon, busy = false, className = "", type = "button", disabled, children, ...rest }, ref) {
  return (
    <button ref={ref} type={type} disabled={disabled || busy} aria-busy={busy || undefined} className={controlClass(variant, touch, className)} {...rest}>
      {icon}{children}
    </button>
  );
});
export default ControlButton;
