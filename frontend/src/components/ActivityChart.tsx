import type { TimelinePoint } from "../types";

export function ActivityChart({ data }: { data: TimelinePoint[] }) {
  if (!data || data.length === 0) {
    return (
      <div style={{ padding: 28, textAlign: "center", color: "#64748b", fontSize: 13 }}>
        No application activity dates recorded yet.
      </div>
    );
  }

  const maxVal = Math.max(1, ...data.map((d) => d.total));

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      <div style={{ display: "flex", alignItems: "flex-end", gap: 8, height: 185, paddingTop: 18, borderBottom: "1px solid #e2e8f0" }}>
        {data.map((pt) => {
          const totalH = Math.max(8, Math.round((pt.total / maxVal) * 145));
          const appH = pt.total > 0 ? Math.round((pt.applied / pt.total) * totalH) : 0;
          const pendH = pt.total > 0 ? Math.round((pt.pending / pt.total) * totalH) : 0;
          const skipH = Math.max(0, totalH - appH - pendH);

          return (
            <div
              key={pt.date}
              title={`${pt.date}: ${pt.applied} applied, ${pt.pending} pending, ${pt.skipped} skipped`}
              style={{
                flex: 1,
                display: "flex",
                flexDirection: "column",
                alignItems: "center",
                justifyContent: "flex-end",
                minWidth: 28,
              }}
            >
              <span style={{ fontSize: 10, color: "#475569", fontWeight: 700, marginBottom: 4 }}>{pt.total}</span>
              <div style={{ width: "68%", maxWidth: 36, display: "flex", flexDirection: "column-reverse", borderRadius: "6px 6px 0 0", overflow: "hidden" }}>
                {appH > 0 && <div style={{ height: appH, background: "#2563eb" }} />}
                {pendH > 0 && <div style={{ height: pendH, background: "#f59e0b" }} />}
                {skipH > 0 && <div style={{ height: skipH, background: "#cbd5e1" }} />}
              </div>
            </div>
          );
        })}
      </div>
      <div style={{ display: "flex", gap: 8 }}>
        {data.map((pt) => (
          <div key={pt.date} style={{ flex: 1, textAlign: "center", fontSize: 10, color: "#64748b", overflow: "hidden", textOverflow: "ellipsis" }}>
            {pt.date.slice(5)}
          </div>
        ))}
      </div>
      <div style={{ display: "flex", gap: 16, fontSize: 11, color: "#475569" }}>
        <span><span style={{ display: "inline-block", width: 10, height: 10, background: "#2563eb", borderRadius: 2, marginRight: 5 }} />Applied / Active</span>
        <span><span style={{ display: "inline-block", width: 10, height: 10, background: "#f59e0b", borderRadius: 2, marginRight: 5 }} />Pending / Unconfirmed</span>
        <span><span style={{ display: "inline-block", width: 10, height: 10, background: "#cbd5e1", borderRadius: 2, marginRight: 5 }} />Skipped</span>
      </div>
    </div>
  );
}
