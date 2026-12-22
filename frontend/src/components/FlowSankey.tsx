import { ResponsiveContainer, Sankey, Tooltip } from "recharts";
import { fmt } from "../api";

const css = (v: string) => getComputedStyle(document.documentElement).getPropertyValue(v).trim() || "#888";
const short = (n: string) => (n ?? "").replace("Arventis ", "");

type SNode = { id: string; name: string; layer: "distillery" | "bottling" | "dc"; site_id: string | null };
type SLink = { source: string; target: string; value: number; flow_type: string };

/** Distillery → bottling site → DC (or DC region). Volumes come from the API (/baseline/sankey), which
 *  reconciles each layer with the baseline volume; colours follow the map (copper / blue / ink). */
export default function FlowSankey({ nodes, links }: { nodes: SNode[]; links: SLink[] }) {
  const color = { distillery: css("--brand-3"), bottling: css("--copper"), dc: css("--dc") };
  const text = css("--text"), line = css("--line-strong");
  if (!links.length) return <p className="muted">No flow for this filter.</p>;
  const index = new Map(nodes.map((n, i) => [n.id, i]));
  const data = {
    nodes: nodes.map((n) => ({ name: short(n.name), layer: n.layer })),
    links: links.map((l) => ({ source: index.get(l.source)!, target: index.get(l.target)!, value: l.value, flow_type: l.flow_type })),
  };
  const perLayer = Math.max(...(["distillery", "bottling", "dc"] as const).map((k) => nodes.filter((n) => n.layer === k).length));
  const height = Math.max(360, Math.min(560, perLayer * 16));

  const Node = (p: any) => {
    const { x, y, width, height: h, payload } = p;
    const layer = payload.layer as keyof typeof color;
    const right = layer === "dc";
    return (
      <g>
        <rect x={x} y={y} width={width} height={Math.max(1, h)} rx={2} fill={color[layer]} />
        {h > 6 && (
          <text x={right ? x - 6 : x + width + 6} y={y + h / 2} dy="0.35em" textAnchor={right ? "end" : "start"}
            fontSize={11} fill={text}>{payload.name}</text>
        )}
      </g>
    );
  };
  const Link = (p: any) => {
    const { sourceX, targetX, sourceY, targetY, sourceControlX, targetControlX, linkWidth, payload } = p;
    const c = payload.flow_type === "bulk" ? css("--flow-bulk") : css("--flow-fg");
    return (
      <path d={`M${sourceX},${sourceY}C${sourceControlX},${sourceY} ${targetControlX},${targetY} ${targetX},${targetY}`}
        fill="none" stroke={c} strokeOpacity={0.28} strokeWidth={Math.max(1, linkWidth)} />
    );
  };
  return (
    <>
      <div style={{ height }}>
        <ResponsiveContainer width="100%" height="100%">
          <Sankey data={data} node={<Node />} link={<Link />} nodePadding={6} nodeWidth={10} iterations={48}
            margin={{ top: 10, right: 150, bottom: 10, left: 10 }} sort={false}>
            <Tooltip content={({ payload }: any) => {
              const d = payload?.[0]?.payload?.payload;
              if (!d) return null;
              const label = d.source && d.target ? `${d.source.name} → ${d.target.name}` : d.name;
              return <div className="panel" style={{ padding: "8px 12px", margin: 0, borderColor: line }}>{label}: <b>{fmt.mbtl(d.value, 2)}</b></div>;
            }} />
          </Sankey>
        </ResponsiveContainer>
      </div>
      <div className="legend">
        <span><i className="sq" style={{ background: color.distillery }} />Distillery</span>
        <span><i className="sq" style={{ background: color.bottling }} />Bottling site</span>
        <span><i className="sq" style={{ background: color.dc }} />Distribution centre</span>
        <span><i className="line" style={{ borderColor: css("--flow-bulk"), borderTopStyle: "solid" }} />Bulk flow</span>
        <span><i className="line" style={{ borderColor: css("--flow-fg"), borderTopStyle: "solid" }} />Finished-goods flow</span>
        <span>Band width = bottles a year · hover for values · the table below gives the same flows by site</span>
      </div>
    </>
  );
}
