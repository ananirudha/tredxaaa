// Clearance cases: one per importer + import request, linking the importer's authorization,
// the assigned C&F agent's acceptance, the AI Bill of Entry draft, the agent's review and the
// customs clearance record.
//
// Like the Document Center, this prototype keeps its data in browser IndexedDB, so both
// accounts must use the same browser. The importer's documents are never copied: the agent
// reads them live from the importer's Document Center workspace, so new and replaced files
// appear without another upload. Production needs a backend that stores cases and documents
// and enforces that only the authorized agent can read them.

import { DOCUMENTS_CHANGED_CHANNEL, loadWorkspaceDocuments, type VerificationDocument } from "./DocumentVerification";

export const CLEARANCE_CHANGED_CHANNEL = "tradexa-clearance-changed";
const DATABASE_NAME = "tradexa-clearance";
const DATABASE_VERSION = 1;
const STORE_NAME = "cases";
const ASSIGNMENT_KEY = "tradexa-cf-assignment";
const BILL_OF_ENTRY_ENDPOINT = import.meta.env.VITE_BILL_OF_ENTRY_ENDPOINT?.replace(/\/$/, "");

export const billOfEntryServiceConfigured = Boolean(BILL_OF_ENTRY_ENDPOINT);

// ---- C&F agencies -------------------------------------------------------------------------

export const CF_AGENCIES = [
  { id: "eastern-cf", name: "Eastern C&F Associates" },
  { id: "bay-clearing", name: "Bay Clearing Solutions" },
  { id: "greenline-cf", name: "Greenline Logistics & C&F" },
] as const;

export function agencyName(agentId: string): string {
  return CF_AGENCIES.find((agency) => agency.id === agentId)?.name ?? agentId;
}

// ---- types --------------------------------------------------------------------------------

export type CaseStatus = "Awaiting acceptance" | "Accepted";

export type DraftField = {
  key: string;
  label: string;
  group: string;
  /** Exactly what the AI service returned; null when it found no value. Never edited. */
  aiValue: string | null;
  /** The current value. Empty means pending. */
  value: string;
  sourceDocument?: string;
  page?: number;
  /** 0–1, as returned by the AI service. */
  confidence?: number;
  comment?: string;
};

export type DraftIssue = { field?: string; explanation: string; values?: { document: string; value: string; page?: number }[] };

export type DraftVersion = {
  id: string;
  version: number;
  kind: "AI draft" | "Manual draft" | "Agent revision" | "Finalized";
  createdAt: string;
  createdBy: string;
  fields: DraftField[];
  missingInformation: DraftIssue[];
  inconsistencies: DraftIssue[];
  generalComment?: string;
  basedOn: { documentId: string; versionId: string; type: string; fileName: string }[];
  aiDraftId?: string;
  finalizedBy?: string;
};

export type StoredFile = { id: string; name: string; size: number; mimeType: string; uploadedAt: string; uploadedBy: string; file: Blob };

export type ClearanceDocument = StoredFile & { type: string };

export type StatusUpdate = { id: string; stage: string; note: string; at: string; by: string; documentIds: string[] };

export type ClearanceCase = {
  id: string;
  importRequestId: string;
  importerWorkspaceId: string;
  importerName: string;
  agentId: string;
  agentName: string;
  status: CaseStatus;
  authorizedAt: string;
  authorizedBy: string;
  acceptedAt?: string;
  acceptedBy?: string;
  /** Latest importer document version the agent has seen, per document. */
  seenVersions: Record<string, string>;
  drafts: DraftVersion[];
  clearanceDocuments: ClearanceDocument[];
  statusUpdates: StatusUpdate[];
  createdAt: string;
  updatedAt: string;
};

// ---- Bill of Entry fields -----------------------------------------------------------------

