import { Fragment, useMemo, useState } from "react";
import L from "leaflet";
import { CircleMarker, MapContainer, Marker, Polyline, TileLayer, Tooltip, useMap } from "react-leaflet";
import { fmt } from "../api";

const css = (v: string) => getComputedStyle(document.documentElement).getPropertyValue(v).trim() || "#888";

export type Role = "closure" | "receiving" | "losing" | "none";
export const ROLE_LABEL: Record<Role, string> = {
  closure: "Closed", receiving: "Receives volume", losing: "Gives volume", none: "Stable",
};

/** Role of a site in the scenario: closed, receiving (+5 %), losing (−5 %) or stable. */
export function siteRole(s: any): Role {
  if (s.status === "CLOSED") return "closure";   // a GREENFIELD site receives volume
  const b = s.volume_before ?? 0, a = s.volume_after ?? 0;
  if (a > b * 1.05 + 1) return "receiving";
  if (a < b * 0.95 - 1) return "losing";
  return "none";
}

/** Site → site transfers, product by product: the volume a product loses at some sites is spread over the
 *  sites where it gains, pro rata to the gains. Aggregated by pair of sites. */
export function siteTransfers(allocation: any[]) {
  const byProduct = new Map<string, any[]>();
  allocation.forEach((r) => byProduct.set(r.product_id, [...(byProduct.get(r.product_id) ?? []), r]));
  const pairs = new Map<string, { from: string; to: string; bottles: number; products: number }>();
  byProduct.forEach((rows) => {
    const losers = rows.filter((r) => r.change < -1), gainers = rows.filter((r) => r.change > 1);
    const gain = gainers.reduce((s, g) => s + g.change, 0);
    if (!gain) return;
    losers.forEach((l) => gainers.forEach((g) => {
      const k = `${l.site_id}>${g.site_id}`;
      const p = pairs.get(k) ?? { from: l.site_id, to: g.site_id, bottles: 0, products: 0 };
      p.bottles += -l.change * (g.change / gain);
      p.products += 1;
      pairs.set(k, p);
    }));
  });
  return [...pairs.values()].sort((a, b) => b.bottles - a.bottles);
}

export const VIEWS: Record<string, [[number, number], [number, number]] | null> = {
  World: null, Europe: [[36, -11], [62, 28]], Americas: [[-38, -125], [52, -60]], "Asia & Africa": [[-30, 20], [40, 125]],
};

export function ViewButtons({ world }: { world: [[number, number], [number, number]] }) {
  const map = useMap();
  return (
    <div className="map-views">
      {Object.entries(VIEWS).map(([name, b]) => (
        <button key={name} onClick={() => map.fitBounds(b ?? world, { padding: [30, 30] })}>{name}</button>
      ))}
    </div>
  );
}

/** Curved arc between two points (quadratic Bézier), so overlapping routes stay readable. */
export function arc(a: [number, number], b: [number, number], bend = 0.18): [number, number][] {
  const [x1, y1] = [a[1], a[0]], [x2, y2] = [b[1], b[0]];
  const mx = (x1 + x2) / 2, my = (y1 + y2) / 2, dx = x2 - x1, dy = y2 - y1;
  const cx = mx - dy * bend, cy = my + dx * bend;
  const pts: [number, number][] = [];
  for (let i = 0; i <= 24; i++) {
    const t = i / 24;
    const x = (1 - t) ** 2 * x1 + 2 * (1 - t) * t * cx + t * t * x2;
    const y = (1 - t) ** 2 * y1 + 2 * (1 - t) * t * cy + t * t * y2;
    pts.push([y, x]);
  }
  return pts;
}

