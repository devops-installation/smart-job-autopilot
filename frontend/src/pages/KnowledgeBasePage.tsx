import { useEffect, useState } from "react";
import { AlertTriangle, CheckCircle2, Edit3, Plus, RefreshCw, Search, Trash2 } from "lucide-react";
import { api } from "../services/api";
import type { CandidateFact, PendingQuestion, QAItem } from "../types";

const CATEGORIES = [
  "all",
  "notice_period",
  "ctc_current",
  "ctc_expected",
  "date_of_birth",
  "employment_status",
  "experience_years",
  "skill_experience",
  "preferred_locations",
  "last_working_day",
  "personal_profile",
  "custom_screening",
];

export function KnowledgeBasePage({ refreshSignal, onMutated }: { refreshSignal: number; onMutated: () => void }) {
  const [items, setItems] = useState<QAItem[]>([]);
  const [pending, setPending] = useState<PendingQuestion[]>([]);
  const [facts, setFacts] = useState<CandidateFact[]>([]);
  const [pendingEdits, setPendingEdits] = useState<Record<number, string>>({});

  const [search, setSearch] = useState("");
  const [category, setCategory] = useState("all");
  const [sourceFilter, setSourceFilter] = useState("all");

  const [newQ, setNewQ] = useState("");
  const [newA, setNewA] = useState("");
  const [newCat, setNewCat] = useState("skill_experience");
  const [newCanonicalQ, setNewCanonicalQ] = useState("");
  const [newKeywords, setNewKeywords] = useState("");
  const [newAliases, setNewAliases] = useState("");
  const [newAnsType, setNewAnsType] = useState("text");

  const [editId, setEditId] = useState<number | null>(null);
  const [editAns, setEditAns] = useState("");
  const [editCat, setEditCat] = useState("");
  const [editCanonicalQ, setEditCanonicalQ] = useState("");
  const [editKeywords, setEditKeywords] = useState("");
  const [editAliases, setEditAliases] = useState("");
  const [editAnsType, setEditAnsType] = useState("text");

  const [factKey, setFactKey] = useState("");
  const [factVal, setFactVal] = useState("");
  const [factType, setFactType] = useState("text");
  const [factUnit, setFactUnit] = useState("");
  const [factCat, setFactCat] = useState("personal");
  const [factSearch, setFactSearch] = useState("");

  async function load() {
    const [qaRes, pqRes, factsRes] = await Promise.all([
      api.getQA({ search, category, answer_source: sourceFilter, limit: 200 }),
      api.getPendingQuestions(),
      api.getFacts("", factSearch),
    ]);
    setItems(qaRes.items);
    setPending(pqRes.items);
    setFacts(factsRes.items);
    const drafts: Record<number, string> = {};
    for (const p of pqRes.items) {
      drafts[p.id] = pendingEdits[p.id] ?? p.suggested_answer ?? "";
    }
    setPendingEdits(drafts);
  }

  useEffect(() => {
    load();
  }, [search, category, sourceFilter, factSearch, refreshSignal]);

  async function handleAdd() {
    if (!newQ.trim() || !newA.trim()) return;
    await api.addQA(newQ.trim(), newA.trim(), newCat, {
      canonical_question: newCanonicalQ.trim() || undefined,
      keywords: newKeywords.split(",").map((s) => s.trim()).filter(Boolean),
      alternative_phrasings: newAliases.split("|").map((s) => s.trim()).filter(Boolean),
      expected_answer_type: newAnsType,
      verification_status: "verified",
      confidence: 1.0,
    });
    setNewQ("");
    setNewA("");
    setNewCanonicalQ("");
    setNewKeywords("");
    setNewAliases("");
    await load();
    onMutated();
  }

  async function handleSaveEdit(id: number) {
    if (!editAns.trim()) return;
    await api.patchQA(id, {
      answer: editAns.trim(),
      category: editCat,
      canonical_question: editCanonicalQ.trim() || undefined,
      keywords: editKeywords.split(",").map((s) => s.trim()).filter(Boolean),
      alternative_phrasings: editAliases.split("|").map((s) => s.trim()).filter(Boolean),
      expected_answer_type: editAnsType,
      verification_status: "verified",
      answer_source: "user_approved",
      confidence: 1.0,
    });
    setEditId(null);
    await load();
    onMutated();
  }

  async function handleSaveFact() {
    if (!factKey.trim() || !factVal.trim()) return;
    await api.upsertFact({
      fact_key: factKey.trim(),
      fact_value: factVal.trim(),
      data_type: factType,
      unit: factUnit.trim(),
      category: factCat,
      verified: true,
      source: "manual",
      resolve_conflict: true,
    });
    setFactKey("");
    setFactVal("");
    setFactUnit("");
    await load();
    onMutated();
  }

  async function handleSyncFacts() {
    await api.syncFacts();
    await load();
    onMutated();
  }

  async function handleImportSkill() {
    await api.importSkillFacts();
    await load();
    onMutated();
  }

  async function handleVerifyFact(f: CandidateFact) {
    await api.upsertFact({
      fact_key: f.fact_key,
      fact_value: f.fact_value,
      data_type: f.data_type,
      unit: f.unit,
      category: f.category,
      verified: true,
      source: "manual",
      resolve_conflict: true,
    });
    await load();
    onMutated();
  }

  async function handleDelete(id: number) {
    await api.deleteQA(id);
    await load();
    onMutated();
  }

  async function handleResolvePending(pq: PendingQuestion) {
    const ans = (pendingEdits[pq.id] || "").trim();
    if (!ans) return;
    await api.resolvePendingQuestion(pq.id, ans, "custom_screening");
    await load();
    onMutated();
  }

  async function handleDismissPending(id: number) {
    await api.dismissPendingQuestion(id);
    await load();
    onMutated();
  }

  return (
    <div>
      <div className="section-head">
        <div>
          <h1 style={{ margin: 0, fontSize: 22 }}>Question &amp; Answer Knowledge Base</h1>
          <div style={{ fontSize: 13, color: "#64748b", marginTop: 3 }}>
            Manage verified SQLite answers so portals resolve questions locally without redundant AI calls.
          </div>
        </div>
      </div>

      {/* Screen 6: Pending Unresolved Question Queue */}
      {pending.length > 0 && (
        <div className="card" style={{ marginBottom: 18, borderColor: "#fcd34d", background: "#fffbeb" }}>
          <h2 className="section-title" style={{ marginBottom: 10 }}>
            Pending Questions Needing Review ({pending.length})
          </h2>
          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            {pending.map((pq) => (
              <div key={pq.id} className="card" style={{ padding: 14 }}>
                <div style={{ display: "flex", justifyContent: "space-between", fontSize: 12, color: "#64748b" }}>
                  <span><strong>{pq.company || "Portal"}</strong> · {pq.portal} · {pq.field_type}</span>
                  <span>{pq.reason}</span>
                </div>
                <div style={{ fontWeight: 700, fontSize: 14, margin: "6px 0" }}>{pq.question_text}</div>
                {pq.options && pq.options.length > 0 && (
                  <div style={{ fontSize: 11, color: "#475569", marginBottom: 6 }}>
                    Options: {pq.options.join(" | ")}
                  </div>
                )}
                <textarea
                  className="textarea"
                  rows={2}
                  placeholder="Enter verified answer to save to SQLite Knowledge Base..."
                  value={pendingEdits[pq.id] ?? ""}
                  onChange={(e) => setPendingEdits({ ...pendingEdits, [pq.id]: e.target.value })}
                />
                <div style={{ display: "flex", gap: 8, marginTop: 8 }}>
                  <button className="btn btn-success btn-sm" onClick={() => handleResolvePending(pq)}>
                    Save Answer to KB
                  </button>
                  <button className="btn btn-outline btn-sm" onClick={() => handleDismissPending(pq.id)}>
                    Dismiss
                  </button>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      <div className="two-col">
        {/* Left: Saved Q&A Manager */}
        <div className="card">
          <div className="section-head">
            <h2 className="section-title">Saved Q&amp;A Entries ({items.length})</h2>
          </div>

          <div style={{ display: "flex", gap: 8, marginBottom: 12, flexWrap: "wrap" }}>
            <div style={{ display: "flex", alignItems: "center", gap: 6, flex: 1, minWidth: 180 }}>
              <Search size={15} color="#64748b" />
              <input className="input" placeholder="Search question or answer..." value={search} onChange={(e) => setSearch(e.target.value)} />
            </div>
            <select className="select input-sm" value={category} onChange={(e) => setCategory(e.target.value)}>
              {CATEGORIES.map((c) => (
                <option key={c} value={c}>{c === "all" ? "All Categories" : c}</option>
              ))}
            </select>
            <select className="select input-sm" value={sourceFilter} onChange={(e) => setSourceFilter(e.target.value)}>
              <option value="all">All Sources</option>
              <option value="user_approved">Manual / Approved</option>
              <option value="profile_verified">Profile Verified</option>
              <option value="ai_generated">AI Generated</option>
            </select>
          </div>

          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            {items.map((qa) => (
              <div key={qa.id} style={{ border: qa.verification_status === "conflict" ? "1px solid #f59e0b" : "1px solid #e2e8f0", borderRadius: 10, padding: 12, background: "#fff" }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, marginBottom: 6 }}>
                  <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                    <span className="pill">{qa.category || "custom_screening"}</span>
                    <span className={`pill ${qa.answer_source === "ai_generated" ? "warn" : "ok"}`}>{qa.answer_source}</span>
                    {qa.verification_status === "verified" && (
                      <span className="pill ok"><CheckCircle2 size={12} /> Verified</span>
                    )}
                    {qa.verification_status === "conflict" && (
                      <span className="pill warn"><AlertTriangle size={12} /> Conflict</span>
                    )}
                    {qa.expected_answer_type && <span className="pill">{qa.expected_answer_type}</span>}
                    {typeof qa.confidence === "number" && <span className="pill">{Math.round(qa.confidence * 100)}% conf</span>}
                    <span className="pill">Used {qa.usage_count || 1}x</span>
                    {qa.question_id && <span className="pill" style={{ color: "#64748b" }}>ID: {qa.question_id}</span>}
                  </div>
                  <div style={{ display: "flex", gap: 6 }}>
                    <button
                      className="btn btn-outline btn-sm"
                      onClick={() => {
                        setEditId(qa.id);
                        setEditAns(qa.answer);
                        setEditCat(qa.category || "custom_screening");
                        setEditCanonicalQ(qa.canonical_question || "");
                        setEditKeywords((qa.keywords || []).join(", "));
                        setEditAliases((qa.alternative_phrasings || []).join(" | "));
                        setEditAnsType(qa.expected_answer_type || "text");
                      }}
                    >
                      <Edit3 size={12} /> Edit
                    </button>
                    <button className="btn btn-danger btn-sm" onClick={() => handleDelete(qa.id)}>
                      <Trash2 size={12} />
                    </button>
                  </div>
                </div>

                <div style={{ fontWeight: 700, fontSize: 13 }}>{qa.original_question}</div>
                {qa.canonical_question && qa.canonical_question !== qa.original_question && (
                  <div style={{ fontSize: 11, color: "#475569", marginTop: 2 }}>Canonical: {qa.canonical_question}</div>
                )}
                {((qa.keywords && qa.keywords.length > 0) || (qa.alternative_phrasings && qa.alternative_phrasings.length > 0)) && (
                  <div style={{ fontSize: 11, color: "#64748b", marginTop: 3 }}>
                    {qa.keywords && qa.keywords.length > 0 && <span>Keywords: {qa.keywords.join(", ")} </span>}
                    {qa.alternative_phrasings && qa.alternative_phrasings.length > 0 && (
                      <span>· Aliases: {qa.alternative_phrasings.join(" | ")}</span>
                    )}
                  </div>
                )}
                {editId === qa.id ? (
                  <div style={{ marginTop: 8 }}>
                    <input className="input input-sm" style={{ marginBottom: 6 }} placeholder="Canonical question..." value={editCanonicalQ} onChange={(e) => setEditCanonicalQ(e.target.value)} />
                    <textarea className="textarea" rows={2} value={editAns} onChange={(e) => setEditAns(e.target.value)} />
                    <input className="input input-sm" style={{ marginTop: 6 }} placeholder="Keywords (comma-separated)" value={editKeywords} onChange={(e) => setEditKeywords(e.target.value)} />
                    <input className="input input-sm" style={{ marginTop: 6 }} placeholder="Alternative phrasings (| separated)" value={editAliases} onChange={(e) => setEditAliases(e.target.value)} />
                    <div style={{ display: "flex", gap: 8, marginTop: 6, flexWrap: "wrap" }}>
                      <select className="select input-sm" value={editCat} onChange={(e) => setEditCat(e.target.value)}>
                        {CATEGORIES.filter((c) => c !== "all").map((c) => (
                          <option key={c} value={c}>{c}</option>
                        ))}
                      </select>
                      <select className="select input-sm" value={editAnsType} onChange={(e) => setEditAnsType(e.target.value)}>
                        {["text", "integer", "decimal", "currency", "date", "boolean", "option", "textarea"].map((t) => (
                          <option key={t} value={t}>{t}</option>
                        ))}
                      </select>
                      <button className="btn btn-success btn-sm" onClick={() => handleSaveEdit(qa.id)}>Approve &amp; Save</button>
                      <button className="btn btn-outline btn-sm" onClick={() => setEditId(null)}>Cancel</button>
                    </div>
                  </div>
                ) : (
                  <div style={{ fontSize: 13, color: "#1e293b", marginTop: 4, whiteSpace: "pre-wrap" }}>{qa.answer}</div>
                )}
              </div>
            ))}
            {items.length === 0 && (
              <div style={{ color: "#64748b", fontSize: 13, padding: 12 }}>No Q&amp;A entries match your filters.</div>
            )}
          </div>
        </div>

        {/* Right: Add New Question Form + Candidate Facts Panel */}
        <div style={{ display: "flex", flexDirection: "column", gap: 16, alignSelf: "start" }}>
          <div className="card">
            <h2 className="section-title" style={{ marginBottom: 12 }}>Add New Question &amp; Answer</h2>
            <label style={{ fontSize: 12, fontWeight: 700, display: "block", marginBottom: 4 }}>Recruiter Question</label>
            <textarea
              className="textarea"
              rows={2}
              placeholder="e.g. How many years of AWS experience do you have?"
              value={newQ}
              onChange={(e) => setNewQ(e.target.value)}
            />
            <label style={{ fontSize: 12, fontWeight: 700, display: "block", margin: "8px 0 4px" }}>Canonical Question (optional)</label>
            <input className="input input-sm" placeholder="e.g. What is your date of birth?" value={newCanonicalQ} onChange={(e) => setNewCanonicalQ(e.target.value)} />
            <label style={{ fontSize: 12, fontWeight: 700, display: "block", margin: "8px 0 4px" }}>Verified Answer</label>
            <textarea
              className="textarea"
              rows={2}
              placeholder="Write exact answer to inject..."
              value={newA}
              onChange={(e) => setNewA(e.target.value)}
            />
            <label style={{ fontSize: 12, fontWeight: 700, display: "block", margin: "8px 0 4px" }}>Keywords (comma-separated)</label>
            <input className="input input-sm" placeholder="e.g. dob, birth, age" value={newKeywords} onChange={(e) => setNewKeywords(e.target.value)} />
            <label style={{ fontSize: 12, fontWeight: 700, display: "block", margin: "8px 0 4px" }}>Alternative Phrasings (| separated)</label>
            <input className="input input-sm" placeholder="e.g. When were you born? | Your DOB" value={newAliases} onChange={(e) => setNewAliases(e.target.value)} />
            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8, marginTop: 8 }}>
              <div>
                <label style={{ fontSize: 12, fontWeight: 700, display: "block", marginBottom: 4 }}>Category</label>
                <select className="select" value={newCat} onChange={(e) => setNewCat(e.target.value)}>
                  {CATEGORIES.filter((c) => c !== "all").map((c) => (
                    <option key={c} value={c}>{c}</option>
                  ))}
                </select>
              </div>
              <div>
                <label style={{ fontSize: 12, fontWeight: 700, display: "block", marginBottom: 4 }}>Expected Type</label>
                <select className="select" value={newAnsType} onChange={(e) => setNewAnsType(e.target.value)}>
                  {["text", "integer", "decimal", "currency", "date", "boolean", "option", "textarea"].map((t) => (
                    <option key={t} value={t}>{t}</option>
                  ))}
                </select>
              </div>
            </div>
            <button className="btn btn-primary" style={{ marginTop: 14, width: "100%", justifyContent: "center" }} onClick={handleAdd}>
              <Plus size={15} /> Save Question &amp; Answer
            </button>
          </div>

          <div className="card">
            <div className="section-head" style={{ marginBottom: 8 }}>
              <h2 className="section-title">Candidate Facts ({facts.length})</h2>
              <div style={{ display: "flex", gap: 6 }}>
                <button className="btn btn-outline btn-sm" onClick={handleImportSkill}>Import Skill</button>
                <button className="btn btn-outline btn-sm" onClick={handleSyncFacts}><RefreshCw size={12} /> Sync JSON</button>
              </div>
            </div>
            <input className="input input-sm" style={{ marginBottom: 8 }} placeholder="Filter facts..." value={factSearch} onChange={(e) => setFactSearch(e.target.value)} />
            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 6, marginBottom: 8 }}>
              <input className="input input-sm" placeholder="fact_key" value={factKey} onChange={(e) => setFactKey(e.target.value)} />
              <input className="input input-sm" placeholder="fact_value" value={factVal} onChange={(e) => setFactVal(e.target.value)} />
              <select className="select input-sm" value={factType} onChange={(e) => setFactType(e.target.value)}>
                {["text", "date", "currency", "number", "boolean", "list"].map((t) => <option key={t} value={t}>{t}</option>)}
              </select>
              <input className="input input-sm" placeholder="unit (e.g. INR_LPA)" value={factUnit} onChange={(e) => setFactUnit(e.target.value)} />
            </div>
            <button className="btn btn-success btn-sm" style={{ width: "100%", justifyContent: "center", marginBottom: 10 }} onClick={handleSaveFact}>
              Save Candidate Fact
            </button>
            <div style={{ display: "flex", flexDirection: "column", gap: 6, maxHeight: 320, overflowY: "auto" }}>
              {facts.map((f) => {
                const isConflict = f.conflict_status === "review_conflict" || Boolean(f.conflict_flag);
                const conflictMsg = f.conflict_note || f.conflict_details || "";
                return (
                  <div key={f.fact_key} style={{ border: isConflict ? "1px solid #f59e0b" : "1px solid #e2e8f0", borderRadius: 8, padding: "6px 8px", fontSize: 12 }}>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 4 }}>
                      <strong>{f.fact_key}</strong>
                      <div style={{ display: "flex", gap: 4, flexWrap: "wrap" }}>
                        <span className="pill">{f.data_type}{f.unit ? ` · ${f.unit}` : ""}</span>
                        {isConflict && <span className="pill warn">Review Conflict</span>}
                        {isConflict && (
                          <button className="btn btn-success btn-sm" onClick={() => handleVerifyFact(f)}>Verify</button>
                        )}
                        <button className="btn btn-outline btn-sm" onClick={() => { setFactKey(f.fact_key); setFactVal(f.fact_value); setFactType(f.data_type); setFactUnit(f.unit); setFactCat(f.category); }}>Edit</button>
                      </div>
                    </div>
                    <div style={{ color: "#1e293b", marginTop: 2 }}>{f.fact_value}</div>
                    <div style={{ fontSize: 10, color: "#64748b", marginTop: 2 }}>{f.source} · {f.updated_at}</div>
                    {conflictMsg && <div style={{ color: "#b45309", fontSize: 11, marginTop: 2 }}>{conflictMsg}</div>}
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