export const BOE_FIELDS: { key: string; label: string; group: string }[] = [
  { key: "importerName", label: "Importer name", group: "Parties" },
  { key: "importerBin", label: "Importer BIN", group: "Parties" },
  { key: "importerAddress", label: "Importer address", group: "Parties" },
  { key: "exporterName", label: "Exporter / supplier name", group: "Parties" },
  { key: "exporterAddress", label: "Exporter address", group: "Parties" },
  { key: "customsOffice", label: "Customs office / port of entry", group: "Shipment & transport" },
  { key: "portOfLoading", label: "Port of loading", group: "Shipment & transport" },
  { key: "countryOfExport", label: "Country of export", group: "Shipment & transport" },
  { key: "countryOfOrigin", label: "Country of origin", group: "Shipment & transport" },
  { key: "vesselVoyage", label: "Vessel / voyage", group: "Shipment & transport" },
  { key: "billOfLadingNumber", label: "B/L number", group: "Shipment & transport" },
  { key: "billOfLadingDate", label: "B/L date", group: "Shipment & transport" },
  { key: "lcNumber", label: "LC number", group: "Commercial & financial" },
  { key: "lcDate", label: "LC date", group: "Commercial & financial" },
  { key: "invoiceNumber", label: "Commercial invoice number", group: "Commercial & financial" },
  { key: "invoiceDate", label: "Commercial invoice date", group: "Commercial & financial" },
  { key: "invoiceValue", label: "Invoice value", group: "Commercial & financial" },
  { key: "currency", label: "Currency", group: "Commercial & financial" },
  { key: "incoterms", label: "Incoterms", group: "Commercial & financial" },
  { key: "freight", label: "Freight amount", group: "Commercial & financial" },
  { key: "insurance", label: "Insurance amount", group: "Commercial & financial" },
  { key: "importPermitNumber", label: "Import permit / NOC number", group: "Commercial & financial" },
  { key: "hsCode", label: "HS code", group: "Goods" },
  { key: "goodsDescription", label: "Description of goods", group: "Goods" },
  { key: "quantity", label: "Quantity and unit", group: "Goods" },
  { key: "packages", label: "Number and kind of packages", group: "Goods" },
  { key: "grossWeight", label: "Gross weight", group: "Goods" },
  { key: "netWeight", label: "Net weight", group: "Goods" },
];

export function emptyFields(): DraftField[] {
  return BOE_FIELDS.map((field) => ({ ...field, aiValue: null, value: "" }));
}

// ---- customs clearance --------------------------------------------------------------------

export const CLEARANCE_DOCUMENT_TYPES = [
  { type: "Final Bill of Entry", optional: false },
  { type: "Customs Assessment Notice", optional: false },
  { type: "Duty/Tax Payment Challan", optional: false },
  { type: "Inspection Report", optional: true },
  { type: "Customs Release Order", optional: false },
  { type: "Port Gate Pass", optional: false },
  { type: "Other supporting document", optional: true },
];

export const CLEARANCE_STAGES = [
  { stage: "Bill of Entry submitted to Customs", document: "Final Bill of Entry" },
  { stage: "Customs assessment received", document: "Customs Assessment Notice" },
  { stage: "Duties and taxes paid", document: "Duty/Tax Payment Challan" },
  { stage: "Physical inspection", document: "Inspection Report", optional: true },
  { stage: "Customs release order issued", document: "Customs Release Order" },
  { stage: "Port gate pass issued", document: "Port Gate Pass" },
] as const;

export function latestUpdateForStage(clearanceCase: ClearanceCase, stage: string): StatusUpdate | undefined {
  return [...clearanceCase.statusUpdates].reverse().find((update) => update.stage === stage);
}

// ---- storage ------------------------------------------------------------------------------

function openDatabase(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(DATABASE_NAME, DATABASE_VERSION);
    request.onupgradeneeded = () => {
      if (!request.result.objectStoreNames.contains(STORE_NAME)) {
        request.result.createObjectStore(STORE_NAME, { keyPath: "id" });
      }
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error ?? new Error("Clearance records could not be opened."));
  });
}

export function caseId(importerWorkspaceId: string, importRequestId: string): string {
  return `${importerWorkspaceId}::${importRequestId.trim().toUpperCase()}`;
}

