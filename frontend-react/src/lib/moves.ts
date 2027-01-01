import { useRef } from "react";

/** Saves for cards that are moved by hand. Moves of one card reach the server one after the other, and
 *  only the last one reports back: an earlier reply can't pull a card out of where it was put since. */
export function useMoves<T extends { id: string }>() {
  const live = useRef(new Map<string, { saved: T; turn: number; tail: Promise<unknown> }>());
  return {
    /** True while a move is still being saved. */
    busy: () => live.current.size > 0,
    /** `send` gets the card as last saved and answers with the card as it is once saved. `settled` gets the card's last saved state,
     *  with the error when this move was refused. */
    run(before: T, send: (saved: T) => Promise<T>, settled: (saved: T, err?: any) => void) {
      const m = live.current.get(before.id) || { saved: before, turn: 0, tail: Promise.resolve() };
      live.current.set(before.id, m);
      const turn = ++m.turn;
      m.tail = m.tail.then(async () => {
        let err: any;
        try { m.saved = await send(m.saved); } catch (e) { err = e || new Error("Try again"); }
        if (m.turn !== turn) return;
        live.current.delete(before.id);
        settled(m.saved, err);
      });
    },
  };
}
