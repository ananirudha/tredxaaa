import { useEffect, useMemo, useState } from "react";

export type VerificationStatus = "Verified" | "Issues Found" | "Processing" | "Pending Review";
type ReviewStatus = "Awaiting payment" | "Assigned" | "In review" | "Completed" | "Cancelled";

type Correction = {
  originalValue: string;
  suggestedValue: string;
  explanation: string;
  confirmedAt: string;
};

type HumanReview = {
  id: string;
  status: ReviewStatus;
  fee: number;
  currency: string;
  paymentUrl?: string;
  reviewer?: string;
  comments?: string;
  correctedResult?: string;
};

type VerificationIssue = {
  id: string;
  field: string;
  extractedValue?: string;
  expectedValue?: string;
  explanation: string;
  sourceDocument?: string;
  page?: number;
  resolved: boolean;
  corrections: Correction[];
  humanReviews: HumanReview[];
};

type VerificationSnapshot = {
  versionId: string;
  fileName: string;
  status: VerificationStatus;
  recordedAt: string;
  issues: VerificationIssue[];
};

type FileVersion = {
  id: string;
  name: string;
  size: number;
  mimeType: string;
  uploadedAt: string;
  file: Blob;
};

type UploadCard = {
  id: string;
  documentType: string;
  importRequestId: string;
  name: string;
  size: number;
  status: "Ready" | "Uploading" | "Uploaded" | "Failed" | "Removed";
  progress: number;
  file?: File;
  documentId?: string;
  versionId?: string;
  replaceDocumentId?: string;
  error?: string;
};

export type VerificationDocument = {
  id: string;
  type: string;
  importRequestId: string;
  versions: FileVersion[];
  status: VerificationStatus;
  progress: number;
  history?: VerificationSnapshot[];
  verificationId?: string;
  identifiedDocumentType?: string;
  issues: VerificationIssue[];
  error?: string;
  removed?: boolean;
  submittedAt?: string;
};

type MissingDocument = { type: string; importRequestId: string };
type WorkspaceDocuments = { documents: VerificationDocument[]; missingDocuments: MissingDocument[] };
type VerificationResponse = {
  status: VerificationStatus;
  verificationId?: string;
  identifiedDocumentType?: string;
  issues: Omit<VerificationIssue, "resolved" | "corrections" | "humanReviews">[];
  missingDocuments?: string[];
};
type ReviewQuote = { quoteId: string; fee: number; currency: string };

const DOCUMENT_TYPES = [
  "Proforma Invoice (PI)",
  "Purchase Order (PO)",
  "Letter of Credit (LC)",
  "Commercial Invoice",
  "Packing List",
  "Bill of Lading (B/L)",
  "Certificate of Origin (COO)",
  "Insurance Certificate",
  "BIN Certificate",
  "Import Permit / NOC",
  "Other",
];
export const REQUIRED_DOCUMENT_TYPES = DOCUMENT_TYPES.filter((type) => type !== "Other");
const DATABASE_NAME = "tradexa-document-verification";
const DATABASE_VERSION = 1;
const STORE_NAME = "workspaces";
const MAX_FILE_SIZE = 20 * 1024 * 1024;
const VERIFICATION_ENDPOINT = import.meta.env.VITE_DOCUMENT_VERIFICATION_ENDPOINT?.replace(/\/$/, "");
const HUMAN_REVIEW_ENDPOINT = import.meta.env.VITE_HUMAN_REVIEW_ENDPOINT?.replace(/\/$/, "");

function openDatabase(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(DATABASE_NAME, DATABASE_VERSION);
    request.onupgradeneeded = () => {
      if (!request.result.objectStoreNames.contains(STORE_NAME)) {
        request.result.createObjectStore(STORE_NAME);
      }
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error ?? new Error("Document storage could not be opened."));
  });
}

/** Other open tabs (for example an assigned C&F agent's) re-read documents when this fires. */
export const DOCUMENTS_CHANGED_CHANNEL = "tradexa-documents-changed";

export async function loadWorkspaceDocuments(workspaceId: string): Promise<WorkspaceDocuments> {
  const database = await openDatabase();
  return new Promise((resolve, reject) => {
    const request = database.transaction(STORE_NAME, "readonly").objectStore(STORE_NAME).get(workspaceId);
    request.onsuccess = () => {
      const saved = request.result as WorkspaceDocuments | VerificationDocument[] | undefined;
      if (Array.isArray(saved)) {
        resolve({ documents: saved, missingDocuments: [] });
      } else {
        resolve({
          documents: saved?.documents ?? [],
          missingDocuments: saved?.missingDocuments ?? [],
        });
      }
    };
    request.onerror = () => reject(request.error ?? new Error("Saved documents could not be loaded."));
  });
}

async function saveWorkspaceDocuments(workspaceId: string, workspace: WorkspaceDocuments): Promise<void> {
  const database = await openDatabase();
  return new Promise((resolve, reject) => {
    const transaction = database.transaction(STORE_NAME, "readwrite");
    transaction.objectStore(STORE_NAME).put(workspace, workspaceId);
    transaction.oncomplete = () => {
      if (typeof BroadcastChannel !== "undefined") {
        const channel = new BroadcastChannel(DOCUMENTS_CHANGED_CHANNEL);
        channel.postMessage({ workspaceId });
        channel.close();
      }
      resolve();
    };
    transaction.onerror = () => reject(transaction.error ?? new Error("Document changes could not be saved."));
    transaction.onabort = () => reject(transaction.error ?? new Error("Document changes could not be saved."));
  });
}