export async function listCases(): Promise<ClearanceCase[]> {
  const database = await openDatabase();
  return new Promise((resolve, reject) => {
    const request = database.transaction(STORE_NAME, "readonly").objectStore(STORE_NAME).getAll();
    request.onsuccess = () => resolve((request.result as ClearanceCase[]).sort((a, b) => b.updatedAt.localeCompare(a.updatedAt)));
    request.onerror = () => reject(request.error ?? new Error("Clearance records could not be loaded."));
  });
}

export async function getCase(id: string): Promise<ClearanceCase | undefined> {
  const database = await openDatabase();
  return new Promise((resolve, reject) => {
    const request = database.transaction(STORE_NAME, "readonly").objectStore(STORE_NAME).get(id);
    request.onsuccess = () => resolve(request.result as ClearanceCase | undefined);
    request.onerror = () => reject(request.error ?? new Error("The clearance record could not be loaded."));
  });
}

async function putCase(clearanceCase: ClearanceCase): Promise<ClearanceCase> {
  const database = await openDatabase();
  const saved = { ...clearanceCase, updatedAt: new Date().toISOString() };
  await new Promise<void>((resolve, reject) => {
    const transaction = database.transaction(STORE_NAME, "readwrite");
    transaction.objectStore(STORE_NAME).put(saved);
    transaction.oncomplete = () => resolve();
    transaction.onerror = () => reject(transaction.error ?? new Error("The clearance record could not be saved."));
    transaction.onabort = () => reject(transaction.error ?? new Error("The clearance record could not be saved."));
  });
  if (typeof BroadcastChannel !== "undefined") {
    const channel = new BroadcastChannel(CLEARANCE_CHANGED_CHANNEL);
    channel.postMessage({ id: saved.id });
    channel.close();
  }
  return saved;
}

/** Apply a change to the stored record (not a stale copy), so concurrent edits are kept. */
export async function updateCase(id: string, change: (current: ClearanceCase) => ClearanceCase): Promise<ClearanceCase> {
  const current = await getCase(id);
  if (!current) throw new Error("This assignment no longer exists.");
  return putCase(change(current));
}

/** Calls back when cases or importer documents change in this or another tab, or the tab regains focus. */
export function subscribeToChanges(callback: () => void): () => void {
  const channels = typeof BroadcastChannel === "undefined"
    ? []
    : [new BroadcastChannel(CLEARANCE_CHANGED_CHANNEL), new BroadcastChannel(DOCUMENTS_CHANGED_CHANNEL)];
  channels.forEach((channel) => { channel.onmessage = () => callback(); });
  const onVisible = () => { if (document.visibilityState === "visible") callback(); };
  document.addEventListener("visibilitychange", onVisible);
  return () => {
    channels.forEach((channel) => channel.close());
    document.removeEventListener("visibilitychange", onVisible);
  };
}

// ---- assignment record (shared with the importer's "Find C&F Agent" button) -----------------

export type AssignmentRecord = {
  status: "assigned";
  agentId: string;
  agentName?: string;
  importRequestId?: string;
  importerWorkspaceId?: string;
  caseId?: string;
  assignedAt?: string;
};

export function readAssignmentRecord(): AssignmentRecord | undefined {
  try {
    const saved = JSON.parse(window.localStorage.getItem(ASSIGNMENT_KEY) ?? "null") as Partial<AssignmentRecord> | null;
    if (saved?.status === "assigned" && typeof saved.agentId === "string" && saved.agentId) return saved as AssignmentRecord;
  } catch {
    // unreadable record: treat as no assignment
  }
  return undefined;
}

/**
 * The importer authorizes an agent for one import request. If that request already has an
 * agent, the existing assignment is returned unchanged: no reassignment, no second authorization.
 */
