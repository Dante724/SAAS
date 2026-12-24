import { lazy, Suspense } from "react";
import { Routes, Route } from "react-router-dom";
import RouteErrorBoundary from "./components/RouteErrorBoundary";
import RequirePermission from "./components/RequirePermission";

// Each hub is its own chunk: the first page load no longer downloads every screen (the single
// bundle was ~1.3 MB of JS before any route rendered).
const CompanyHub = lazy(() => import("./pages/company/CompanyHub"));
const CatalogHub = lazy(() => import("./pages/catalog/CatalogHub"));
const WorkOrdersHub = lazy(() => import("./pages/orders/WorkOrdersHub"));
const ClientsHub = lazy(() => import("./pages/clients/ClientsHub"));
const AssetsHub = lazy(() => import("./pages/assets/AssetsHub"));
const InventoryHub = lazy(() => import("./pages/inventory/InventoryHub"));
const SalesPOS = lazy(() => import("./pages/sales/SalesPOS"));
const FinanceHub = lazy(() => import("./pages/finance/FinanceHub"));
const InvoicesHub = lazy(() => import("./pages/invoices/InvoicesHub"));
const CashHub = lazy(() => import("./pages/cash/CashHub"));
const ReportsHub = lazy(() => import("./pages/reports/ReportsHub"));
const SettingsHub = lazy(() => import("./pages/settings/SettingsHub"));
const TasksHub = lazy(() => import("./pages/tasks/TasksHub"));
const TimesheetsHub = lazy(() => import("./pages/timesheets/TimesheetsHub"));
const MyWorkHub = lazy(() => import("./pages/timesheets/MyWorkHub"));
const InquiriesHub = lazy(() => import("./pages/inbox/InquiriesHub"));
const ChatsHub = lazy(() => import("./pages/chats/ChatsHub"));
const AppointmentsHub = lazy(() => import("./pages/appointments/AppointmentsHub"));
const MarketingHub = lazy(() => import("./pages/marketing/MarketingHub"));
const MyEarnings = lazy(() => import("./pages/finance/MyEarnings"));
const ActivityLogPage = lazy(() => import("./pages/activity/ActivityLogPage"));
const NotFound = lazy(() => import("./pages/NotFound"));

// ── Route-ownership table (Strangler Fig) ─────────────────────────────
// Flip a module from "legacy" to "react" once it passes the parity gate.
export const ROUTE_OWNERS: Record<string, "legacy" | "react"> = {
  orders: "react",   // Sprint 1 — migrated
  clients: "react",  // Sprint 2 — migrated
  assets: "react",   // Sprint 2 — migrated
  inventory: "react",  // Sprint 3 — migrated
  sales: "react",      // Sprint 4 — migrated
  finance: "react",    // Sprint 5 — migrated
  cash: "react",       // Sprint 6 — migrated
  reports: "react",    // Sprint 7 — migrated
  settings: "react",   // Sprint 8 — migrated
  tasks: "react",      // Sprint 9 — migrated
  inquiries: "react",  // Sprint 9 — migrated
  chats: "react",      // Sprint 9 — migrated
  appointments: "react",   // Sprint 9 — migrated
};

export default function App() {
  return (
    <div className="min-h-screen">
      <RouteErrorBoundary>
      <Suspense fallback={<div className="p-10 text-ink-tertiary text-sm">Loading…</div>}>
      <Routes>
        <Route path="/" element={<CompanyHub />} />
        <Route path="/catalog" element={<CatalogHub />} />
        <Route path="/orders" element={<WorkOrdersHub />} />
        <Route path="/invoices" element={<RequirePermission path="/invoices"><InvoicesHub /></RequirePermission>} />
        <Route path="/clients" element={<RequirePermission path="/clients"><ClientsHub /></RequirePermission>} />
        <Route path="/assets" element={<RequirePermission path="/assets"><AssetsHub /></RequirePermission>} />
        <Route path="/inventory" element={<InventoryHub />} />
        <Route path="/sales" element={<RequirePermission path="/sales"><SalesPOS /></RequirePermission>} />
        <Route path="/finance" element={<RequirePermission path="/finance"><FinanceHub /></RequirePermission>} />
        <Route path="/cash" element={<RequirePermission path="/cash"><CashHub /></RequirePermission>} />
        <Route path="/reports" element={<RequirePermission path="/reports"><ReportsHub /></RequirePermission>} />
        <Route path="/settings" element={<RequirePermission path="/settings"><SettingsHub /></RequirePermission>} />
        <Route path="/tasks" element={<TasksHub />} />
        <Route path="/my-work" element={<MyWorkHub />} />
        <Route path="/timesheets" element={<TimesheetsHub />} />
        <Route path="/inquiries" element={<RequirePermission path="/inquiries"><InquiriesHub /></RequirePermission>} />
        <Route path="/chats" element={<RequirePermission path="/chats"><ChatsHub /></RequirePermission>} />
        <Route path="/appointments" element={<AppointmentsHub />} />
        <Route path="/marketing" element={<MarketingHub />} />
        <Route path="/my-earnings" element={<MyEarnings />} />
        <Route path="/activity" element={<RequirePermission path="/activity"><ActivityLogPage /></RequirePermission>} />
        <Route path="*" element={<NotFound />} />
      </Routes>
      </Suspense>
      </RouteErrorBoundary>
    </div>
  );
}

