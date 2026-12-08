// Command center (Stage 41): one read-only planning picture per area. Safe places (Stage 34),
// gaps, walking routes per hazard profile (Stage 35), glacial lakes and a burst's what-if corridor
// (Stage 32b), the phones' route pack and the live ensemble (Stage 33). Everything is TEST; there
// are no actions here: alerts are approved only in the operator console (password + 2FA).
import { useEffect, useRef, useState } from "react";
import maplibregl from "maplibre-gl";
import { T, LANGS, fill } from "./words.js";
import { EMPTY, baseMap, getJson, people, when } from "./common.jsx";

const INK = "#0e1f2e";
const SAFE = "#2e7d4f";
const HOSP = "#1f5fa8";
const UNSAFE = "#9aa5ad";
const GAP = "#7b3fa0";
const LAKE = "#1aa3c4";
const LEAST = "#c77700";
const ROUTE_COLOR = ["match", ["get", "kind"], "shelter", SAFE, "hospital", HOSP, LEAST];
const STEPS = [
  [1, "#b71c1c"],
  [3, "#ef6c00"],
  [6, "#f2b600"],
];

const pct = (x) => (x == null ? "—" : `${Math.round(x * 100)}%`);
const mb = (b) => (b == null ? "—" : b >= 1e6 ? `${(b / 1e6).toFixed(1)} MB` : `${Math.round(b / 1e3)} KB`);

function Tile({ label, value, note }) {
  return (
    <div className="cmd-tile">
      <span className="cmd-value">{value}</span>
      <span className="cmd-label">{label}</span>
      {note && <span className="muted small">{note}</span>}
    </div>
  );
}

