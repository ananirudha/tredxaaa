import { useCallback, useEffect, useState } from "react";
import { ClearanceTimeline } from "./CfWorkspace";
import { loadWorkspaceDocuments } from "./DocumentVerification";
import {
  agencyName, authorizeAgent, caseId, formatDate, getCase, listCases, readAssignmentRecord, subscribeToChanges,
  type ClearanceCase,
} from "./clearanceStore";
import { FilePreview, Glyph, Pill } from "./clearanceUi";

/**
 * The importer authorizes a C&F agent for one import request. An agent already assigned to that
 * request is shown instead of being replaced, and an earlier assignment not yet linked to a
 * request is linked without asking for authorization again.
 */
export function AssignAgentModal({ agentId, agentName, importerWorkspaceId, importerName, onClose, onOpenAssignment }: {
  agentId: string; agentName: string; importerWorkspaceId: string; importerName: string; onClose: () => void; onOpenAssignment: () => void;
}) {
  const [requestIds, setRequestIds] = useState<string[]>([]);
  const [importRequestId, setImportRequestId] = useState("");
  const [authorized, setAuthorized] = useState(false);
  const [existing, setExisting] = useState<ClearanceCase>();
  const [checking, setChecking] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState<ClearanceCase>();
  const legacy = readAssignmentRecord();
  // An assignment made earlier for this agent but never tied to a request keeps its authorization.
  const carriedOver = legacy && !legacy.caseId && legacy.agentId === agentId
    && (!legacy.importerWorkspaceId || legacy.importerWorkspaceId === importerWorkspaceId) ? legacy : undefined;

  useEffect(() => {
    loadWorkspaceDocuments(importerWorkspaceId).then((workspace) => {
      const ids = [...new Set(workspace.documents.filter((document) => !document.removed && document.importRequestId).map((document) => document.importRequestId.trim().toUpperCase()))];
      setRequestIds(ids);
      setImportRequestId((current) => current || ids[0] || "");
    }).catch(() => setRequestIds([]));
  }, [importerWorkspaceId]);

  useEffect(() => {
    const reference = importRequestId.trim();
    if (!reference) { setExisting(undefined); return; }
    let active = true;
    setChecking(true);
    getCase(caseId(importerWorkspaceId, reference))
      .then((found) => { if (active) setExisting(found); })
      .catch(() => { if (active) setExisting(undefined); })
      .finally(() => { if (active) setChecking(false); });
    return () => { active = false; };
  }, [importRequestId, importerWorkspaceId]);

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    setError("");
    if (!carriedOver && !authorized) {
      setError(`Confirm that you authorize ${agentName} for this import request.`);
      return;
    }
    setSaving(true);
    try {
      const result = await authorizeAgent({
        importerWorkspaceId, importerName, importRequestId, agentId,
        authorizedBy: importerName,
        authorizedAt: carriedOver?.assignedAt,
      });
      if (result.existing) setExisting(result.clearanceCase);
      else setDone(result.clearanceCase);
    } catch (assignError) {
      setError(assignError instanceof Error ? assignError.message : "The agent could not be assigned.");
    } finally {
      setSaving(false);
    }
  };

  return <div className="modal-backdrop" onClick={onClose}>
    <form className="modal cf-assign-modal" role="dialog" aria-modal="true" aria-labelledby="cf-assign-title" onClick={(event) => event.stopPropagation()} onSubmit={submit}>
      <div className="modal-top"><div><span className="kicker">ASSIGN C&amp;F AGENT</span><h2 id="cf-assign-title">{agentName}</h2></div><button type="button" aria-label="Close" onClick={onClose}>×</button></div>
      {done ? <>
        <div className="cf-success"><Glyph name="check" size={18}/><div><strong>Authorization sent</strong><p>{agentName} can accept import request {done.importRequestId}. Once accepted, they can see all documents you upload for it, including later ones.</p></div></div>
        <div className="modal-actions"><button type="button" className="secondary" onClick={onClose}>Close</button><button type="button" className="primary" onClick={onOpenAssignment}>View assignment</button></div>
      </> : <>
        <label>Import request / order reference
          <input list="cf-request-ids" value={importRequestId} onChange={(event) => setImportRequestId(event.target.value)} placeholder="The reference used in your Document Center" required/>
          <datalist id="cf-request-ids">{requestIds.map((id) => <option key={id} value={id}/>)}</datalist>
        </label>
        {checking ? <p className="cf-muted" role="status">Checking existing assignments…</p>
          : existing ? <div className="cf-pending" role="status"><Glyph name="alert"/><div><strong>{existing.agentName} is already assigned to {existing.importRequestId}</strong><p>{existing.status === "Accepted" ? "The agent accepted on " + formatDate(existing.acceptedAt ?? existing.updatedAt) : "Waiting for the agent to accept"}. The assignment is kept as it is; nothing needs to be authorized again.</p></div></div>
          : carriedOver ? <p className="cf-muted">You assigned {agentName} earlier. This links that assignment and its authorization to the import request above.</p>
          : <label className="cf-confirm"><input type="checkbox" checked={authorized} onChange={(event) => setAuthorized(event.target.checked)}/>I authorize {agentName} to access the documents for this import request and to act as my C&amp;F agent for its customs clearance.</label>}
        {error && <p className="auth-error" role="alert">{error}</p>}
        <div className="modal-actions">
          <button type="button" className="secondary" onClick={onClose}>Cancel</button>
          {existing ? <button type="button" className="primary" onClick={onOpenAssignment}>View existing assignment</button>
            : <button type="submit" className="primary" disabled={saving || checking}>{saving ? "Assigning…" : carriedOver ? "Link assignment" : "Assign and authorize"}</button>}
        </div>
      </>}
    </form>
  </div>;
}

