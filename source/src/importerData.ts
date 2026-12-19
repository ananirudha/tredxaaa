// Live data for the Importer Overview and Import Requests pages: the importer's import
// requests, each active request's documents and verification results, and notifications.
// Everything shown is derived from these API responses; nothing is sample data.

import { useCallback, useEffect, useState } from "react";
import { ApiError } from "./api";
import {
  errorText, notificationsApi, tradeApi,
  type DocumentList, type ImportRequest, type Notification, type Requirements,
} from "./tradeApi";

export type ImporterSnapshot = {
  requests: ImportRequest[];
  /** Documents of active (open / in clearance) requests, by request id. */
  lists: Record<string, DocumentList>;
  notifications: Notification[];
  requirements?: Requirements;
};

/** Requests whose documents are loaded for the dashboard (most recently updated first). */
const MAX_DETAILED = 20;

export function isActive(request: ImportRequest): boolean {
  return request.status === "OPEN" || request.status === "IN_CLEARANCE";
}

export function useImporterSnapshot() {
  const [data, setData] = useState<ImporterSnapshot>();
  const [error, setError] = useState("");
  const [needsBusiness, setNeedsBusiness] = useState(false);
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [requests, notifications, requirements] = await Promise.all([
        tradeApi.listRequests(),
        notificationsApi.list({ size: 5 }).then((page) => page.items).catch(() => [] as Notification[]),
        tradeApi.requirements().catch(() => undefined),
      ]);
      const sorted = [...requests].sort((a, b) => b.updated_at.localeCompare(a.updated_at));
      const detailed = sorted.filter(isActive).slice(0, MAX_DETAILED);
      const lists: Record<string, DocumentList> = {};
      await Promise.all(detailed.map(async (request) => {
        try { lists[request.id] = await tradeApi.documents(request.id); } catch { /* shown as unknown */ }
      }));
      setData({ requests: sorted, lists, notifications, requirements });
      setError("");
      setNeedsBusiness(false);
    } catch (loadError) {
      // Staff viewing the importer dashboard, or an account that isn't approved yet.
      if (loadError instanceof ApiError && loadError.status === 403) setNeedsBusiness(true);
      else setError(errorText(loadError, "Your trade data could not be loaded."));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);
  return { data, error, needsBusiness, loading, reload: load };
}

export type DocumentHealth = {
  total: number; verified: number; withIssues: number; pending: number; processing: number;
  openIssues: number; missing: number; unverified: number;
};

export function documentHealth(list: DocumentList | undefined): DocumentHealth {
  const documents = list?.documents ?? [];
  const status = (s: string) => documents.filter((d) => d.verification?.status === s).length;
  return {
    total: documents.length,
    verified: status("VERIFIED"),
    withIssues: status("ISSUES_FOUND"),
    pending: status("PENDING_REVIEW"),
    processing: status("PROCESSING"),
    openIssues: documents.reduce((n, d) => n + (d.verification?.issues.filter((i) => !i.resolved).length ?? 0), 0),
    missing: list?.missing_types.length ?? 0,
    unverified: documents.filter((d) => !d.verification || d.verification.status === "FAILED").length,
  };
}

export type RequestState = { label: string; tone: string };

/** One status for the request list, from its lifecycle and its documents. */
export function requestState(request: ImportRequest, list: DocumentList | undefined): RequestState {
  if (request.status === "CANCELLED") return { label: "Cancelled", tone: "slate" };
  if (request.status === "COMPLETED") return { label: "Completed", tone: "green" };
  if (request.assignment?.status === "AWAITING_ACCEPTANCE") return { label: "Awaiting agent", tone: "purple" };
  if (request.status === "IN_CLEARANCE") return { label: "In clearance", tone: "blue" };
  if (!list) return { label: "Open", tone: "amber" };
  const health = documentHealth(list);
  if (health.missing > 0) return { label: "Documents missing", tone: "amber" };
  if (health.processing > 0) return { label: "Verifying", tone: "blue" };
  if (!request.submitted_at || health.unverified > 0) return { label: "Ready to verify", tone: "purple" };
  if (health.openIssues > 0) return { label: "Action required", tone: "amber" };
  if (health.pending > 0) return { label: "Pending review", tone: "amber" };
  return { label: "Verified", tone: "green" };
}

