// The open job's side of the customer box: what stands in the way of a change, and the change
// itself, sent with the job's version like every other header save (orderVersion.ts).
import { api } from "../../api/client";
import type { ChangeCheck, JobLink } from "../../components/customerBox/server";
import { forgetOrderVersion, isStaleOrder, orderVersion, rememberOrderVersion } from "./orderVersion";

export function jobCustomer(orderId: string): JobLink {
  const base = `/orders/${encodeURIComponent(orderId)}`;
  return {
    check: (clientId) => api.get<ChangeCheck>(`${base}/customer-change${clientId ? `?client_id=${encodeURIComponent(clientId)}` : ""}`),
    attach: async (clientId, moveItems) => {
      const v = orderVersion(orderId);
      try {
        const r = await api.post<{ updated_at?: string }>(`${base}/customer`, { client_id: clientId, move_items: moveItems }, v ? { "If-Match": v } : undefined);
        rememberOrderVersion(orderId, r?.updated_at);
      } catch (e) {
        if (isStaleOrder(e)) forgetOrderVersion(orderId);   // the reload brings the current one
        throw e;
      }
    },
    isStale: isStaleOrder,
  };
}
