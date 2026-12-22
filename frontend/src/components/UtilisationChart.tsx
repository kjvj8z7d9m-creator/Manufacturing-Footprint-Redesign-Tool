import { Bar, BarChart, CartesianGrid, Legend, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { fmt } from "../api";

const css = (v: string) => getComputedStyle(document.documentElement).getPropertyValue(v).trim() || "#888";

/** Line utilisation by site, today vs scenario (closed sites at 0 %, greenfields from 0 %). */
export default function UtilisationChart({ sites, cap }: { sites: any[]; cap?: number | null }) {
  const rows = sites
    .map((s) => ({ name: (s.name ?? s.site_id).replace("Arventis ", ""), today: (s.utilisation_before ?? 0) * 100,
      scenario: s.status === "CLOSED" ? 0 : (s.utilisation_after ?? 0) * 100 }))
    .sort((a, b) => b.scenario - a.scenario);
  const text = css("--text-2"), grid = css("--line");
  return (
    <div style={{ height: Math.max(320, rows.length * 22 + 60) }}>
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={rows} layout="vertical" margin={{ left: 10, right: 20 }} barGap={1}>
          <CartesianGrid horizontal={false} stroke={grid} />
          <XAxis type="number" domain={[0, 100]} unit="%" tick={{ fill: text, fontSize: 11 }} />
          <YAxis type="category" dataKey="name" width={110} tick={{ fill: text, fontSize: 11 }} interval={0} />
          <Tooltip formatter={(v: any) => fmt.pct(Number(v) / 100, 0)} />
          <Legend />
          {cap ? <ReferenceLine x={cap * 100} stroke={css("--ink")} strokeDasharray="4 4" label={{ value: "cap", fill: text, fontSize: 11, position: "top" }} /> : null}
          <Bar dataKey="today" name="Today" fill={css("--series-ref")} barSize={7} isAnimationActive={false} />
          <Bar dataKey="scenario" name="Scenario" fill={css("--copper")} barSize={7} isAnimationActive={false} />
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}