/** The importer's read-only view of each C&F assignment and its clearance progress. */
export function ImporterClearanceProgress({ importerWorkspaceId, onFindAgent }: { importerWorkspaceId: string; onFindAgent: () => void }) {
  const [cases, setCases] = useState<ClearanceCase[]>();
  const [error, setError] = useState("");
  const [preview, setPreview] = useState<{ file: Blob; name: string }>();

  const reload = useCallback(async () => {
    try {
      setCases((await listCases()).filter((item) => item.importerWorkspaceId === importerWorkspaceId));
      setError("");
    } catch (loadError) {
      setError(loadError instanceof Error ? loadError.message : "Clearance progress could not be loaded.");
    }
  }, [importerWorkspaceId]);

  useEffect(() => {
    void reload();
    return subscribeToChanges(() => void reload());
  }, [reload]);

  if (error) return <div className="verification-alert" role="alert">{error}</div>;
  if (!cases) return <p className="verification-empty" role="status">Loading clearance progress…</p>;
  if (cases.length === 0) {
    const earlier = readAssignmentRecord();
    const unlinked = earlier && !earlier.caseId && (!earlier.importerWorkspaceId || earlier.importerWorkspaceId === importerWorkspaceId) ? earlier : undefined;
    return <section className="verification-next-step cf-importer-empty"><div><span className="eyebrow">ASSIGNED C&amp;F AGENT</span>
      {unlinked
        ? <><h2>You assigned {unlinked.agentName ?? agencyName(unlinked.agentId)}</h2><p>This assignment is kept. Link it to an import request from Find C&amp;F Agents so the agent can access that request's documents; you won't need to authorize again.</p></>
        : <><h2>No C&amp;F agent is linked to an import request yet</h2><p>Assign and authorize an agent from Find C&amp;F Agents. Progress from your agent will appear here.</p></>}
    </div><button className="primary" onClick={onFindAgent}>{unlinked ? "Link to an import request" : "Find C&F Agent"}</button></section>;
  }

  return <>
    {cases.map((item) => {
      const finalized = item.drafts[item.drafts.length - 1]?.kind === "Finalized";
      return <section className="panel cf-importer-case" key={item.id}>
        <div className="cf-step-head"><div><span className="kicker">IMPORT REQUEST {item.importRequestId}</span><h2>{item.agentName}</h2><p>Authorized {formatDate(item.authorizedAt)}{item.acceptedAt ? ` · accepted ${formatDate(item.acceptedAt)}` : ""}</p></div>
          <Pill tone={item.status === "Accepted" ? "green" : "amber"}>{item.status}</Pill></div>
        <div className="cf-importer-summary">
          <div><span>Your documents</span><strong>{item.status === "Accepted" ? "Shared with agent" : "Shared once accepted"}</strong></div>
          <div><span>Bill of Entry</span><strong>{finalized ? "Finalized by agent" : item.drafts.length ? "In preparation" : "Not started"}</strong></div>
          <div><span>Customs clearance</span><strong>{item.statusUpdates.length ? item.statusUpdates[item.statusUpdates.length - 1].stage : "Not started"}</strong></div>
        </div>
        <ClearanceTimeline clearanceCase={item} onPreview={setPreview}/>
        <p className="cf-muted">Customs submission and release are handled by your C&amp;F agent through the official Customs system. Tradexa shows the updates and documents they record.</p>
      </section>;
    })}
    {preview && <FilePreview file={preview.file} name={preview.name} onClose={() => setPreview(undefined)}/>}
  </>;
}
