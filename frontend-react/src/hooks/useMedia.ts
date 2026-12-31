import { useEffect, useState } from "react";

/** Whether a media query matches now, e.g. useMedia("(min-width: 1024px)"). False where there is no screen (tests). */
export function useMedia(query: string): boolean {
  const [on, setOn] = useState(() => typeof window !== "undefined" && !!window.matchMedia?.(query)?.matches);
  useEffect(() => {
    const mq = window.matchMedia?.(query);
    if (!mq) return;
    const read = () => setOn(mq.matches);
    read();
    mq.addEventListener("change", read);
    return () => mq.removeEventListener("change", read);
  }, [query]);
  return on;
}