/** Arrow head at the end of an arc, rotated along its last segment. */
function arrowIcon(pts: [number, number][], color: string, size: number) {
  const k = Math.round(pts.length * 0.72);
  const [a, b] = [pts[k - 2], pts[k + 1]];
  const deg = (Math.atan2(-(b[0] - a[0]), b[1] - a[1]) * 180) / Math.PI;
  return L.divIcon({
    className: "arrow-head", iconSize: [size, size], iconAnchor: [size / 2, size / 2],
    html: `<svg width="${size}" height="${size}" viewBox="0 0 10 10" style="transform:rotate(${deg}deg)"><path d="M1 1 L9 5 L1 9 z" fill="${color}"/></svg>`,
  });
}
const CROSS = L.divIcon({ className: "closure-cross", iconSize: [18, 18], iconAnchor: [9, 9], html: "✕" });

export default function FootprintMap({ sites, flows, allocation }: { sites: any[]; flows: any[]; allocation: any[] }) {
  const [layer, setLayer] = useState<"transfers" | "flows">("transfers");
  const color: Record<Role, string> = {
    closure: css("--role-closure"), receiving: css("--role-receiving"), losing: css("--role-losing"), none: css("--role-none"),
  };
  const dc = css("--dc"), ink = css("--ink");
  const pos = useMemo(() => new Map(sites.map((s) => [s.site_id, [s.lat, s.lon] as [number, number]])), [sites]);
  const transfers = useMemo(() => siteTransfers(allocation).filter((t) => pos.has(t.from) && pos.has(t.to)).slice(0, 45),
    [allocation, pos]);
  const topFlows = useMemo(() => [...flows].sort((a, b) => b.bottles - a.bottles).slice(0, 70), [flows]);
  const tmax = Math.max(1, ...transfers.map((t) => t.bottles)), fmax = Math.max(1, ...topFlows.map((f) => f.bottles));
  const vmax = Math.max(1, ...sites.map((s) => Math.max(s.volume_after ?? 0, s.volume_before ?? 0)));
  const radius = (v: number) => 4 + 15 * Math.sqrt((v ?? 0) / vmax);
  const dcs = new Map<string, any>();
  flows.forEach((f) => dcs.set(f.dc_id, { id: f.dc_id, name: f.dc_name, lat: f.dc_lat, lon: f.dc_lon }));
  const ranked = [...sites].sort((a, b) => (b.volume_after - b.volume_before) - (a.volume_after - a.volume_before));
  const labelled = new Set([...sites.filter((s) => siteRole(s) === "closure").map((s) => s.site_id),
    ...ranked.slice(0, 5).map((s) => s.site_id)]);
  const pts = sites.filter((s) => s.lat != null).map((s) => [s.lat, s.lon] as [number, number]);
  const bounds: [[number, number], [number, number]] = pts.length
    ? [[Math.min(...pts.map((p) => p[0])), Math.min(...pts.map((p) => p[1]))], [Math.max(...pts.map((p) => p[0])), Math.max(...pts.map((p) => p[1]))]]
    : [[-40, -120], [65, 150]];
  const nameOf = (id: string) => sites.find((s) => s.site_id === id)?.name?.replace("Arventis ", "") ?? id;

  return (
    <>
      <div className="row" style={{ marginBottom: 12 }}>
        <div className="segmented">
          <button className={layer === "transfers" ? "active" : ""} onClick={() => setLayer("transfers")}>Transfers between sites</button>
          <button className={layer === "flows" ? "active" : ""} onClick={() => setLayer("flows")}>Flows to distribution centres</button>
        </div>
        <span className="small muted">
          {layer === "transfers" ? `${transfers.length} largest site-to-site moves (bottling volume, product by product)`
            : `${topFlows.length} largest finished-goods flows`}
        </span>
      </div>
      <div className="map">
        <MapContainer bounds={bounds} boundsOptions={{ padding: [30, 30] }} minZoom={2} style={{ height: "100%", width: "100%" }}
          worldCopyJump scrollWheelZoom>
          <ViewButtons world={bounds} />
          <TileLayer attribution="&copy; OpenStreetMap contributors" url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png" />
          {layer === "transfers" && transfers.map((t, i) => {
            const pts = arc(pos.get(t.from)!, pos.get(t.to)!);
            const w = 1.4 + 4.5 * (t.bottles / tmax);
            const tip = <Tooltip sticky>{nameOf(t.from)} → {nameOf(t.to)}: {fmt.mbtl(t.bottles, 2)} ({t.products} product{t.products > 1 ? "s" : ""})</Tooltip>;
            return (
              <Fragment key={`t${i}`}>
                <Polyline positions={pts} pathOptions={{ color: ink, weight: w, opacity: 0.6, lineCap: "round" }}>{tip}</Polyline>
                <Marker position={pts[Math.round(pts.length * 0.72)]} icon={arrowIcon(pts, ink, 7 + 1.4 * w)} interactive={false} />
              </Fragment>
            );
          })}
          {layer === "flows" && topFlows.map((f, i) => (
            <Polyline key={`f${i}`} positions={arc([f.site_lat, f.site_lon], [f.dc_lat, f.dc_lon], 0.12)}
              pathOptions={{ color: css("--flow-fg"), weight: 1 + 4.5 * (f.bottles / fmax), opacity: 0.5 }}>
              <Tooltip sticky>{f.site_name} → {f.dc_name}: {fmt.mbtl(f.bottles, 2)} · {fmt.eur(f.fg_eur_per_bottle)} / btl</Tooltip>
            </Polyline>
          ))}
          {layer === "flows" && [...dcs.values()].map((d) => (
            <CircleMarker key={d.id} center={[d.lat, d.lon]} radius={4} pathOptions={{ color: dc, fillColor: dc, fillOpacity: 1, weight: 1 }}>
              <Tooltip>{d.name} — distribution centre</Tooltip>
            </CircleMarker>
          ))}
          {sites.filter((s) => s.lat != null).sort((a, b) => b.volume_before - a.volume_before).map((s) => {
            const role = siteRole(s);
            return (
              <CircleMarker key={s.site_id} center={[s.lat, s.lon]} radius={role === "closure" ? Math.max(8, radius(s.volume_before)) : radius(s.volume_after)}
                pathOptions={{ color: "#ffffff", weight: 2, fillColor: color[role], fillOpacity: 0.92 }}>
                {labelled.has(s.site_id) && (
                  <Tooltip permanent direction="right" offset={[8, 0]} className="site-label">
                    {role === "closure" ? "✕ " : ""}{s.name.replace("Arventis ", "")}
                  </Tooltip>
                )}
                {!labelled.has(s.site_id) && (
                  <Tooltip>
                    <b>{s.name}</b> ({s.site_id}) — {ROLE_LABEL[role]}<br />
                    volume {fmt.mbtl(s.volume_before)} → {fmt.mbtl(s.volume_after)} · utilisation {fmt.pct(s.utilisation_before, 0)} → {fmt.pct(s.utilisation_after, 0)}<br />
                    conversion {fmt.eur(s.conversion_eur_per_bottle_before)} → {fmt.eur(s.conversion_eur_per_bottle_after)} / btl
                  </Tooltip>
                )}
              </CircleMarker>
            );
          })}
          {sites.filter((s) => s.lat != null && siteRole(s) === "closure").map((s) => (
            <Marker key={`x${s.site_id}`} position={[s.lat, s.lon]} icon={CROSS} interactive={false} />
          ))}
        </MapContainer>
      </div>
      <div className="legend">
        {(["closure", "receiving", "losing", "none"] as Role[]).map((r) => (
          <span key={r}><i style={{ background: color[r] }} />{ROLE_LABEL[r]}</span>
        ))}
        {layer === "transfers"
          ? <span><i className="line" style={{ borderColor: ink, borderTopStyle: "solid" }} />➤ Transfer (width = bottles)</span>
          : <><span><i className="sq" style={{ background: dc }} />Distribution centre</span>
            <span><i className="line" style={{ borderColor: css("--flow-fg"), borderTopStyle: "solid" }} />Finished-goods flow (width = bottles)</span></>}
        <span>Circle size = volume after (before, for closed sites) · hover for details</span>
      </div>
    </>
  );
}