export type JourneyStep = { name: string; note: string; done: boolean };

export function journey(request: ImportRequest, list: DocumentList | undefined): JourneyStep[] {
  const health = documentHealth(list);
  const link = request.exporter_link;
  const verified = Boolean(request.submitted_at) && health.total > 0 && health.processing === 0 && health.unverified === 0;
  const agent = request.assignment;
  return [
    { name: "Request created", note: shortDate(request.created_at), done: true },
    {
      name: "Exporter linked",
      note: link?.status === "CONFIRMED" ? link.exporter_company : link?.status === "PENDING_CONFIRMATION" ? "Awaiting exporter" : link?.status === "DECLINED" ? "Declined" : request.exporter_name ?? "Optional",
      done: link?.status === "CONFIRMED" || (!link && Boolean(request.exporter_name)),
    },
    { name: "Documents uploaded", note: health.missing ? `${health.missing} missing` : `${health.total} file${health.total === 1 ? "" : "s"}`, done: health.missing === 0 && health.total > 0 },
    { name: "AI verification", note: health.processing ? "Processing" : !verified ? "Not run yet" : health.openIssues ? `${health.openIssues} open issue${health.openIssues === 1 ? "" : "s"}` : "Complete", done: verified },
    { name: "C&F agent", note: agent ? agent.agent_company : "Not chosen", done: agent?.status === "ACCEPTED" || agent?.status === "COMPLETED" },
    { name: "Clearance complete", note: request.completed_at ? shortDate(request.completed_at) : "Pending", done: request.status === "COMPLETED" },
  ];
}

export type AttentionItem = { priority: "high" | "medium" | "low"; label: string; title: string; detail: string; action: string; page: "Documents" | "Agents" | "Clearance"; requestId: string };

export function attentionItems(snapshot: ImporterSnapshot): AttentionItem[] {
  const items: AttentionItem[] = [];
  for (const request of snapshot.requests.filter(isActive)) {
    const list = snapshot.lists[request.id];
    const health = documentHealth(list);
    const where = `${request.reference} · ${request.title}`;
    if (health.openIssues > 0) items.push({ priority: "high", label: "HIGH", title: `Resolve ${health.openIssues} document issue${health.openIssues === 1 ? "" : "s"}`, detail: where, action: "Review now", page: "Documents", requestId: request.id });
    else if (list && health.missing > 0) items.push({ priority: "medium", label: "TO DO", title: `Upload ${health.missing} required document${health.missing === 1 ? "" : "s"}`, detail: where, action: "Upload", page: "Documents", requestId: request.id });
    else if (list && (!request.submitted_at || health.unverified > 0) && health.processing === 0) items.push({ priority: "medium", label: "TO DO", title: "Start AI verification", detail: where, action: "Verify", page: "Documents", requestId: request.id });
    else if (list && !request.assignment && request.submitted_at && health.processing === 0) items.push({ priority: "low", label: "NEXT", title: "Choose a C&F agent", detail: where, action: "Find agent", page: "Agents", requestId: request.id });
    if (request.exporter_link?.status === "DECLINED") items.push({ priority: "medium", label: "UPDATE", title: `${request.exporter_link.exporter_company} declined the link`, detail: where, action: "Open", page: "Documents", requestId: request.id });
    if (request.assignment?.status === "AWAITING_ACCEPTANCE") items.push({ priority: "low", label: "WAITING", title: `${request.assignment.agent_company} hasn't accepted yet`, detail: where, action: "View", page: "Clearance", requestId: request.id });
  }
  const order = { high: 0, medium: 1, low: 2 };
  return items.sort((a, b) => order[a.priority] - order[b.priority]);
}

export function shortDate(value: string): string {
  return new Date(value).toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

export function timeAgo(value: string): string {
  const minutes = Math.round((Date.now() - new Date(value).getTime()) / 60000);
  if (minutes < 1) return "Just now";
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} hour${hours === 1 ? "" : "s"} ago`;
  const days = Math.round(hours / 24);
  return days === 1 ? "Yesterday" : days < 7 ? `${days} days ago` : shortDate(value);
}
