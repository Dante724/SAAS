import { useMe } from "../context/Me";

// Does this shop keep customers' items (Settings › Industry › Asset tracking)? Off hides every place
// that asks for one; work that already has an item still shows it. Before boot, nothing is hidden.
export function useAssets(): boolean {
  return useMe().me?.asset_tracking !== false;
}
