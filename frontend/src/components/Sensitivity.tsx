import { Bar, BarChart, CartesianGrid, Cell, LabelList, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { fmt } from "../api";
import { Panel, Table } from "./ui";

const css = (v: string) => getComputedStyle(document.documentElement).getPropertyValue(v).trim() || "#888";

/** Savings of each sensitivity case (one assumption changed) and which closures hold in every case. */
export default function Sensitivity({ data }: { data: any }) {
  const cases = data.cases ?? [];
  const robust = data.site_robustness ?? [];
  const always = robust.filter((x: any) => x.closed_in_cases === x.cases).map((x: any) => x.site);
  const swing = robust.filter((x: any) => x.closed_in_cases < x.cases);
  const text = css("--text-2"), grid = css("--line");
  const rows = cases.map((c: any, i: number) => ({ label: c.case, value: +(c.savings_pct * 100).toFixed(1), isReference: i === 0 }))  // never name a field "ref": recharts spreads data fields onto SVG elements;
  return (
    <Panel title={`Sensitivity — one assumption changed at a time (run ${data.run_at})`} exportRows={cases}>
      <div className="grid two">
        <div>
          <ResponsiveContainer width="100%" height={36 * rows.length + 40}>
            <BarChart data={rows} layout="vertical" margin={{ left: 10, right: 44, top: 4, bottom: 4 }}>
              <CartesianGrid horizontal={false} stroke={grid} />
              <XAxis type="number" unit=" %" tick={{ fill: text, fontSize: 11 }} stroke={grid} />
              <YAxis type="category" dataKey="label" width={210} tick={{ fill: text, fontSize: 12 }} stroke={grid} />
              <Tooltip formatter={(v: any) => [`${v} %`, "annual savings"]} cursor={{ fill: grid, opacity: .35 }}
                contentStyle={{ background: css("--surface"), border: `1px solid ${grid}`, borderRadius: 8, color: css("--text") }} />
              <Bar dataKey="value" radius={[0, 4, 4, 0]} isAnimationActive={false}>
                {rows.map((r: any, i: number) => <Cell key={i} fill={r.isReference ? css("--series-main") : css("--copper")} />)}
                <LabelList dataKey="value" position="right" style={{ fill: text, fontSize: 11 }} formatter={(v: any) => `${v} %`} />
              </Bar>
            </BarChart>
          </ResponsiveContainer>
          <p className="small muted">Dark bar = reference. Today's cost is re-costed with the same change, so savings stay comparable.</p>
        </div>
        <div>
          <h3>Closed in every case</h3>
          <p>{always.join(", ") || "none"}</p>
          <h3>Swing sites — closed only under some assumptions</h3>
          <p>{swing.map((x: any) => `${x.site} (${x.closed_in_cases}/${x.cases})`).join(", ") || "none"}</p>
          <Table rows={cases} max={20} cols={[
            { key: "case", label: "Case" },
            { key: "savings_eur", label: "Savings", align: "right", render: (c) => fmt.meur(c.savings_eur, 0) },
            { key: "sites_closed", label: "Closures", align: "right" },
            { key: "also_closed_vs_reference", label: "Also closes" },
            { key: "kept_open_vs_reference", label: "Keeps open" },
          ]} />
        </div>
      </div>
    </Panel>
  );
}
