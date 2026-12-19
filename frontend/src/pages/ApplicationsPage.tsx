import { useEffect, useState } from "react";
import { Columns, Plus, Search, Table } from "lucide-react";
import { api } from "../services/api";
import type { ApplicationRecord, PipelineStage } from "../types";

const STAGE_FILTERS = ["ALL", "APPLIED", "INTERVIEW", "SHORTLISTED", "OFFER", "REJECTED", "PENDING", "SKIPPED"];
const KANBAN_STAGES: PipelineStage[] = ["APPLIED", "INTERVIEW", "SHORTLISTED", "OFFER", "REJECTED"];

export function ApplicationsPage({
  onSelectApp,
  refreshSignal,
  onMutated,
}: {
  onSelectApp: (id: number) => void;
  refreshSignal: number;
  onMutated: () => void;
}) {
  const [items, setItems] = useState<ApplicationRecord[]>([]);
  const [total, setTotal] = useState(0);
  const [search, setSearch] = useState("");
  const [stage, setStage] = useState("ALL");
  const [portal, setPortal] = useState("all");
  const [viewMode, setViewMode] = useState<"table" | "kanban">("table");
  const [showAdd, setShowAdd] = useState(false);
  const [newForm, setNewForm] = useState({
    company: "",
    job_title: "",
    location: "Mumbai / Remote",
    portal: "hirist",
    pipeline_stage: "APPLIED" as PipelineStage,
    job_url: "",
  });

  async function load() {
    const res = await api.getApplications({ search, stage, portal, limit: 200 });
    setItems(res.items);
    setTotal(res.total);
  }

  useEffect(() => {
    load();
  }, [search, stage, portal, refreshSignal]);

  async function quickStageChange(id: number, nextStage: PipelineStage) {
    await api.updateApplication(id, { pipeline_stage: nextStage });
    await load();
    onMutated();
  }

  async function handleCreate() {
    if (!newForm.company.trim() || !newForm.job_title.trim()) return;
    await api.createApplication(newForm);
    setShowAdd(false);
    setNewForm({ company: "", job_title: "", location: "Mumbai / Remote", portal: "hirist", pipeline_stage: "APPLIED", job_url: "" });
    await load();
    onMutated();
  }

  return (
    <div>
      <div className="section-head">
        <div>
          <h1 style={{ margin: 0, fontSize: 22 }}>Applications CRM ({total})</h1>
          <div style={{ fontSize: 13, color: "#64748b", marginTop: 3 }}>Track status across Applied, Interview, Shortlisted, Offer, and Rejected.</div>
        </div>
        <div style={{ display: "flex", gap: 8 }}>
          <button className={`btn btn-sm ${viewMode === "table" ? "btn-primary" : "btn-outline"}`} onClick={() => setViewMode("table")}>
            <Table size={14} /> Table
          </button>
          <button className={`btn btn-sm ${viewMode === "kanban" ? "btn-primary" : "btn-outline"}`} onClick={() => setViewMode("kanban")}>
            <Columns size={14} /> Kanban
          </button>
          <button className="btn btn-success btn-sm" onClick={() => setShowAdd((s) => !s)}>
            <Plus size={14} /> Log Application
          </button>
        </div>
      </div>

      {showAdd && (
        <div className="card" style={{ marginBottom: 16 }}>
          <h3 style={{ marginTop: 0, fontSize: 14 }}>Log Application to SQLite</h3>
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(180px, 1fr))", gap: 10 }}>
            <input className="input" placeholder="Company *" value={newForm.company} onChange={(e) => setNewForm({ ...newForm, company: e.target.value })} />
            <input className="input" placeholder="Job Title *" value={newForm.job_title} onChange={(e) => setNewForm({ ...newForm, job_title: e.target.value })} />
            <input className="input" placeholder="Location" value={newForm.location} onChange={(e) => setNewForm({ ...newForm, location: e.target.value })} />
            <select className="select" value={newForm.portal} onChange={(e) => setNewForm({ ...newForm, portal: e.target.value })}>
              <option value="hirist">Hirist</option>
              <option value="naukri">Naukri</option>
              <option value="linkedin">LinkedIn</option>
              <option value="workday">Workday</option>
              <option value="indeed">Indeed</option>
              <option value="portal">Company Portal</option>
            </select>
            <input className="input" placeholder="Job URL" value={newForm.job_url} onChange={(e) => setNewForm({ ...newForm, job_url: e.target.value })} />
          </div>
          <div style={{ display: "flex", gap: 8, marginTop: 10 }}>
            <button className="btn btn-primary btn-sm" onClick={handleCreate}>Save Record</button>
            <button className="btn btn-outline btn-sm" onClick={() => setShowAdd(false)}>Cancel</button>
          </div>
        </div>
      )}

      <div className="card" style={{ marginBottom: 16, padding: 14 }}>
        <div style={{ display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap", justifyContent: "space-between" }}>
          <div style={{ display: "flex", gap: 8, alignItems: "center", flex: 1, minWidth: 220 }}>
            <Search size={16} color="#64748b" />
            <input
              className="input"
              placeholder="Search company, role, location..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </div>
          <select className="select input-sm" value={portal} onChange={(e) => setPortal(e.target.value)}>
            <option value="all">All Portals</option>
            <option value="naukri">Naukri</option>
            <option value="hirist">Hirist</option>
            <option value="linkedin">LinkedIn</option>
            <option value="workday">Workday</option>
            <option value="indeed">Indeed</option>
            <option value="portal">Company Portal</option>
          </select>
        </div>

        <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: 10 }}>
          {STAGE_FILTERS.map((st) => (
            <button
              key={st}
              className={`btn btn-sm ${stage === st ? "btn-primary" : "btn-outline"}`}
              onClick={() => setStage(st)}
            >
              {st}
            </button>
          ))}
        </div>
      </div>

      {viewMode === "table" ? (
        <div className="card">
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Company</th>
                  <th>Job Title</th>
                  <th>Portal</th>
                  <th>Location</th>
                  <th>Pipeline Stage</th>
                  <th>Applied At</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>
                {items.map((app) => (
                  <tr key={app.id}>
                    <td><strong>{app.company || "-"}</strong></td>
                    <td>{app.job_title}</td>
                    <td style={{ textTransform: "capitalize" }}>{app.portal}</td>
                    <td style={{ fontSize: 12, color: "#64748b" }}>{app.location || "-"}</td>
                    <td>
                      <select
                        className="select input-sm"
                        value={app.pipeline_stage}
                        onChange={(e) => quickStageChange(app.id, e.target.value as PipelineStage)}
                      >
                        {STAGE_FILTERS.filter((s) => s !== "ALL").map((s) => (
                          <option key={s} value={s}>{s}</option>
                        ))}
                      </select>
                    </td>
                    <td style={{ fontSize: 12, color: "#64748b" }}>{app.applied_at}</td>
                    <td>
                      <button className="btn btn-outline btn-sm" onClick={() => onSelectApp(app.id)}>
                        Details &rarr;
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ) : (
        <div className="kanban">
          {KANBAN_STAGES.map((col) => {
            const colItems = items.filter((it) => it.pipeline_stage === col);
            return (
              <div key={col} className="kanban-col">
                <div className="kanban-head">
                  <span>{col}</span>
                  <span>{colItems.length}</span>
                </div>
                {colItems.slice(0, 30).map((card) => (
                  <div key={card.id} className="kanban-card" onClick={() => onSelectApp(card.id)}>
                    <div style={{ fontWeight: 700, fontSize: 13 }}>{card.company}</div>
                    <div style={{ fontSize: 12, color: "#334155", marginTop: 2 }}>{card.job_title}</div>
                    <div style={{ fontSize: 11, color: "#64748b", marginTop: 6, display: "flex", justifyContent: "space-between" }}>
                      <span>{card.portal}</span>
                      <span>{card.applied_at.slice(0, 10)}</span>
                    </div>
                  </div>
                ))}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