export default function CommandPage({ name, pack, lang, setLang, areaBar }) {
  const t = T[lang];
  const c = { ...T.en.cmd, ...(t.cmd || {}) };
  const words = useRef(c);
  words.current = c;
  const mapBox = useRef(null);
  const [ready, setReady] = useState(null);
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [lakes, setLakes] = useState([]);
  const [lake, setLake] = useState(null);
  const [cell, setCell] = useState(null);
  const [routes, setRoutes] = useState(null);
  const [profile, setProfile] = useState("none");
  const [show, setShow] = useState({ safe: true, unsafe: false, gaps: true, lakes: true, routes: true });
  const title = t.areaTitle[name] || pack?.title || name;

  useEffect(() => {
    document.title = `HazardLens: ${c.view} · ${title}`;
  }, [title, c.view]);

  useEffect(() => {
    getJson(`/v1/regions/${name}/command`)
      .then((d) => {
        setData(d);
        setError("");
      })
      .catch((e) => setError(e.message));
    getJson(`/v1/regions/${name}/lakes`)
      .then((l) => setLakes(l.lakes))
      .catch(() => setLakes([]));
  }, [name]);

  // The map, once.
  useEffect(() => {
    const m = baseMap(mapBox.current, { center: [80, 22], zoom: 4 });
    const popup = new maplibregl.Popup({ closeButton: false, maxWidth: "280px" });
    m.on("load", () => {
      for (const s of ["outline", "places", "gaps", "lakes", "corridor", "routes"]) m.addSource(s, { type: "geojson", data: EMPTY });
      m.addLayer({
        id: "corridor",
        type: "fill",
        source: "corridor",
        paint: {
          "fill-color": ["step", ["get", "fast_h"], STEPS[0][1], STEPS[0][0], STEPS[1][1], STEPS[1][0], STEPS[2][1], STEPS[2][0], "#7f9fb3"],
          "fill-opacity": 0.55,
        },
      });
      m.addLayer({ id: "district-line", type: "line", source: "outline", paint: { "line-color": INK, "line-width": 1.4, "line-opacity": 0.6 } });
      m.addLayer({
        id: "gaps",
        type: "circle",
        source: "gaps",
        paint: {
          "circle-radius": ["interpolate", ["linear"], ["sqrt", ["get", "people"]], 0, 2, 100, 9],
          "circle-color": GAP,
          "circle-opacity": 0.35,
        },
      });
      m.addLayer({ id: "routes", type: "line", source: "routes", paint: { "line-color": ROUTE_COLOR, "line-width": 4, "line-opacity": 0.85 } });
      m.addLayer({
        id: "unsafe",
        type: "circle",
        source: "places",
        filter: ["!", ["get", "safe"]],
        paint: { "circle-radius": 3, "circle-color": UNSAFE, "circle-stroke-color": "#ffffff", "circle-stroke-width": 0.5 },
      });
      m.addLayer({
        id: "safe",
        type: "circle",
        source: "places",
        filter: ["get", "safe"],
        paint: {
          "circle-radius": ["interpolate", ["linear"], ["zoom"], 8, 3, 14, 7],
          "circle-color": ["case", ["get", "shelter"], SAFE, HOSP],
          "circle-stroke-color": "#ffffff",
          "circle-stroke-width": 1,
        },
      });
      m.addLayer({
        id: "lakes",
        type: "circle",
        source: "lakes",
        paint: { "circle-radius": 6, "circle-color": LAKE, "circle-stroke-color": INK, "circle-stroke-width": 1.2 },
      });
      const tip = (e, lines) => {
        const box = document.createElement("div");
        lines.forEach((l, i) => {
          if (i) box.append(document.createElement("br"));
          const el = document.createElement(i ? "span" : "strong");
          el.textContent = l;
          box.append(el);
        });
        popup.setLngLat(e.lngLat).setDOMContent(box).addTo(m);
      };
      for (const id of ["safe", "unsafe"]) {
        m.on("click", id, (e) => {
          const p = e.features[0].properties;
          const w = words.current;
          const reasons = JSON.parse(p.reasons || "[]");
          tip(e, [p.name && p.name !== "null" ? p.name : w.noName, p.category, p.capacity && p.capacity !== "null" ? `${w.capacity}: ${p.capacity}` : "", ...reasons].filter(Boolean));
        });
      }
      m.on("click", "lakes", (e) => {
        e.originalEvent.cancelBubble = true;
        setLake(e.features[0].properties.gl_id);
      });
      m.on("click", (e) => {
        if (e.originalEvent.cancelBubble || m.queryRenderedFeatures(e.point, { layers: ["safe", "unsafe", "lakes"] }).length) return;
        getJson(`/v1/regions/${name}/cell?lat=${e.lngLat.lat}&lon=${e.lngLat.lng}`)
          .then((r) => setCell(r.cell_id))
          .catch(() => {});
      });
      for (const id of ["safe", "unsafe", "lakes"]) {
        m.on("mouseenter", id, () => (m.getCanvas().style.cursor = "pointer"));
        m.on("mouseleave", id, () => (m.getCanvas().style.cursor = ""));
      }
      setReady(m);
    });
    return () => m.remove();
  }, [name]);

  useEffect(() => {
    if (!ready) return;
    getJson(`/v1/regions/${name}/outline`).then((o) => ready.getSource("outline").setData(o)).catch(() => {});
    getJson(`/v1/regions/${name}/safe-places?limit=20000`)
      .then((r) =>
        ready.getSource("places").setData({
          type: "FeatureCollection",
          features: r.places.map((p) => ({ type: "Feature", geometry: { type: "Point", coordinates: [p.lon, p.lat] }, properties: { ...p, reasons: JSON.stringify(p.reasons) } })),
        }),
      )
      .catch(() => {});
    getJson(`/v1/regions/${name}/safe-places/gaps`)
      .then((g) =>
        ready.getSource("gaps").setData({
          type: "FeatureCollection",
          features: g.gaps.map((x) => ({ type: "Feature", geometry: { type: "Point", coordinates: [x.lon, x.lat] }, properties: x })),
        }),
      )
      .catch(() => {});
    if (pack?.bbox) {
      const [a, b, cc, d] = pack.bbox;
      ready.fitBounds([[a, b], [cc, d]], { padding: 10, duration: 0 });
    }
  }, [ready, name, pack]);

  useEffect(() => {
    if (!ready) return;
    ready.getSource("lakes").setData({
      type: "FeatureCollection",
      features: lakes.filter((l) => l.lat != null).map((l) => ({ type: "Feature", geometry: { type: "Point", coordinates: [l.lon, l.lat] }, properties: l })),
    });
  }, [ready, lakes]);

  useEffect(() => {
    if (!ready) return;
    for (const [id, on] of Object.entries(show)) {
      for (const layer of id === "lakes" ? ["lakes", "corridor"] : [id]) {
        if (ready.getLayer(layer)) ready.setLayoutProperty(layer, "visibility", on ? "visible" : "none");
      }
    }
  }, [ready, show]);

  useEffect(() => {
    if (!ready) return;
    ready.getSource("corridor").setData(EMPTY);
    if (!lake) return;
    getJson(`/v1/regions/${name}/lakes/${lake}/countdown`)
      .then((r) => ready.getSource("corridor").setData(r))
      .catch(() => {});
  }, [ready, lake, name]);

  useEffect(() => {
    if (!ready) return;
    ready.getSource("routes").setData(EMPTY);
    setRoutes(null);
    if (!cell) return;
    getJson(`/v1/regions/${name}/cells/${cell}/routes?profile=${profile}`)
      .then((r) => {
        setRoutes(r.features);
        ready.getSource("routes").setData(r);
      })
      .catch(() => setRoutes([]));
  }, [ready, cell, profile, name]);

  const profiles = data?.walks ? Object.keys(data.walks).sort((a, b) => (a === "none" ? -1 : b === "none" ? 1 : a.localeCompare(b))) : ["none"];
  const sp = data?.safe_places;
  const lakeRow = lakes.find((l) => l.gl_id === lake);

  return (
    <div className="page" lang={lang}>
      <header className="top">
        <a className="wordmark" href="/" aria-label="HazardLens">
          Hazard<span>Lens</span>
        </a>
        <p className="top-place">{title}</p>
        <div className="langs" role="group" aria-label="Language">
          {LANGS.map((l) => (
            <button key={l.code} type="button" lang={l.code} aria-pressed={l.code === lang} onClick={() => setLang(l.code)}>
              {l.label}
            </button>
          ))}
        </div>
      </header>
      {areaBar}

      <section className="signal signal-none" role="status">
        <div className="signal-inner">
          <div className="signal-main">
            <div className="signal-tags">
              <span className="tag-test">{c.tag}</span>
            </div>
            <h1 className="signal-head">{fill(c.head, { title: t.areaShort[name] || title })}</h1>
            <p className="signal-sub">{c.sub}</p>
            {error && <p className="error">{fill(t.error, { msg: error })}</p>}
          </div>
        </div>
      </section>

      {!data && !error && <p className="muted cmd-loading">{c.loading}</p>}
      {data && (
        <div className="cmd-tiles" lang={lang}>
          <Tile label={c.people} value={people(data.people)} />
          {sp && <Tile label={c.safeShelters} value={sp.safe.toLocaleString("en-IN")} note={fill(c.ofCandidates, { n: sp.safe, all: sp.candidates })} />}
          {sp && <Tile label={c.capacity} value={people(sp.capacity)} note={c.capacityNote} />}
          {data.gaps && <Tile label={c.gaps} value={people(data.gaps.people)} note={pct(data.people ? data.gaps.people / data.people : null)} />}
          {sp && <Tile label={c.hospitals} value={`${sp.safe_hospitals} / ${sp.hospitals}`} />}
        </div>
      )}

      <main className="main">
        <div className="map-col">
          <div className="map-frame">
            <div ref={mapBox} className="map" role="region" aria-label={c.mapHint} />
            <div className="map-key cmd-layers" role="group" aria-label={c.layers}>
              {Object.keys(show).map((k) => (
                <label key={k}>
                  <input type="checkbox" checked={show[k]} onChange={() => setShow({ ...show, [k]: !show[k] })} />
                  <i style={{ background: { safe: SAFE, unsafe: UNSAFE, gaps: GAP, lakes: LAKE, routes: LEAST }[k] }} />
                  {c.layer[k]}
                </label>
              ))}
            </div>
          </div>
          <p className="muted small map-hint">{c.mapHint}</p>
          <div className="cmd-profiles" role="group" aria-label={c.walkHead}>
            {profiles.map((p) => (
              <button key={p} type="button" aria-pressed={p === profile} onClick={() => setProfile(p)}>
                {c.profile[p] || p}
              </button>
            ))}
          </div>
          {cell && (
            <section className="block" lang={lang}>
              <h2>{fill(c.routesHead, { cell })}</h2>
              {routes && !routes.length && <p className="muted">{c.noRoutes}</p>}
              <ul className="cmd-routes">
                {(routes || []).map((f) => {
                  const p = f.properties;
                  return (
                    <li key={`${p.profile}-${p.kind}`} className={`route-${p.kind}`}>
                      <strong>{c.route[p.kind]}</strong>: {p.name || c.noName}
                      <br />
                      {fill(c.minutes, { m: Math.round(p.walk_min), km: p.road_km.toFixed(1) })}
                      {p.flagged_m > 0 && <span className="cmd-warn"> · {fill(c.flagged, { m: Math.round(p.flagged_m) })}</span>}
                    </li>
                  );
                })}
              </ul>
            </section>
          )}
        </div>

        <div className="side">
          {data?.walks && (
            <section className="block" lang={lang}>
              <h2>{c.walkHead}</h2>
              <table className="cmd-table">
                <thead>
                  <tr>
                    <th />
                    <th>{c.within30}</th>
                    <th>{c.within60}</th>
                    <th>{c.within60any}</th>
                    <th>{c.crossing}</th>
                  </tr>
                </thead>
                <tbody>
                  {profiles.map((p) => (
                    <tr key={p}>
                      <th>{c.profile[p] || p}</th>
                      <td>{pct(data.walks[p].within_30_min)}</td>
                      <td>{pct(data.walks[p].within_60_min)}</td>
                      <td>{pct(data.walks[p].within_60_min_any)}</td>
                      <td>{pct(data.walks[p].crossing_flagged_road)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </section>
          )}
          {data?.busiest_shelters?.length > 0 && (
            <section className="block" lang={lang}>
              <h2>{c.busyHead}</h2>
              <table className="cmd-table">
                <thead>
                  <tr>
                    {c.busyCols.map((h) => (
                      <th key={h}>{h}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {data.busiest_shelters.map((b) => (
                    <tr key={b.place_id}>
                      <td>{b.name || c.noName}</td>
                      <td>{people(b.people_nearest)}</td>
                      <td>
                        {b.capacity ?? "—"}
                        {b.over_capacity > 1 && <span className="cmd-warn"> ({fill(c.overCap, { x: b.over_capacity })})</span>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </section>
          )}
          {lakes.length > 0 && (
            <section className="block" lang={lang}>
              <h2>{c.lakesHead}</h2>
              <p className="muted small">{c.lakeHint}</p>
              <table className="cmd-table">
                <thead>
                  <tr>
                    {c.lakesCols.map((h) => (
                      <th key={h}>{h}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {[...lakes]
                    .sort((a, b) => b.people_3h - a.people_3h)
                    .slice(0, 8)
                    .map((l) => (
                      <tr key={l.gl_id} className={l.gl_id === lake ? "current" : ""}>
                        <td>
                          <button type="button" className="linkish" onClick={() => setLake(l.gl_id === lake ? null : l.gl_id)}>
                            {l.gl_id}
                          </button>
                        </td>
                        <td>{l.area_km2}</td>
                        <td>{people(l.people_1h)}</td>
                        <td>{people(l.people_3h)}</td>
                      </tr>
                    ))}
                </tbody>
              </table>
              {lakeRow && (
                <p className="small">
                  <span className="tag-test">TEST</span> {fill(c.lakePicked, { id: lakeRow.gl_id, km: lakeRow.path_km, p1: people(lakeRow.people_1h), p3: people(lakeRow.people_3h) })}
                </p>
              )}
              <div className="cmd-steps" aria-hidden="true">
                {STEPS.map(([h, col]) => (
                  <span key={h}>
                    <i style={{ background: col }} />≤ {h} h
                  </span>
                ))}
              </div>
            </section>
          )}
          {data && (
            <section className="block" lang={lang}>
              <h2>{c.packHead}</h2>
              <p>
                {data.route_pack
                  ? fill(c.packLine, { seq: data.route_pack.sequence, size: mb(data.route_pack.bytes), date: when(data.route_pack.expires_at, lang, false) })
                  : c.noPack}
              </p>
              <h2>{c.ensHead}</h2>
              <p>{data.ensemble?.last_run ? fill(c.ensLine, { date: when(data.ensemble.last_run, lang), n: data.ensemble.models }) : c.ensNone}</p>
            </section>
          )}
        </div>
      </main>

      <footer className="foot" lang={lang}>
        <p>
          <strong>{pack?.country === "NPL" ? t.emergencyNepal : t.emergencyIndia}</strong>
        </p>
        <p className="muted small">{data?.note}</p>
      </footer>
    </div>
  );
}
