import { useMemo } from "react";
import { CircleMarker, MapContainer, Polyline, TileLayer, Tooltip } from "react-leaflet";
import { fmt } from "../api";
import { ViewButtons, arc } from "./FootprintMap";

const css = (v: string) => getComputedStyle(document.documentElement).getPropertyValue(v).trim() || "#888";
const short = (n: string) => (n ?? "").replace("Arventis ", "");

export type NetNode = { site_id: string; name: string; site_type: string; region: string; country: string;
  lat: number | null; lon: number | null; volume_bottles?: number; capacity_bottles?: number | null;
  utilisation?: number | null; lines?: number | null };
export type NetFlow = { category: string; liquid_type: string; distillery_id: string | null; site_id: string;
  dc_id: string | null; bottles: number; products: number };

const MAX_LINKS = 80;

/** Today's network, same conventions as the scenario map (FootprintMap): muted base map, circle area ∝ volume,
 *  curved flows with width ∝ bottles, DCs in ink, quick views. Bottling sites = blue, distilleries = copper
 *  (drawn on top: a distillery often sits next to a bottling site). */
export default function BaselineMap({ nodes, flows, flowType }: { nodes: NetNode[]; flows: NetFlow[]; flowType: string }) {
  const blue = css("--copper"), copper = css("--brand-3"), dc = css("--dc");
  const fBulk = css("--flow-bulk"), fFg = css("--flow-fg");
  const byId = useMemo(() => new Map(nodes.map((n) => [n.site_id, n])), [nodes]);
  const pos = (id: string | null) => {
    const n = id ? byId.get(id) : undefined;
    return n && n.lat != null && n.lon != null ? ([n.lat, n.lon] as [number, number]) : null;
  };
  const agg = (key: (f: NetFlow) => [string | null, string | null]) => {
    const m = new Map<string, { from: string; to: string; bottles: number }>();
    flows.forEach((f) => {
      const [a, b] = key(f);
      if (!a || !b) return;
      const k = `${a}>${b}`;
      const e = m.get(k) ?? { from: a, to: b, bottles: 0 };
      e.bottles += f.bottles;
      m.set(k, e);
    });
    return [...m.values()].filter((e) => pos(e.from) && pos(e.to)).sort((x, y) => y.bottles - x.bottles).slice(0, MAX_LINKS);
  };
  const bulk = useMemo(() => (flowType === "finished" ? [] : agg((f) => [f.distillery_id, f.site_id])), [flows, flowType, byId]);
  const fin = useMemo(() => (flowType === "bulk" ? [] : agg((f) => [f.site_id, f.dc_id])), [flows, flowType, byId]);
  const vol = useMemo(() => {
    const m = new Map<string, number>();
    flows.forEach((f) => m.set(f.site_id, (m.get(f.site_id) ?? 0) + f.bottles));
    return m;
  }, [flows]);
  const used = new Set<string>();
  flows.forEach((f) => { if (f.distillery_id) used.add(f.distillery_id); if (f.dc_id) used.add(f.dc_id); });
  const vmax = Math.max(1, ...vol.values());
  const lmax = Math.max(1, ...bulk.map((l) => l.bottles), ...fin.map((l) => l.bottles));
  const radius = (v: number) => 4 + 15 * Math.sqrt(v / vmax);
  const pts = nodes.filter((n) => n.lat != null).map((n) => [n.lat, n.lon] as [number, number]);
  const bounds: [[number, number], [number, number]] = pts.length
    ? [[Math.min(...pts.map((p) => p[0])), Math.min(...pts.map((p) => p[1]))], [Math.max(...pts.map((p) => p[0])), Math.max(...pts.map((p) => p[1]))]]
    : [[-40, -120], [65, 150]];
  const name = (id: string) => short(byId.get(id)?.name ?? id);
  const bottling = nodes.filter((n) => n.site_type === "bottling" && n.lat != null)
    .sort((a, b) => (vol.get(b.site_id) ?? 0) - (vol.get(a.site_id) ?? 0));
  const top = new Set(bottling.slice(0, 6).map((n) => n.site_id));

  return (
    <>
      <div className="map">
        <MapContainer bounds={bounds} boundsOptions={{ padding: [30, 30] }} minZoom={2} style={{ height: "100%", width: "100%" }}
          worldCopyJump scrollWheelZoom>
          <ViewButtons world={bounds} />
          <TileLayer attribution="&copy; OpenStreetMap contributors" url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png" />
          {bulk.map((l, i) => (
            <Polyline key={`b${i}`} positions={arc(pos(l.from)!, pos(l.to)!, 0.15)}
              pathOptions={{ color: fBulk, weight: 1 + 4.5 * (l.bottles / lmax), opacity: 0.6, dashArray: "6 6" }}>
              <Tooltip sticky>Bulk: {name(l.from)} → {name(l.to)}: {fmt.mbtl(l.bottles, 2)}</Tooltip>
            </Polyline>
          ))}
          {fin.map((l, i) => (
            <Polyline key={`f${i}`} positions={arc(pos(l.from)!, pos(l.to)!, 0.12)}
              pathOptions={{ color: fFg, weight: 1 + 4.5 * (l.bottles / lmax), opacity: 0.5 }}>
              <Tooltip sticky>Finished goods: {name(l.from)} → {name(l.to)}: {fmt.mbtl(l.bottles, 2)}</Tooltip>
            </Polyline>
          ))}
          {bottling.map((n) => {
            const v = vol.get(n.site_id) ?? 0;
            return (
              <CircleMarker key={n.site_id} center={[n.lat!, n.lon!]} radius={radius(v)}
                pathOptions={{ color: "#fffefb", weight: 2, fillColor: blue, fillOpacity: v > 0 ? 0.9 : 0.25 }}>
                {top.has(n.site_id) && v > 0
                  ? <Tooltip permanent direction="right" offset={[8, 0]} className="site-label">{short(n.name)}</Tooltip>
                  : <Tooltip>
                    <b>{n.name}</b> ({n.site_id})<br />
                    volume {fmt.mbtl(v)} (filtered) · {n.lines ?? "–"} lines · utilisation {fmt.pct(n.utilisation, 0)}
                  </Tooltip>}
              </CircleMarker>
            );
          })}
          {nodes.filter((n) => n.lat != null && n.site_type !== "bottling" && used.has(n.site_id)).map((n) => (
            <CircleMarker key={n.site_id} center={[n.lat!, n.lon!]} radius={n.site_type === "dc" ? 4 : 5}
              pathOptions={{ color: "#fffefb", weight: 1.5, fillColor: n.site_type === "dc" ? dc : copper, fillOpacity: 1 }}>
              <Tooltip>{n.name} ({n.site_id}) — {n.site_type === "dc" ? "distribution centre" : "distillery"}</Tooltip>
            </CircleMarker>
          ))}
        </MapContainer>
      </div>
      <div className="legend">
        <span><i style={{ background: blue }} />Bottling site (size = volume)</span>
        <span><i style={{ background: copper }} />Distillery</span>
        <span><i className="sq" style={{ background: dc }} />Distribution centre</span>
        {flowType !== "finished" && <span><i className="line" style={{ borderColor: fBulk }} />Bulk flow (width = bottles)</span>}
        {flowType !== "bulk" && <span><i className="line" style={{ borderColor: fFg, borderTopStyle: "solid" }} />Finished-goods flow</span>}
        <span>{bulk.length + fin.length} largest flows shown (max {MAX_LINKS} per type) · hover for details</span>
      </div>
    </>
  );
}
