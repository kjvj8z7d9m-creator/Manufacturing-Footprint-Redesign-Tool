import { CircleMarker, MapContainer, Polyline, TileLayer, Tooltip } from "react-leaflet";
import { fmt } from "../api";

const css = (v: string) => getComputedStyle(document.documentElement).getPropertyValue(v).trim() || "#888";

/** Sites (open / closed, sized by volume after), DCs, and the largest site → DC flows. */
export default function FootprintMap({ sites, flows, maxFlows = 80 }: { sites: any[]; flows: any[]; maxFlows?: number }) {
  const open = css("--series-1"), closed = css("--critical"), dc = css("--dc");
  const vmax = Math.max(1, ...sites.map((s) => s.volume_after ?? 0), ...sites.map((s) => s.volume_before ?? 0));
  const top = [...flows].sort((a, b) => b.bottles - a.bottles).slice(0, maxFlows);
  const fmax = Math.max(1, ...top.map((f) => f.bottles));
  const dcs = new Map<string, any>();
  flows.forEach((f) => dcs.set(f.dc_id, { id: f.dc_id, name: f.dc_name, lat: f.dc_lat, lon: f.dc_lon }));
  const radius = (v: number) => 4 + 16 * Math.sqrt((v ?? 0) / vmax);
  return (
    <>
      <div className="map">
        <MapContainer center={[30, 5]} zoom={2} minZoom={2} style={{ height: "100%", width: "100%" }} worldCopyJump>
          <TileLayer attribution='&copy; OpenStreetMap contributors' url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png" />
          {top.map((f, i) => (
            <Polyline key={i} positions={[[f.site_lat, f.site_lon], [f.dc_lat, f.dc_lon]]}
              pathOptions={{ color: open, weight: 1 + 5 * (f.bottles / fmax), opacity: 0.45 }}>
              <Tooltip sticky>{f.site_name} → {f.dc_name}: {fmt.mbtl(f.bottles, 2)} · {fmt.eur(f.fg_eur_per_bottle)} / btl</Tooltip>
            </Polyline>
          ))}
          {[...dcs.values()].map((d) => (
            <CircleMarker key={d.id} center={[d.lat, d.lon]} radius={4}
              pathOptions={{ color: dc, fillColor: dc, fillOpacity: 1, weight: 2 }}>
              <Tooltip>{d.name} (distribution centre)</Tooltip>
            </CircleMarker>
          ))}
          {sites.filter((s) => s.lat != null).map((s) => {
            const isOpen = s.status === "open";
            return (
              <CircleMarker key={s.site_id} center={[s.lat, s.lon]} radius={radius(isOpen ? s.volume_after : s.volume_before)}
                pathOptions={{ color: "#fff", weight: 2, fillColor: isOpen ? open : closed, fillOpacity: isOpen ? 0.85 : 0.6,
                  dashArray: isOpen ? undefined : "3 3" }}>
                <Tooltip>
                  <b>{s.name}</b> ({s.site_id}) — {isOpen ? "open" : "✕ CLOSED"}<br />
                  volume {fmt.mbtl(s.volume_before)} → {fmt.mbtl(s.volume_after)}<br />
                  utilisation {fmt.pct(s.utilisation_before, 0)} → {fmt.pct(s.utilisation_after, 0)}<br />
                  conversion cost {fmt.eur(s.conversion_eur_per_bottle_before)} → {fmt.eur(s.conversion_eur_per_bottle_after)} / btl
                </Tooltip>
              </CircleMarker>
            );
          })}
        </MapContainer>
      </div>
      <div className="legend">
        <span><i style={{ background: open }} />Site open (size = volume after)</span>
        <span><i style={{ background: closed }} />✕ Site closed (size = volume before)</span>
        <span><i className="sq" style={{ background: dc }} />Distribution centre</span>
        <span><i className="line" style={{ background: open }} />Finished-goods flow (width = bottles; top {top.length})</span>
      </div>
    </>
  );
}
