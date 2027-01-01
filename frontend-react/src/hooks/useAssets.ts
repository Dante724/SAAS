import { useMe } from "../context/Me";

// Does this shop keep customers' items (Settings › Industry › Asset tracking)? Off hides every place
// that asks for one; work that already has an item still shows it. Before boot, nothing is hidden.
export function useAssets(): boolean {
  return useMe().me?.asset_tracking !== false;
}

/** A job form's layout says whether the shop keeps items. When it differs from what this screen
 *  loaded with (someone flipped the switch meanwhile), load the shop's settings again. */
export function useAssetsCheck(): (layout?: { ref?: string }[]) => void {
  const { me, refresh } = useMe();
  return (layout) => {
    if (layout?.length && typeof me?.asset_tracking === "boolean" && layout.some((i) => i.ref === "sys:asset") !== me.asset_tracking) void refresh();
  };
}