function formatSize(bytes: number): string {
  return bytes < 1024 * 1024 ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function fileExtension(name: string): string {
  return name.split(".").pop()?.toLowerCase() ?? "";
}

function latestVersion(document: VerificationDocument): FileVersion | undefined {
  return document.versions[document.versions.length - 1];
}

function statusFromSavedDocument(status: string): VerificationStatus {
  return status === "Pending Document" ? "Pending Review" : status as VerificationStatus;
}

function snapshotDocument(document: VerificationDocument): VerificationSnapshot | undefined {
  const version = latestVersion(document);
  if (!version) return undefined;
  return {
    versionId: version.id,
    fileName: version.name,
    status: document.status,
    recordedAt: new Date().toISOString(),
    issues: document.issues,
  };
}

function validateFile(file: File): string | undefined {
  const extension = fileExtension(file.name);
  if (!["pdf", "jpg", "jpeg", "png"].includes(extension)) {
    return "Choose a PDF, JPG, JPEG, or PNG file.";
  }
  const expectedMime = extension === "pdf" ? "application/pdf" : extension === "png" ? "image/png" : "image/jpeg";
  if (file.type && file.type !== expectedMime) {
    return "The selected file type does not match its filename. Choose a PDF, JPG, JPEG, or PNG file.";
  }
  if (file.size === 0 || file.size > MAX_FILE_SIZE) {
    return "Files must be larger than 0 bytes and no bigger than 20 MB.";
  }
}

function parseVerificationResponse(value: unknown): VerificationResponse {
  if (!value || typeof value !== "object") throw new Error("The verification service returned an invalid response.");
  const response = value as Record<string, unknown>;
  if (!["Verified", "Issues Found", "Processing", "Pending Review", "Pending Document"].includes(String(response.status))) {
    throw new Error("The verification service did not return a valid verification status.");
  }
  if (!Array.isArray(response.issues)) {
    throw new Error("The verification service response is missing its issues list.");
  }
  const issues = response.issues.map((value) => {
    if (!value || typeof value !== "object") throw new Error("The verification service returned an invalid issue.");
    const issue = value as Record<string, unknown>;
    if (typeof issue.id !== "string" || typeof issue.field !== "string" || typeof issue.explanation !== "string") {
      throw new Error("The verification service returned an incomplete issue.");
    }
    if (issue.page !== undefined && (typeof issue.page !== "number" || issue.page < 1)) {
      throw new Error("The verification service returned an invalid page reference.");
    }
    return {
      id: issue.id,
      field: issue.field,
      extractedValue: typeof issue.extractedValue === "string" ? issue.extractedValue : undefined,
      expectedValue: typeof issue.expectedValue === "string" ? issue.expectedValue : undefined,
      explanation: issue.explanation,
      sourceDocument: typeof issue.sourceDocument === "string" ? issue.sourceDocument : undefined,
      page: typeof issue.page === "number" ? issue.page : undefined,
    };
  });
  return {
    status: response.status === "Verified" && issues.length > 0
      ? "Issues Found"
      : response.status === "Pending Document"
        ? "Pending Review"
        : response.status as VerificationStatus,
    verificationId: typeof response.verificationId === "string" ? response.verificationId : undefined,
    identifiedDocumentType: typeof response.identifiedDocumentType === "string" && response.identifiedDocumentType.trim()
      ? response.identifiedDocumentType.trim()
      : undefined,
    issues,
    missingDocuments: Array.isArray(response.missingDocuments)
      ? response.missingDocuments.filter((item): item is string => typeof item === "string")
      : undefined,
  };
}

function parseReview(value: unknown, fallbackFee: number, fallbackCurrency: string): HumanReview {
  if (!value || typeof value !== "object") throw new Error("The human review service returned an invalid response.");
  const review = value as Record<string, unknown>;
  const statuses: ReviewStatus[] = ["Awaiting payment", "Assigned", "In review", "Completed", "Cancelled"];
  if (typeof review.id !== "string" || !statuses.includes(review.status as ReviewStatus)) {
    throw new Error("The human review service returned an incomplete review status.");
  }
  const fee = typeof review.fee === "number" ? review.fee : fallbackFee;
  const currency = typeof review.currency === "string" ? review.currency : fallbackCurrency;
  if (!Number.isFinite(fee) || fee <= 0 || !currency.trim()) {
    throw new Error("The human review service returned an invalid fee.");
  }
  const paymentUrl = typeof review.paymentUrl === "string" ? new URL(review.paymentUrl, window.location.origin) : undefined;
  if (paymentUrl && paymentUrl.protocol !== "https:" && paymentUrl.origin !== window.location.origin) {
    throw new Error("The review service returned an insecure payment URL.");
  }
  return {
    id: review.id,
    status: review.status as ReviewStatus,
    fee,
    currency,
    paymentUrl: paymentUrl?.toString(),
    reviewer: typeof review.reviewer === "string" ? review.reviewer : undefined,
    comments: typeof review.comments === "string" ? review.comments : undefined,
    correctedResult: typeof review.correctedResult === "string" ? review.correctedResult : undefined,
  };
}

function StatusBadge({ status }: { status: VerificationStatus }) {
  const tone = status === "Verified" ? "green" : status === "Issues Found" ? "red" : status === "Processing" ? "blue" : "amber";
  return <span className={`badge ${tone}`}><span className="badge-dot"/>{status}</span>;
}

function FileIcon() {
  return <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6M8 13h8M8 17h5"/></svg>;
}

function UploadIcon() {
  return <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M12 16V4M7 9l5-5 5 5"/><path d="M20 15v5H4v-5"/></svg>;
}

function CheckIcon() {
  return <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="m5 12 4 4L19 6"/></svg>;
}

function RemoveIcon() {
  return <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M3 6h18M8 6V4h8v2m3 0-1 14H6L5 6m4 4v6m6-6v6"/></svg>;
}

function LockIcon() {
  return <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/></svg>;
}

export function DocumentVerification({ workspaceId, onFindAgent }: { workspaceId: string; onFindAgent: (importRequestId: string) => void }) {
  const [documents, setDocuments] = useState<VerificationDocument[]>([]);
  const [missingDocuments, setMissingDocuments] = useState<MissingDocument[]>([]);
  const [selectedIssue, setSelectedIssue] = useState<{ documentId: string; issueId: string }>();
  const [importRequestId, setImportRequestId] = useState("");
  const [documentType, setDocumentType] = useState(DOCUMENT_TYPES[0]);
  const [uploadCards, setUploadCards] = useState<UploadCard[]>([]);
  const [suggestion, setSuggestion] = useState<{ originalValue: string; suggestedValue: string; explanation: string }>();
  const [reviewQuote, setReviewQuote] = useState<ReviewQuote>();
  const [reviewIssue, setReviewIssue] = useState<{ documentId: string; issueId: string }>();
  const [isLoading, setIsLoading] = useState(true);
  const [isBusy, setIsBusy] = useState(false);
  const [error, setError] = useState("");
  const [storageError, setStorageError] = useState("");
  const [search, setSearch] = useState("");
  const [historyOpen, setHistoryOpen] = useState<string>();

  useEffect(() => {
    let active = true;
    loadWorkspaceDocuments(workspaceId).then((saved) => {
      if (active) {
        const restoredDocuments = saved.documents.map((document) => ({
          ...document,
          status: statusFromSavedDocument(document.status),
        }));
        setDocuments(restoredDocuments);
        setMissingDocuments(saved.missingDocuments);
        setImportRequestId(restoredDocuments.find((document) => document.importRequestId)?.importRequestId ?? "");
        setUploadCards(restoredDocuments.flatMap((document) => document.versions.map((version) => ({
          id: version.id,
          documentType: document.type,
          importRequestId: document.importRequestId,
          name: version.name,
          size: version.size,
          status: document.removed ? "Removed" as const : "Uploaded" as const,
          progress: 100,
          documentId: document.id,
          versionId: version.id,
        }))));
      }
    }).catch((loadError: unknown) => {
      if (active) setStorageError(loadError instanceof Error ? loadError.message : "Saved documents could not be loaded.");
    }).finally(() => {
      if (active) setIsLoading(false);
    });
    return () => { active = false; };
  }, [workspaceId]);

  useEffect(() => {
    if (isLoading || storageError) return;
    saveWorkspaceDocuments(workspaceId, { documents, missingDocuments }).catch((saveError: unknown) => {
      setStorageError(saveError instanceof Error ? saveError.message : "Document changes could not be saved.");
    });
  }, [documents, isLoading, missingDocuments, storageError, workspaceId]);

  const selectedIssueInfo = useMemo(() => {
    if (!selectedIssue) return undefined;
    const document = documents.find((item) => item.id === selectedIssue.documentId);
    const issue = document?.issues.find((item) => item.id === selectedIssue.issueId);
    return document && issue ? { document, issue } : undefined;
  }, [documents, selectedIssue]);

  const activeDocuments = documents.filter((document) => !document.removed);
  const visibleDocuments = activeDocuments.filter((document) =>
    `${document.type} ${latestVersion(document)?.name ?? ""}`.toLowerCase().includes(search.toLowerCase()),
  );
  const issueList = activeDocuments.flatMap((document) => document.issues.map((issue) => ({ document, issue })));
  const totalIssues = issueList.length;
  const resolvedIssues = issueList.filter(({ issue }) => issue.resolved).length;
  const unresolvedIssues = totalIssues - resolvedIssues;
  const verifiedCount = activeDocuments.filter((document) => document.status === "Verified").length;
  const issuesCount = activeDocuments.filter((document) => document.status === "Issues Found").length;
  const pendingCount = missingDocuments.length + activeDocuments.filter((document) => document.status === "Pending Review").length;
  const requestDocuments = activeDocuments.filter((document) => document.importRequestId === importRequestId.trim());
  const missingRequiredTypes = REQUIRED_DOCUMENT_TYPES.filter((type) => !requestDocuments.some((document) => document.type === type && document.versions.length > 0));
  const canSubmit = Boolean(importRequestId.trim()) && missingRequiredTypes.length === 0;
  const isUploading = uploadCards.some((card) => card.status === "Uploading");
  const hasQueuedUploads = uploadCards.some((card) => card.status === "Ready");
  const hasSubmitted = requestDocuments.some((document) => document.submittedAt || document.verificationId || document.status === "Verified" || document.status === "Issues Found" || document.status === "Processing");

  // Find C&F Agent unlocks only when the verification service has returned "Verified" for every
  // current document of this request. Uploading or replacing a file resets it to Pending Review,
  // so new or replaced documents lock the button again until they are re-verified.
  const agentAccessBlocker = ((): string | undefined => {
    const reference = importRequestId.trim();
    if (!reference) return "Enter the import request reference, upload its documents and submit them for AI verification.";
    if (missingRequiredTypes.length > 0) return `Upload the remaining required documents (${missingRequiredTypes.length}), then submit them for AI verification.`;
    const reportedMissing = missingDocuments.filter((item) => item.importRequestId === reference).map((item) => item.type);
    if (reportedMissing.length > 0) return `The verification service reported missing documents: ${reportedMissing.join(", ")}.`;
    if (requestDocuments.some((document) => document.status === "Processing")) return "AI verification is in progress.";
    const withIssues = requestDocuments.filter((document) => document.status === "Issues Found").length;
    if (withIssues > 0) return `Verification found issues in ${withIssues} document${withIssues === 1 ? "" : "s"}. Resolve them and verify again.`;
    const unverified = requestDocuments.filter((document) => document.status !== "Verified");
    if (unverified.length === 0) return undefined;
    if (!VERIFICATION_ENDPOINT) return "The AI verification service is not connected, so documents cannot be verified yet.";
    const changedAfterVerification = unverified.some((document) => document.submittedAt || document.verificationId || (document.history?.length ?? 0) > 0);
    return changedAfterVerification
      ? "Documents were added or replaced after verification. Submit them for AI verification again."
      : "Submit the uploaded documents for AI verification.";
  })();

  const updateDocument = (id: string, update: (document: VerificationDocument) => VerificationDocument) => {
    setDocuments((current) => current.map((document) => document.id === id ? update(document) : document));
  };

  const verifyDocument = async (document: VerificationDocument) => {
    const file = latestVersion(document);
    if (!file) return;
    const snapshot = document.status === "Processing" ? undefined : snapshotDocument(document);
    if (!VERIFICATION_ENDPOINT) {
      updateDocument(document.id, (current) => ({
        ...current,
        history: snapshot ? [...(current.history ?? []), snapshot] : current.history,
        status: "Pending Review",
        error: "Demo mode: this file is saved in this browser, but no OCR or AI verification service is connected.",
      }));
      setError("Demo mode: files are stored locally. No OCR, type identification, or cross-document checks have run. Configure VITE_DOCUMENT_VERIFICATION_ENDPOINT to enable AI verification.");
      return;
    }
    updateDocument(document.id, (current) => ({
      ...current,
      history: snapshot ? [...(current.history ?? []), snapshot] : current.history,
      status: "Processing",
      error: undefined,
    }));
    try {
      const body = new FormData();
      body.append("file", file.file, file.name);
      body.append("documentType", document.type);
      body.append("documentId", document.id);
      body.append("importRequestId", document.importRequestId);
      const response = await fetch(VERIFICATION_ENDPOINT, { method: "POST", body });
      if (!response.ok) throw new Error(`Verification service returned HTTP ${response.status}.`);
      const result = parseVerificationResponse(await response.json());
      const typeMismatch = result.identifiedDocumentType
        && result.identifiedDocumentType.trim().toLowerCase() !== document.type.trim().toLowerCase();
      const returnedIssues = typeMismatch
        ? [...result.issues, {
          id: `document-type-${document.id}`,
          field: "Document type",
          extractedValue: result.identifiedDocumentType,
          expectedValue: document.type,
          explanation: "The AI-identified document type differs from the type selected for upload.",
        }]
        : result.issues;
      updateDocument(document.id, (current) => ({
        ...current,
        status: (typeMismatch || (result.status === "Verified" && returnedIssues.length > 0)) ? "Issues Found" : result.status,
        verificationId: result.verificationId,
        identifiedDocumentType: result.identifiedDocumentType,
        issues: returnedIssues.map((issue) => {
          const previous = current.issues.find((item) => item.id === issue.id);
          return {
            ...issue,
            resolved: previous?.resolved ?? false,
            corrections: previous?.corrections ?? [],
            humanReviews: previous?.humanReviews ?? [],
          };
        }),
        error: undefined,
      }));
      if (result.missingDocuments) {
        setMissingDocuments(result.missingDocuments.map((type) => ({ type, importRequestId: document.importRequestId })));
      }
    } catch (verificationError) {
      updateDocument(document.id, (current) => ({
        ...current,
        status: "Pending Review",
        error: verificationError instanceof Error ? verificationError.message : "Document verification failed.",
      }));
      setError(verificationError instanceof Error ? verificationError.message : "Document verification failed.");
    }
  };

  const readFileWithProgress = (file: File, cardId: string) => new Promise<Blob>((resolve, reject) => {
    const reader = new FileReader();
    reader.onprogress = (event) => {
      if (!event.lengthComputable) return;
      setUploadCards((current) => current.map((card) => card.id === cardId
        ? { ...card, progress: Math.round(event.loaded / event.total * 100) }
        : card));
    };
    reader.onerror = () => reject(reader.error ?? new Error(`${file.name} could not be read.`));
    reader.onload = () => {
      if (!(reader.result instanceof ArrayBuffer)) {
        reject(new Error(`${file.name} could not be read.`));
        return;
      }
      const blob = new Blob([reader.result], { type: file.type || "application/octet-stream" });
      resolve(blob);
      setUploadCards((current) => current.map((card) => card.id === cardId ? { ...card, progress: 100 } : card));
    };
    reader.readAsArrayBuffer(file);
  });

  const selectFiles = (files: FileList | null, replaceDocumentId?: string) => {
    if (!files?.length) return;
    setError("");
    const replacement = replaceDocumentId ? documents.find((document) => document.id === replaceDocumentId) : undefined;
    const added = Array.from(files).map((file): UploadCard => {
      const validationError = validateFile(file);
      return {
        id: crypto.randomUUID(),
        documentType: replacement?.type ?? documentType,
        importRequestId: replacement?.importRequestId ?? importRequestId.trim(),
        name: file.name,
        size: file.size,
        status: validationError ? "Failed" : "Ready",
        progress: 0,
        file: validationError ? undefined : file,
        replaceDocumentId,
        error: validationError,
      };
    });
    const invalidFiles = added.filter((card) => card.error).map((card) => `${card.name}: ${card.error}`);
    setUploadCards((current) => [...current, ...added]);
    if (invalidFiles.length) setError(invalidFiles.join(" "));
  };

  const uploadSelectedFiles = async () => {
    if (isBusy || isUploading) return;
    const selected = uploadCards.filter((card) => card.file && (card.status === "Ready" || card.status === "Failed"));
    if (!selected.length) return;
    setIsBusy(true);
    setError("");
    let currentDocuments = documents;
    let currentMissingDocuments = missingDocuments;
    for (const card of selected) {
      const target = card.replaceDocumentId ? currentDocuments.find((item) => item.id === card.replaceDocumentId) : undefined;
      const requestRef = card.importRequestId.trim() || importRequestId.trim() || target?.importRequestId || "";
      if (!requestRef) {
        setUploadCards((current) => current.map((item) => item.id === card.id ? { ...item, status: "Failed", error: "Enter the existing import request or order reference before uploading." } : item));
        setError("Enter the existing import request or order reference before uploading.");
        continue;
      }
      if (card.replaceDocumentId && (!target || target.removed)) {
        setUploadCards((current) => current.map((item) => item.id === card.id ? { ...item, status: "Failed", error: "The document selected for replacement is no longer available." } : item));
        setError("The document selected for replacement is no longer available.");
        continue;
      }
      setUploadCards((current) => current.map((item) => item.id === card.id ? { ...item, status: "Uploading", progress: 0, error: undefined } : item));
      try {
        const file = card.file;
        if (!file) {
          throw new Error("The selected file is no longer available. Choose it again to upload.");
        }
        const blob = await readFileWithProgress(file, card.id);
        const targetSnapshot = target ? snapshotDocument(target) : undefined;
        const version: FileVersion = {
          id: card.id,
          name: file.name,
          size: file.size,
          mimeType: file.type,
          uploadedAt: new Date().toISOString(),
          file: blob,
        };
        const document: VerificationDocument = target
          ? {
            ...target,
            versions: [...target.versions, version],
            history: [...(target.history ?? []), ...(targetSnapshot ? [targetSnapshot] : [])],
            importRequestId: requestRef,
            status: "Pending Review",
            progress: 100,
            issues: [],
            error: undefined,
            removed: false,
          }
          : {
            id: crypto.randomUUID(),
            type: card.documentType,
            importRequestId: requestRef,
            versions: [version],
            status: "Pending Review",
            progress: 100,
            issues: [],
          };
        const nextDocuments = target
          ? currentDocuments.map((item) => item.id === target.id ? document : item)
          : [...currentDocuments, document];
        const nextMissingDocuments = currentMissingDocuments.filter((item) => item.type !== document.type || item.importRequestId !== document.importRequestId);
        await saveWorkspaceDocuments(workspaceId, { documents: nextDocuments, missingDocuments: nextMissingDocuments });
        currentDocuments = nextDocuments;
        currentMissingDocuments = nextMissingDocuments;
        setDocuments(nextDocuments);
        setMissingDocuments(nextMissingDocuments);
        setUploadCards((current) => current.map((item) => item.id === card.id
          ? { ...item, status: "Uploaded", progress: 100, file: undefined, documentId: document.id, versionId: version.id }
          : item));
      } catch (uploadError) {
        const message = uploadError instanceof Error ? uploadError.message : "File upload could not be completed.";
        setUploadCards((current) => current.map((item) => item.id === card.id ? { ...item, status: "Failed", error: message } : item));
        setError(`${card.name}: ${message}`);
      }
    }
    setIsBusy(false);
  };

  const submitVerification = async () => {
    setError("");
    if (!canSubmit) {
      setError(`Missing required document types: ${missingRequiredTypes.join(", ")}.`);
      return;
    }
    if (isUploading) {
      setError("Wait for all file uploads to finish before submitting for verification.");
      return;
    }
    setIsBusy(true);
    const submittedAt = new Date().toISOString();
    const submittedIds = new Set(requestDocuments.map((document) => document.id));
    setDocuments((current) => current.map((document) => submittedIds.has(document.id) ? { ...document, submittedAt } : document));
    try {
      for (const document of requestDocuments) {
        await verifyDocument(document);
      }
    } finally {
      setIsBusy(false);
    }
  };

  const openFile = (file: Blob) => {
    const url = URL.createObjectURL(file);
    const link = window.document.createElement("a");
    link.href = url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
  };

  const openUploadCard = (card: UploadCard) => {
    if (card.file) {
      openFile(card.file);
      return;
    }
    const version = documents.find((document) => document.id === card.documentId)?.versions.find((item) => item.id === card.versionId);
    if (version) openFile(version.file);
  };

  const removeUploadCard = async (card: UploadCard) => {
    if (!card.documentId) {
      setUploadCards((current) => current.filter((item) => item.id !== card.id));
      if (card.error) {
        setError(uploadCards
          .filter((item) => item.id !== card.id && item.error)
          .map((item) => `${item.name}: ${item.error}`)
          .join(" "));
      }
      return;
    }
    const nextDocuments = documents.map((document) => document.id === card.documentId
      ? { ...document, removed: true }
      : document);
    try {
      await saveWorkspaceDocuments(workspaceId, { documents: nextDocuments, missingDocuments });
      setDocuments(nextDocuments);
      setUploadCards((current) => current.map((item) => item.documentId === card.documentId ? { ...item, status: "Removed" } : item));
      setError("");
    } catch (removeError) {
      setError(removeError instanceof Error ? removeError.message : "The file could not be removed from this submission.");
    }
  };

  const restoreUploadCard = async (card: UploadCard) => {
    if (!card.documentId) return;
    const nextDocuments = documents.map((document) => document.id === card.documentId
      ? { ...document, removed: false }
      : document);
    try {
      await saveWorkspaceDocuments(workspaceId, { documents: nextDocuments, missingDocuments });
      setDocuments(nextDocuments);
      setUploadCards((current) => current.map((item) => item.documentId === card.documentId ? { ...item, status: "Uploaded" } : item));
      setError("");
    } catch (restoreError) {
      setError(restoreError instanceof Error ? restoreError.message : "The file could not be restored.");
    }
  };

  const requestSuggestion = async () => {
    if (!selectedIssueInfo || !VERIFICATION_ENDPOINT) {
      setError("AI correction is unavailable until the verification service is configured.");
      return;
    }
    setIsBusy(true);
    setError("");
    setSuggestion(undefined);
    try {
      const response = await fetch(`${VERIFICATION_ENDPOINT}/corrections/suggest`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          documentId: selectedIssueInfo.document.id,
          verificationId: selectedIssueInfo.document.verificationId,
          issueId: selectedIssueInfo.issue.id,
          extractedValue: selectedIssueInfo.issue.extractedValue,
          expectedValue: selectedIssueInfo.issue.expectedValue,
          importRequestId: selectedIssueInfo.document.importRequestId,
        }),
      });
      if (!response.ok) throw new Error(`Correction service returned HTTP ${response.status}.`);
      const value = await response.json() as Record<string, unknown>;
      if (typeof value.originalValue !== "string" || typeof value.suggestedValue !== "string" || typeof value.explanation !== "string") {
        throw new Error("Correction service did not return a supported suggestion.");
      }
      setSuggestion({ originalValue: value.originalValue, suggestedValue: value.suggestedValue, explanation: value.explanation });
    } catch (suggestError) {
      setError(suggestError instanceof Error ? suggestError.message : "AI correction could not be requested.");
    } finally {
      setIsBusy(false);
    }
  };

  const confirmCorrection = async () => {
    if (!selectedIssueInfo || !suggestion || !VERIFICATION_ENDPOINT) return;
    setIsBusy(true);
    setError("");
    try {
      const response = await fetch(`${VERIFICATION_ENDPOINT}/corrections/confirm`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          documentId: selectedIssueInfo.document.id,
          verificationId: selectedIssueInfo.document.verificationId,
          issueId: selectedIssueInfo.issue.id,
          originalValue: suggestion.originalValue,
          suggestedValue: suggestion.suggestedValue,
          importRequestId: selectedIssueInfo.document.importRequestId,
        }),
      });
      if (!response.ok) throw new Error(`Correction service returned HTTP ${response.status}.`);
      const result = await response.json() as Record<string, unknown>;
      if (result.applied !== true) throw new Error("The correction service did not confirm the correction.");
      updateDocument(selectedIssueInfo.document.id, (document) => ({
        ...document,
        issues: document.issues.map((issue) => issue.id === selectedIssueInfo.issue.id
          ? { ...issue, resolved: true, corrections: [...issue.corrections, { ...suggestion, confirmedAt: new Date().toISOString() }] }
          : issue),
      }));
      setSuggestion(undefined);
      setSelectedIssue(undefined);
    } catch (correctionError) {
      setError(correctionError instanceof Error ? correctionError.message : "Correction could not be applied.");
    } finally {
      setIsBusy(false);
    }
  };

  const loadReviewQuote = async (documentId: string, issueId: string) => {
    if (!HUMAN_REVIEW_ENDPOINT) {
      setError("Paid human review is unavailable until VITE_HUMAN_REVIEW_ENDPOINT is configured.");
      return;
    }
    setReviewIssue({ documentId, issueId });
    setReviewQuote(undefined);
    setError("");
    setIsBusy(true);
    try {
      const response = await fetch(`${HUMAN_REVIEW_ENDPOINT}/quote`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ documentId, issueId }),
      });
      if (!response.ok) throw new Error(`Review service returned HTTP ${response.status}.`);
      const quote = await response.json() as Record<string, unknown>;
      if (typeof quote.quoteId !== "string" || !quote.quoteId || typeof quote.fee !== "number" || !Number.isFinite(quote.fee) || quote.fee <= 0 || typeof quote.currency !== "string" || !quote.currency) {
        throw new Error("Review service did not return a valid fee quote.");
      }
      setReviewQuote({ quoteId: quote.quoteId, fee: quote.fee, currency: quote.currency });
    } catch (quoteError) {
      setError(quoteError instanceof Error ? quoteError.message : "A human review quote could not be loaded.");
      setReviewIssue(undefined);
    } finally {
      setIsBusy(false);
    }
  };

  const requestHumanReview = async () => {
    if (!reviewIssue || !reviewQuote || !HUMAN_REVIEW_ENDPOINT) return;
    setIsBusy(true);
    setError("");
    try {
      const response = await fetch(`${HUMAN_REVIEW_ENDPOINT}/requests`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...reviewIssue, quoteId: reviewQuote.quoteId }),
      });
      if (!response.ok) throw new Error(`Review/payment service returned HTTP ${response.status}.`);
      const review = parseReview(await response.json(), reviewQuote.fee, reviewQuote.currency);
      if (review.status === "Awaiting payment" && !review.paymentUrl) {
        throw new Error("Payment has not been completed, and the review service did not provide a secure checkout URL.");
      }
      updateDocument(reviewIssue.documentId, (document) => ({
        ...document,
        issues: document.issues.map((issue) => issue.id === reviewIssue.issueId
          ? { ...issue, humanReviews: [...issue.humanReviews, review] }
          : issue),
      }));
      setReviewIssue(undefined);
      setReviewQuote(undefined);
    } catch (reviewError) {
      setError(reviewError instanceof Error ? reviewError.message : "Human review request could not be submitted.");
    } finally {
      setIsBusy(false);
    }
  };

  const refreshHumanReview = async (documentId: string, issueId: string, reviewId: string) => {
    if (!HUMAN_REVIEW_ENDPOINT) return;
    setIsBusy(true);
    setError("");
    try {
      const currentDocument = documents.find((document) => document.id === documentId);
      const currentIssue = currentDocument?.issues.find((issue) => issue.id === issueId);
      const currentReview = currentIssue?.humanReviews.find((review) => review.id === reviewId);
      if (!currentReview) throw new Error("The human review record could not be found.");
      const response = await fetch(`${HUMAN_REVIEW_ENDPOINT}/requests/${encodeURIComponent(reviewId)}`);
      if (!response.ok) throw new Error(`Review service returned HTTP ${response.status}.`);
      const review = parseReview(await response.json(), currentReview.fee, currentReview.currency);
      updateDocument(documentId, (document) => ({
        ...document,
        issues: document.issues.map((issue) => issue.id === issueId
          ? { ...issue, humanReviews: issue.humanReviews.map((item) => item.id === review.id ? review : item) }
          : issue),
      }));
    } catch (reviewError) {
      setError(reviewError instanceof Error ? reviewError.message : "Review status could not be refreshed.");
    } finally {
      setIsBusy(false);
    }
  };

  const viewFile = (document: VerificationDocument) => {
    const file = latestVersion(document);
    if (file) openFile(file.file);
  };

  const tableRows = [
    ...visibleDocuments.map((document) => ({ id: document.id, type: document.type, document, missing: undefined as MissingDocument | undefined })),
    ...missingDocuments.map((missing, index) => ({ id: `missing-${missing.importRequestId}-${missing.type}-${index}`, type: missing.type, document: undefined, missing })),
  ];

  return <>
    <div className="page-title verification-page-title">
      <div><div className="eyebrow">IMPORT DOCUMENTS</div><h1>Document Verification</h1><p>Upload trade documents, review evidence-backed checks, and keep each version and correction history.</p></div>
    </div>
    <div className="verification-disclaimer" role="note">AI verification assists document review. It does not prove authenticity or constitute official Customs approval.{!VERIFICATION_ENDPOINT && <strong> Demo mode: files are stored in this browser; no OCR or AI verification service is connected.</strong>}</div>
    {(error || storageError) && <div className="verification-alert" role="alert">{storageError || error}</div>}
    <section className="verification-summary" aria-label="Verification summary">
      <article><span>Total documents uploaded</span><strong>{activeDocuments.length}</strong></article>
      <article><span>Verified documents</span><strong>{verifiedCount}</strong></article>
      <article><span>Documents with issues</span><strong>{issuesCount}</strong></article>
      <article><span>Pending documents</span><strong>{pendingCount}</strong></article>
      <article><span>Unresolved issues</span><strong>{unresolvedIssues}</strong></article>
      <article><span>Resolved issues</span><strong>{resolvedIssues}</strong></article>
    </section>
    <section className="verification-upload panel">
      <div><span className="verification-upload-icon"><UploadIcon/></span><div><h2>Add import documents</h2><p>PDF, JPG, JPEG, or PNG · up to 20 MB each · original files are preserved</p></div></div>
      <label className="verification-request-ref">Import request / order reference
        <input value={importRequestId} onChange={(event) => setImportRequestId(event.target.value)} placeholder="Enter the existing request or order ID" required/>
      </label>
      <label className="verification-type">Document type
        <select value={documentType} onChange={(event) => setDocumentType(event.target.value)}>{DOCUMENT_TYPES.map((type) => <option key={type} value={type}>{type === "Other" ? "Other (Optional)" : type}</option>)}</select>
      </label>
      <label className="primary verification-file-picker"><UploadIcon/>Choose Files<input type="file" accept=".pdf,.jpg,.jpeg,.png,application/pdf,image/jpeg,image/png" multiple onChange={(event) => { selectFiles(event.currentTarget.files); event.currentTarget.value = ""; }}/></label>
      <div className="verification-upload-cards" aria-live="polite">
        {uploadCards.map((card) => <article className={`verification-upload-card ${card.status.toLowerCase()}`} key={card.id}>
          <span className={`verification-upload-card-icon ${card.status === "Uploaded" ? "success" : card.status === "Failed" ? "failed" : ""}`}>{card.status === "Uploaded" ? <CheckIcon/> : <FileIcon/>}</span>
          <div className="verification-upload-card-details"><strong title={card.name}>{card.name}</strong><span>{card.documentType} · {formatSize(card.size)} · {card.status === "Uploaded" ? "Saved on this device" : card.status === "Uploading" ? "Saving locally" : card.status}</span>{card.status !== "Failed" && card.status !== "Removed" && <div className="verification-upload-card-progress"><progress max="100" value={card.progress}/><small>{card.progress}%</small></div>}{card.error && <small role="alert">{card.error}</small>}</div>
          <div className="verification-upload-card-actions">
            {(card.file || card.versionId) && <button className="text-button" onClick={() => openUploadCard(card)} aria-label={`Preview ${card.name}`}>Preview</button>}
            {card.status === "Removed"
              ? <button className="verification-icon-action" onClick={() => void restoreUploadCard(card)} aria-label={`Restore ${card.name}`} title="Restore">↶</button>
              : <button className="verification-icon-action" onClick={() => void removeUploadCard(card)} aria-label={`Remove ${card.name}`} title="Remove"><RemoveIcon/></button>}
          </div>
        </article>)}
      </div>
      <div className="verification-upload-controls">
        <p>Files are stored locally until your verification service is connected. Removing an uploaded file archives it; the original remains in history.</p>
        <button className="secondary" onClick={() => void uploadSelectedFiles()} disabled={isBusy || isUploading || !uploadCards.some((card) => card.file && (card.status === "Ready" || card.status === "Failed"))}>Upload</button>
      </div>
      <div className="verification-submit-controls">
        <div><strong>{canSubmit ? "All required document types are uploaded." : "Required documents are still missing."}</strong>
          {!canSubmit && <p>Upload at least one file for: {missingRequiredTypes.join(", ") || "enter an import request / order reference"}.</p>}
          {hasQueuedUploads && <p>Upload or remove the selected files before submitting verification.</p>}
        </div>
        <button className="primary" onClick={() => void submitVerification()} disabled={isBusy || isLoading || isUploading || hasQueuedUploads || !canSubmit}>{hasSubmitted ? "Rerun AI Verification" : "Submit for AI Verification"}</button>
      </div>
    </section>
    <section className="panel verification-results">
      <div className="verification-results-head"><div><h2>Verification results</h2><p>Only outcomes explicitly returned by the verification service are shown as verified.</p></div><label className="small-search"><span className="sr-only">Search uploaded documents</span><input value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Search documents"/></label></div>
      {isLoading ? <p className="verification-empty" role="status">Loading saved documents…</p> : tableRows.length === 0
        ? <p className="verification-empty">No documents or missing-document requirements are available for this request yet.</p>
        : <div className="verification-table-wrap"><table className="verification-table">
          <thead><tr><th>Document</th><th>Verification Status</th><th>Issues Found</th><th>Action</th></tr></thead>
          <tbody>{tableRows.flatMap(({ id, type, document }) => {
            const latest = document && latestVersion(document);
            const row = <tr key={id}>
              <td><div className="verification-file-cell"><span className={`file-tile ${document?.status === "Issues Found" ? "red" : document?.status === "Verified" ? "green" : "blue"}`}><FileIcon/></span><div><strong>{type}</strong>{document?.identifiedDocumentType && <small>AI identified: {document.identifiedDocumentType}</small>}{latest && <p>{latest.name} · {formatSize(latest.size)} · {document?.versions.length} version{document && document.versions.length === 1 ? "" : "s"}</p>}{document?.importRequestId && <small>Request {document.importRequestId}</small>}</div></div></td>
              <td>{document ? <><StatusBadge status={document.status}/>{document.error && <p className="verification-row-error">{document.error}</p>}</> : <StatusBadge status="Pending Review"/>}</td>
              <td>{document ? document.issues.filter((issue) => !issue.resolved).length : "Required by verification service"}</td>
              <td><div className="verification-row-actions">{document && <><button className="text-button" onClick={() => viewFile(document)}>View</button><button className="text-button" onClick={() => setSelectedIssue({ documentId: document.id, issueId: document.issues[0]?.id ?? "" })} disabled={document.issues.length === 0}>View issues ({document.issues.length})</button>{(document.history?.length ?? 0) > 0 && <button className="text-button" onClick={() => setHistoryOpen(historyOpen === document.id ? undefined : document.id)}>{historyOpen === document.id ? "Hide history" : "History"}</button>}</>}<label className="verification-replace"> {document ? "Replace / add version" : "Upload"}<input type="file" accept=".pdf,.jpg,.jpeg,.png,application/pdf,image/jpeg,image/png" onChange={(event) => { selectFiles(event.currentTarget.files, document?.id); event.currentTarget.value = ""; }}/></label></div></td>
            </tr>;
            if (!document || historyOpen !== document.id) return [row];
            const historyRow = <tr className="verification-history-row" key={`${id}-history`}><td colSpan={4}><strong>Version and verification history</strong><div>{document.versions.map((version) => {
              const entries = (document.history ?? []).filter((item) => item.versionId === version.id);
              const currentVersion = latestVersion(document)?.id === version.id;
              return <article key={version.id}><div><strong>{version.name}</strong><small>Uploaded {new Date(version.uploadedAt).toLocaleString()}</small></div>{currentVersion && <StatusBadge status={document.status} />}{entries.map((entry, entryIndex) => <section key={`${entry.versionId}-${entry.recordedAt}-${entryIndex}`}><StatusBadge status={entry.status} /><span>Checked {new Date(entry.recordedAt).toLocaleString()}</span>{entry.issues.map((issue) => <p key={issue.id}>{issue.field}{issue.corrections.map((correction) => ` · Correction confirmed: ${correction.originalValue} → ${correction.suggestedValue}`)}{issue.humanReviews.map((review) => ` · Human review ${review.status}${review.comments ? `: ${review.comments}` : ""}${review.correctedResult ? `: ${review.correctedResult}` : ""}`)}</p>)}</section>)}</article>;
            })}</div></td></tr>;
            return [row, historyRow];
          })}</tbody>
        </table></div>}
    </section>
    {agentAccessBlocker
      ? <section className="verification-next-step locked" aria-live="polite">
        <div><span className="eyebrow">NEXT STEP</span><h2><LockIcon/>Complete document verification to access C&amp;F Agents.</h2><p>{agentAccessBlocker}</p></div>
        <button className="primary" disabled aria-disabled="true"><LockIcon/>Find C&amp;F Agent</button>
      </section>
      : <section className="verification-next-step" aria-live="polite">
        <div><span className="eyebrow">NEXT STEP</span><h2>Continue with a clearing & forwarding agent</h2><p>Open the existing C&F Agents section to find an agent or continue with your existing assignment.</p></div>
        <button className="primary" onClick={() => onFindAgent(importRequestId.trim())}>Find C&amp;F Agent</button>
      </section>}

    {selectedIssueInfo && <div className="modal-backdrop" onClick={() => { setSelectedIssue(undefined); setSuggestion(undefined); }}><section className="modal verification-issue-modal" role="dialog" aria-modal="true" aria-labelledby="verification-issue-title" onClick={(event) => event.stopPropagation()}>
      <div className="modal-top"><div><span className="kicker">DOCUMENT ISSUE</span><h2 id="verification-issue-title">{selectedIssueInfo.issue.field}</h2></div><button aria-label="Close issue details" onClick={() => { setSelectedIssue(undefined); setSuggestion(undefined); }}>×</button></div>
      <p className="verification-issue-document">{latestVersion(selectedIssueInfo.document)?.name} · {selectedIssueInfo.document.type}</p>
      {selectedIssueInfo.document.issues.length > 1 && <label className="verification-issue-select">Affected issue<select value={selectedIssueInfo.issue.id} onChange={(event) => setSelectedIssue({ documentId: selectedIssueInfo.document.id, issueId: event.target.value })}>{selectedIssueInfo.document.issues.map((issue) => <option value={issue.id} key={issue.id}>{issue.field}</option>)}</select></label>}
      <dl className="verification-issue-values"><div><dt>Extracted value</dt><dd>{selectedIssueInfo.issue.extractedValue || "Not provided by verification service"}</dd></div><div><dt>Expected / matching value</dt><dd>{selectedIssueInfo.issue.expectedValue || "Not provided by verification service"}</dd></div></dl>
      <p className="verification-issue-explanation">{selectedIssueInfo.issue.explanation}</p>
      <p className="verification-source">Source: {selectedIssueInfo.issue.sourceDocument || latestVersion(selectedIssueInfo.document)?.name || "Not provided"}{selectedIssueInfo.issue.page ? ` · Page ${selectedIssueInfo.issue.page}` : ""}</p>
      {selectedIssueInfo.issue.corrections.map((correction, index) => <div className="verification-correction-history" key={`${correction.confirmedAt}-${index}`}><strong>Importer-confirmed correction</strong><p>{correction.originalValue} → {correction.suggestedValue}</p><small>{new Date(correction.confirmedAt).toLocaleString()}</small></div>)}
      {selectedIssueInfo.issue.humanReviews.map((review) => <div className="verification-review-history" key={review.id}><strong>Human verification · {review.status}</strong><p>{review.reviewer ? `Reviewer: ${review.reviewer}` : "Reviewer assignment pending"}</p><p>Fee: {review.currency} {review.fee.toLocaleString()}</p>{review.comments && <p>{review.comments}</p>}{review.correctedResult && <p>Corrected result: {review.correctedResult}</p>}{review.paymentUrl && <p><a href={review.paymentUrl} rel="noreferrer">Continue to secure payment</a></p>}<button className="text-button" onClick={() => void refreshHumanReview(selectedIssueInfo.document.id, selectedIssueInfo.issue.id, review.id)} disabled={isBusy}>Refresh review status</button></div>)}
      {!selectedIssueInfo.issue.resolved && <div className="verification-resolution-actions">
        <section><h3>AI correction</h3><p>AI suggestions use available document evidence. Your uploaded file is never edited.</p><button className="secondary" onClick={() => void requestSuggestion()} disabled={isBusy}>Suggest a correction</button>
          {suggestion && <div className="verification-suggestion"><p><strong>Original:</strong> {suggestion.originalValue}</p><p><strong>Suggested:</strong> {suggestion.suggestedValue}</p><p>{suggestion.explanation}</p><button className="primary" onClick={() => void confirmCorrection()} disabled={isBusy}>Confirm and apply correction</button></div>}
        </section>
        <section><h3>Human verification · paid</h3><p>Request review by an available professional. The fee is shown before you authorize payment.</p><button className="secondary" onClick={() => void loadReviewQuote(selectedIssueInfo.document.id, selectedIssueInfo.issue.id)} disabled={isBusy}>Get review fee</button></section>
      </div>}
      {error && <p className="verification-alert" role="alert">{error}</p>}
    </section></div>}

    {reviewIssue && reviewQuote && <div className="modal-backdrop" onClick={() => { setReviewIssue(undefined); setReviewQuote(undefined); }}><section className="modal" role="dialog" aria-modal="true" aria-labelledby="review-quote-title" onClick={(event) => event.stopPropagation()}>
      <div className="modal-top"><div><span className="kicker">PAID HUMAN VERIFICATION</span><h2 id="review-quote-title">Review fee</h2><p>The service fee is provided by the review service. No payment is simulated.</p></div><button aria-label="Close fee quote" onClick={() => { setReviewIssue(undefined); setReviewQuote(undefined); }}>×</button></div>
      <div className="verification-review-fee"><span>Professional review</span><strong>{reviewQuote.currency} {reviewQuote.fee.toLocaleString()}</strong></div>
      <p className="verification-issue-explanation">When you continue, the configured review/payment service will process your request and assign an available reviewer.</p>
      <button className="primary full" onClick={() => void requestHumanReview()} disabled={isBusy}>Continue to payment and request review</button>
    </section></div>}
  </>;
}