export async function authorizeAgent(input: {
  importerWorkspaceId: string;
  importerName: string;
  importRequestId: string;
  agentId: string;
  authorizedBy: string;
  authorizedAt?: string;
}): Promise<{ clearanceCase: ClearanceCase; existing: boolean }> {
  const importRequestId = input.importRequestId.trim().toUpperCase();
  if (!importRequestId) throw new Error("Enter the import request reference this agent will handle.");
  const id = caseId(input.importerWorkspaceId, importRequestId);
  const existing = await getCase(id);
  if (existing) return { clearanceCase: existing, existing: true };
  const now = new Date().toISOString();
  const clearanceCase = await putCase({
    id,
    importRequestId,
    importerWorkspaceId: input.importerWorkspaceId,
    importerName: input.importerName,
    agentId: input.agentId,
    agentName: agencyName(input.agentId),
    status: "Awaiting acceptance",
    authorizedAt: input.authorizedAt ?? now,
    authorizedBy: input.authorizedBy,
    seenVersions: {},
    drafts: [],
    clearanceDocuments: [],
    statusUpdates: [],
    createdAt: now,
    updatedAt: now,
  });
  const previous = readAssignmentRecord();
  // An earlier assignment that was never linked to a request is kept and completed here.
  window.localStorage.setItem(ASSIGNMENT_KEY, JSON.stringify({
    ...previous,
    status: "assigned",
    agentId: input.agentId,
    agentName: clearanceCase.agentName,
    importRequestId,
    importerWorkspaceId: input.importerWorkspaceId,
    caseId: id,
    assignedAt: previous?.assignedAt ?? clearanceCase.authorizedAt,
  } satisfies AssignmentRecord));
  return { clearanceCase, existing: false };
}

export function acceptAssignment(id: string, acceptedBy: string): Promise<ClearanceCase> {
  return updateCase(id, (current) => current.status === "Accepted"
    ? current
    : { ...current, status: "Accepted", acceptedAt: new Date().toISOString(), acceptedBy });
}

// ---- importer documents (read live, never copied) -------------------------------------------

export function latestFile(document: VerificationDocument) {
  return document.versions[document.versions.length - 1];
}

export async function loadCaseDocuments(clearanceCase: ClearanceCase): Promise<VerificationDocument[]> {
  const workspace = await loadWorkspaceDocuments(clearanceCase.importerWorkspaceId);
  return workspace.documents.filter((document) => !document.removed
    && document.versions.length > 0
    && document.importRequestId.trim().toUpperCase() === clearanceCase.importRequestId);
}

// ---- AI Bill of Entry draft ------------------------------------------------------------------

function parseIssue(value: unknown): DraftIssue | undefined {
  if (!value || typeof value !== "object") return undefined;
  const item = value as Record<string, unknown>;
  if (typeof item.explanation !== "string" || !item.explanation.trim()) return undefined;
  const values = Array.isArray(item.values)
    ? item.values.flatMap((entry) => {
      if (!entry || typeof entry !== "object") return [];
      const v = entry as Record<string, unknown>;
      return typeof v.document === "string" && typeof v.value === "string"
        ? [{ document: v.document, value: v.value, page: typeof v.page === "number" && v.page >= 1 ? v.page : undefined }]
        : [];
    })
    : undefined;
  return { field: typeof item.field === "string" ? item.field : undefined, explanation: item.explanation, values };
}

/**
 * Send the importer's current documents to the configured AI service. Fields the service does
 * not return, or returns without a value, stay empty and are shown as pending.
 */
