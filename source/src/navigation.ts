import type { Page, Role } from "./types";

export const roleNavigation: Record<Role, { label: string; page: Page; icon: string }[]> = {
  Importer: [
    { label: "Overview", page: "Overview", icon: "grid" }, { label: "Find Exporters", page: "Marketplace", icon: "search" },
    { label: "Import Requests", page: "Requests", icon: "file" }, { label: "Orders", page: "Orders", icon: "box" },
    { label: "Document Center", page: "Documents", icon: "file" }, { label: "Find C&F Agents", page: "Agents", icon: "users" },
    { label: "Clearance Management", page: "Clearance", icon: "shield" },
    { label: "Shipment Tracking", page: "Shipments", icon: "truck" }, { label: "Messages", page: "Messages", icon: "chat" },
    { label: "Compliance AI", page: "Compliance", icon: "shield" },
  ],
  Exporter: [
    { label: "Overview", page: "Overview", icon: "grid" }, { label: "My Products", page: "Orders", icon: "box" },
    { label: "Find Importers", page: "Marketplace", icon: "search" }, { label: "Buyer Requests", page: "Orders", icon: "file" },
    { label: "Quotations", page: "Orders", icon: "file" }, { label: "Document Center", page: "Documents", icon: "file" },
    { label: "Find C&F Agents", page: "Agents", icon: "users" }, { label: "C&F Coordination", page: "Clearance", icon: "shield" },
    { label: "Shipment Tracking", page: "Shipments", icon: "truck" },
    { label: "Messages", page: "Messages", icon: "chat" },
  ],
  "C&F Agent": [
    { label: "Overview", page: "Overview", icon: "grid" }, { label: "My Assignments", page: "Orders", icon: "box" },
    { label: "Clearance Management", page: "Clearance", icon: "shield" }, { label: "Document Review", page: "Documents", icon: "file" },
    { label: "Client Management", page: "Marketplace", icon: "users" }, { label: "Shipment Tracking", page: "Shipments", icon: "truck" },
    { label: "Messages", page: "Messages", icon: "chat" },
  ],
  Administrator: [
    { label: "Overview", page: "Overview", icon: "grid" }, { label: "User Management", page: "Marketplace", icon: "users" },
    { label: "Business Verification", page: "Documents", icon: "shield" }, { label: "Trade Monitoring", page: "Orders", icon: "box" },
    { label: "Reports & Analytics", page: "Shipments", icon: "truck" }, { label: "AI System Monitoring", page: "Compliance", icon: "sparkle" },
    { label: "Audit Logs", page: "Messages", icon: "file" },
  ],
};
