import { Bar, BarChart, CartesianGrid, Cell, LabelList, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { fmt } from "../api";

const css = (v: string) => getComputedStyle(document.documentElement).getPropertyValue(v).trim() || "#888";
const SHORT: Record<string, string> = {
  site_fixed: "Site fixed", line_fixed: "Line fixed", variable_conversion: "Conversion", dry_goods: "Dry goods",
  bulk_transport: "Bulk transport", fg_transport: "FG transport", closure_annualised: "Closures (ann.)",
  transfer_annualised: "Transfers (ann.)",
};

/** Waterfall from today's annual cost to the scenario's: one bar per lever (saving ↓ or extra cost ↑). */
export default function SavingsBridge({ rows }: { rows: any[] }) {
  const total = rows.find((r) => r.lever === "TOTAL");
  if (!total) return null;
  const levers = rows.filter((r) => r.lever !== "TOTAL" && Math.abs(r.savings_eur) > 1);
  let level = total.baseline_eur / 1e6;
  const data: any[] = [{ label: "Today", base: 0, value: level, kind: "total" }];
  levers.forEach((r) => {
    const d = -r.savings_eur / 1e6; // negative = saving
    const next = level + d;
    data.push({ label: SHORT[r.lever] ?? r.label, base: Math.min(level, next), value: Math.abs(d), delta: d,
      kind: d < 0 ? "saving" : "cost" });
    level = next;
  });
  data.push({ label: "Scenario", base: 0, value: total.scenario_eur / 1e6, kind: "total" });
  const fill = { total: css("--series-main"), saving: css("--role-receiving"), cost: css("--role-losing") } as Record<string, string>;
  const text = css("--text-2"), grid = css("--line");
  return (
    <>
      <ResponsiveContainer width="100%" height={360}>
        <BarChart data={data} margin={{ top: 22, right: 8, left: 0, bottom: 4 }}>
          <CartesianGrid vertical={false} stroke={grid} />
          <XAxis dataKey="label" tick={{ fill: text, fontSize: 11 }} stroke={grid} interval={0} angle={-35}
            textAnchor="end" height={70} />
          <YAxis domain={[0, "auto"]} tick={{ fill: text, fontSize: 11 }} stroke={grid} unit=" M€" width={70} />
          <Tooltip cursor={{ fill: grid, opacity: 0.35 }}
            contentStyle={{ background: css("--surface"), border: `1px solid ${grid}`, borderRadius: 8, color: css("--text") }}
            formatter={(_: any, __: any, p: any) => p.payload.kind === "total"
              ? [fmt.meur(p.payload.value * 1e6), "annual cost"]
              : [`${p.payload.delta < 0 ? "−" : "+"}${fmt.meur(Math.abs(p.payload.delta) * 1e6)}`, p.payload.delta < 0 ? "saving" : "extra cost"]} />
          <Bar dataKey="base" stackId="w" fill="transparent" isAnimationActive={false} />
          <Bar dataKey="value" stackId="w" radius={[4, 4, 0, 0]} isAnimationActive={false}>
            {data.map((d, i) => <Cell key={i} fill={fill[d.kind]} />)}
            <LabelList dataKey="value" position="top" style={{ fill: text, fontSize: 11 }}
              formatter={(v: any) => `${Math.round(Number(v))}`} />
          </Bar>
        </BarChart>
      </ResponsiveContainer>
      <div className="legend">
        <span><i className="sq" style={{ background: fill.total }} />Annual cost (M€)</span>
        <span><i className="sq" style={{ background: fill.saving }} />Saving</span>
        <span><i className="sq" style={{ background: fill.cost }} />Extra cost (one-offs, annualised)</span>
      </div>
    </>
  );
}