export async function generateBillOfEntryDraft(clearanceCase: ClearanceCase, documents: VerificationDocument[], createdBy: string): Promise<DraftVersion> {
  if (!BILL_OF_ENTRY_ENDPOINT) {
    throw new Error("The AI Bill of Entry service is not connected (set VITE_BILL_OF_ENTRY_ENDPOINT). No values were generated.");
  }
  if (documents.length === 0) throw new Error("The importer has not uploaded any documents for this request yet.");
  const basedOn = documents.map((document) => {
    const file = latestFile(document);
    return { documentId: document.id, versionId: file.id, type: document.type, fileName: file.name };
  });
  const body = new FormData();
  body.append("importRequestId", clearanceCase.importRequestId);
  body.append("caseId", clearanceCase.id);
  body.append("documents", JSON.stringify(basedOn.map((item, index) => ({ ...item, verificationStatus: documents[index].status }))));
  documents.forEach((document) => {
    const file = latestFile(document);
    body.append("files", file.file, file.name);
  });
  let response: Response;
  try {
    response = await fetch(BILL_OF_ENTRY_ENDPOINT, { method: "POST", body });
  } catch {
    throw new Error("The AI Bill of Entry service could not be reached. Check the connection and try again.");
  }
  if (!response.ok) throw new Error(`The AI Bill of Entry service returned HTTP ${response.status}. No draft was created.`);
  const result = await response.json().catch(() => undefined) as Record<string, unknown> | undefined;
  if (!result || !Array.isArray(result.fields)) throw new Error("The AI Bill of Entry service returned an unsupported response. No draft was created.");
  const returned = new Map<string, Record<string, unknown>>();
  result.fields.forEach((item) => {
    if (item && typeof item === "object" && typeof (item as Record<string, unknown>).key === "string") {
      returned.set((item as Record<string, unknown>).key as string, item as Record<string, unknown>);
    }
  });
  const fields = BOE_FIELDS.map((definition): DraftField => {
    const item = returned.get(definition.key);
    const value = typeof item?.value === "string" && item.value.trim() ? item.value.trim() : null;
    const confidence = typeof item?.confidence === "number" && item.confidence >= 0 && item.confidence <= 1 ? item.confidence : undefined;
    return {
      ...definition,
      aiValue: value,
      value: value ?? "",
      sourceDocument: value && typeof item?.sourceDocument === "string" ? item.sourceDocument : undefined,
      page: value && typeof item?.page === "number" && item.page >= 1 ? item.page : undefined,
      confidence: value ? confidence : undefined,
    };
  });
  const listOf = (value: unknown) => Array.isArray(value) ? value.map(parseIssue).filter((item): item is DraftIssue => Boolean(item)) : [];
  return {
    id: crypto.randomUUID(),
    version: clearanceCase.drafts.length + 1,
    kind: "AI draft",
    createdAt: new Date().toISOString(),
    createdBy,
    fields,
    missingInformation: listOf(result.missingInformation),
    inconsistencies: listOf(result.inconsistencies),
    basedOn,
    aiDraftId: typeof result.draftId === "string" ? result.draftId : undefined,
  };
}

export function manualDraft(clearanceCase: ClearanceCase, documents: VerificationDocument[], createdBy: string): DraftVersion {
  return {
    id: crypto.randomUUID(),
    version: clearanceCase.drafts.length + 1,
    kind: "Manual draft",
    createdAt: new Date().toISOString(),
    createdBy,
    fields: emptyFields(),
    missingInformation: [],
    inconsistencies: [],
    basedOn: documents.map((document) => {
      const file = latestFile(document);
      return { documentId: document.id, versionId: file.id, type: document.type, fileName: file.name };
    }),
  };
}

// ---- files ---------------------------------------------------------------------------------

const MAX_FILE_SIZE = 20 * 1024 * 1024;

export function validateUpload(file: File): string | undefined {
  const extension = file.name.split(".").pop()?.toLowerCase() ?? "";
  if (!["pdf", "jpg", "jpeg", "png"].includes(extension)) return "Choose a PDF, JPG, JPEG, or PNG file.";
  if (file.size === 0 || file.size > MAX_FILE_SIZE) return "Files must be larger than 0 bytes and no bigger than 20 MB.";
}

export function openBlob(file: Blob): void {
  const url = URL.createObjectURL(file);
  window.open(url, "_blank", "noopener,noreferrer");
  window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

export function downloadBlob(file: Blob, name: string): void {
  const url = URL.createObjectURL(file);
  const link = window.document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

export function formatSize(bytes: number): string {
  return bytes < 1024 * 1024 ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function formatDate(value: string): string {
  return new Date(value).toLocaleString(undefined, { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
}
