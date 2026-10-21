import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { fmt } from "../api";

const css = (v: string) => getComputedStyle(document.documentElement).getPropertyValue(v).trim() || "#888";

/** Baseline vs scenario annual cost, lever by lever (M€). One axis, two series, legend + table elsewhere. */
export default function LeverChart({ rows }: { rows: any[] }) {
  const data = rows.filter((r) => r.lever !== "TOTAL").map((r) => ({
    label: r.label.replace(/ \(.*\)/, ""), baseline: r.baseline_eur / 1e6, scenario: r.scenario_eur / 1e6,
  }));
  const text = css("--text-2"), grid = css("--border");
  return (
    <ResponsiveContainer width="100%" height={340}>
      <BarChart data={data} layout="vertical" margin={{ left: 10, right: 20, top: 4, bottom: 4 }} barGap={2}>
        <CartesianGrid horizontal={false} stroke={grid} />
        <XAxis type="number" tick={{ fill: text, fontSize: 12 }} stroke={grid} unit=" M€" />
        <YAxis type="category" dataKey="label" width={210} tick={{ fill: text, fontSize: 12 }} stroke={grid} />
        <Tooltip formatter={(v: number) => fmt.meur(v * 1e6)} cursor={{ fill: grid, opacity: 0.3 }}
          contentStyle={{ background: css("--surface"), border: `1px solid ${grid}`, color: css("--text") }} />
        <Legend wrapperStyle={{ color: text, fontSize: 12 }} />
        <Bar dataKey="baseline" name="Baseline (today)" fill={css("--series-ref")} radius={[0, 4, 4, 0]} />
        <Bar dataKey="scenario" name="Scenario" fill={css("--series-1")} radius={[0, 4, 4, 0]} />
      </BarChart>
    </ResponsiveContainer>
  );
}
