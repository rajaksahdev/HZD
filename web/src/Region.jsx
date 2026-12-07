// An area without a live forecast yet (Uttarakhand, Himachal, Sikkim, Wayanad): its districts,
// its labelled disaster days, and what the Stage 29 time machine issued on the morning of each.
// Everything here is a TEST replay (GET /v1/regions/{name}/events and /replay).
import { useEffect, useMemo, useRef, useState } from "react";
import maplibregl from "maplibre-gl";
import { T, LANGS, fill } from "./words.js";
import { COLOR, EMPTY, LEVELS, Level, NO_DATA, RANK, baseMap, getJson, people, when } from "./common.jsx";

const EVENT_INK = "#0e1f2e";
const keyOf = (d) => `${d.day}|${d.hazard || d.kinds[0]}`;

function boundsOf(points) {
  if (!points?.length) return null;
  const b = new maplibregl.LngLatBounds(points[0], points[0]);
  points.forEach((p) => b.extend(p));
  return b;
}

function DayButton({ d, current, onPick, lang, t }) {
  const level = d.replay?.max_level;
  return (
    <li>
      <button type="button" className={`day${current ? " current" : ""}`} aria-current={current ? "true" : undefined} onClick={() => onPick(d)}>
        <span className="day-date">{when(d.day, lang, false)}</span>
        <span className="day-what">
          {d.kinds.map((k) => t.kind[k] || k).join(", ")}
          {d.titles[0] ? ` · ${d.titles[0]}` : ""}
        </span>
        {level ? <Level level={level} t={t} /> : <span className="muted small">{t.whyNot[d.why_not]}</span>}
      </button>
    </li>
  );
}

function DayCard({ d, replay, lang, t }) {
  if (!d) return null;
  const s = replay?.summary;
  const level = d.replay?.max_level;
  const reached = level && RANK[level] >= RANK.orange;
  return (
    <section className={`block day-card rail-${level || "none"}`} lang={lang}>
      <p className="muted small">{t.pickedDay}</p>
      <h2>{when(d.day, lang, false)}</h2>
      <p className="day-kinds">
        {d.kinds.map((k) => (
          <span key={k} className="chip">
            {t.kind[k] || k}
          </span>
        ))}
        <span className="muted small">{fill(d.events === 1 ? t.reports1 : t.reportsN, { n: d.events })}</span>
      </p>
      <ul className="titles">
        {d.titles.map((x) => (
          <li key={x}>{x}</li>
        ))}
      </ul>
      {!d.replay ? (
        <p className="old-day">{fill(t.notReplayedWhy, { why: t.whyNot[d.why_not] })}</p>
      ) : (
        <>
          <p className={reached ? "verdict caught" : "verdict missed"}>
            {fill(reached ? t.caught : t.missed, { level: t.level[level] })}
          </p>
          <dl className="ward-facts">
            <dt>{t.onEventCells}</dt>
            <dd>
              <Level level={level} t={t} /> {fill(t.ofCells, { n: d.replay.cells_orange, m: d.replay.event_cells })}
            </dd>
            <dt>{t.orangeCells}</dt>
            <dd>
              {d.replay.pack_orange.toLocaleString("en-IN")} / {(s?.cells ?? 0).toLocaleString("en-IN")}
            </dd>
            {s && (
              <>
                <dt>{t.peopleOrange}</dt>
                <dd>{people(s.people_orange)}</dd>
                <dt>{t.topRain[s.rain_kind]}</dt>
                <dd>{s.top_rain_mm == null ? t.underYellow : `${s.top_rain_mm} mm`}</dd>
              </>
            )}
            <dt>{t.rainUsed}</dt>
            <dd>{t.modeName[d.replay.mode]}</dd>
          </dl>
          {s && (
            <div className="level-bar" aria-label={t.cellsByLevel}>
              {[...LEVELS].reverse().map((l) =>
                s.counts[l] ? (
                  <span key={l} style={{ flex: s.counts[l], background: COLOR[l] }} title={`${t.level[l]}: ${s.counts[l]}`} />
                ) : null,
              )}
            </div>
          )}
        </>
      )}
      {d.sources.length > 0 && (
        <p className="small">
          {t.sourcesLabel}:{" "}
          {d.sources.map((u, i) => (
            <span key={u}>
              {i > 0 && ", "}
              <a href={u} target="_blank" rel="noreferrer">
                {new URL(u).hostname.replace(/^www\./, "")}
              </a>
            </span>
          ))}
        </p>
      )}
    </section>
  );
}

export default function RegionPage({ name, pack, lang, setLang, areaBar }) {
  const t = T[lang];
  const mapBox = useRef(null);
  const [ready, setReady] = useState(null);
  const [events, setEvents] = useState(null);
  const [error, setError] = useState("");
  const [pick, setPick] = useState(() => new URLSearchParams(location.search).get("day") || "");
  const [replay, setReplay] = useState(null);
  const picked = useRef(false); // the reader picked a day (then the map moves to it)
  const title = t.areaTitle[name] || pack?.title || name;
  const words = useRef(t);
  words.current = t;

  useEffect(() => {
    document.title = `HazardLens: ${title}`;
  }, [title]);

  useEffect(() => {
    getJson(`/v1/regions/${name}/events`)
      .then((e) => {
        setEvents(e);
        setError("");
      })
      .catch((err) => setError(err.message));
  }, [name]);

  const replayed = useMemo(() => (events?.days || []).filter((d) => d.replay), [events]);
  const skipped = useMemo(() => (events?.days || []).filter((d) => !d.replay), [events]);
  const day = useMemo(() => {
    const all = events?.days || [];
    const asked = all.find((d) => keyOf(d) === pick || d.day === pick);
    if (asked) return asked;
    // First visit: the replayed day with the highest level, the newest among equals.
    return [...replayed].sort((a, b) => RANK[b.replay.max_level] - RANK[a.replay.max_level] || b.day.localeCompare(a.day))[0] || all[0];
  }, [events, pick, replayed]);

  useEffect(() => {
    if (!day) return;
    const url = new URL(location.href);
    url.searchParams.set("day", day.day);
    history.replaceState(null, "", url);
  }, [day]);

  // The map, once.
  useEffect(() => {
    const m = baseMap(mapBox.current, { center: [80, 22], zoom: 4 });
    const popup = new maplibregl.Popup({ closeButton: false, maxWidth: "260px" });
    m.on("load", () => {
      m.addSource("outline", { type: "geojson", data: EMPTY });
      m.addSource("cells", { type: "geojson", data: EMPTY });
      m.addSource("events", { type: "geojson", data: EMPTY });
      m.addLayer({
        id: "cell-fill",
        type: "fill",
        source: "cells",
        paint: {
          "fill-color": ["match", ["get", "severity"], ...LEVELS.flatMap((l) => [l, COLOR[l]]), NO_DATA],
          "fill-opacity": 0.6,
        },
      });
      m.addLayer({ id: "cell-line", type: "line", source: "cells", minzoom: 10, paint: { "line-color": "#ffffff", "line-width": 0.5 } });
      m.addLayer({ id: "district-line", type: "line", source: "outline", paint: { "line-color": EVENT_INK, "line-width": 1.6, "line-opacity": 0.7 } });
      m.addLayer({
        id: "district-label",
        type: "symbol",
        source: "outline",
        layout: { "text-field": ["get", "name"], "text-font": ["Open Sans Semibold"], "text-size": 12 },
        paint: { "text-color": EVENT_INK, "text-halo-color": "#ffffff", "text-halo-width": 1.6 },
      });
      m.addLayer({
        id: "event-dot",
        type: "circle",
        source: "events",
        paint: {
          "circle-radius": ["interpolate", ["linear"], ["zoom"], 7, 3, 13, 6],
          "circle-color": EVENT_INK,
          "circle-opacity": 0.55,
          "circle-stroke-color": "#ffffff",
          "circle-stroke-width": 1,
        },
      });
      m.addLayer({
        id: "event-now",
        type: "circle",
        source: "events",
        filter: ["==", ["get", "day"], ""],
        paint: {
          "circle-radius": ["interpolate", ["linear"], ["zoom"], 7, 7, 13, 11],
          "circle-color": "#ffffff",
          "circle-stroke-color": EVENT_INK,
          "circle-stroke-width": 3,
        },
      });
      m.on("click", "cell-fill", (e) => {
        const p = e.features[0].properties;
        const box = document.createElement("div");
        const head = document.createElement("strong");
        head.textContent = words.current.level[p.severity] || p.severity;
        box.append(head);
        if (p.rain_mm != null && p.rain_mm !== "null") box.append(document.createTextNode(` · ${p.rain_mm} mm`));
        popup.setLngLat(e.lngLat).setDOMContent(box).addTo(m);
      });
      m.on("click", "event-dot", (e) => {
        const p = e.features[0].properties;
        const box = document.createElement("div");
        const head = document.createElement("strong");
        head.textContent = p.day || "";
        box.append(head, document.createElement("br"), document.createTextNode(p.title || p.hazard));
        popup.setLngLat(e.lngLat).setDOMContent(box).addTo(m);
      });
      for (const id of ["cell-fill", "event-dot"]) {
        m.on("mouseenter", id, () => (m.getCanvas().style.cursor = "pointer"));
        m.on("mouseleave", id, () => (m.getCanvas().style.cursor = ""));
      }
      setReady(m);
    });
    return () => m.remove();
  }, []);

  useEffect(() => {
    if (!ready) return;
    getJson(`/v1/regions/${name}/outline`)
      .then((o) => ready.getSource("outline").setData(o))
      .catch(() => {});
  }, [ready, name]);

  useEffect(() => {
    if (ready && pack?.bbox && !picked.current) {
      const [a, b, c, d] = pack.bbox;
      ready.fitBounds([[a, b], [c, d]], { padding: 10, duration: 0 });
    }
  }, [ready, pack]);

  useEffect(() => {
    if (ready && events) ready.getSource("events").setData(events.points);
  }, [ready, events]);

  // The picked day: its replay cells, its event points ringed, the map moved to them.
  useEffect(() => {
    if (!ready || !day) return undefined;
    let live = true;
    ready.setFilter("event-now", ["==", ["get", "day"], day.day]);
    const b = picked.current && boundsOf(day.points);
    if (b) ready.fitBounds(b, { padding: 80, maxZoom: 10, duration: 600 });
    setReplay(null);
    ready.getSource("cells").setData(EMPTY);
    if (day.replay) {
      getJson(`/v1/regions/${name}/replay?day=${day.day}&hazard=${day.hazard}`)
        .then((r) => {
          if (!live) return;
          setReplay(r);
          ready.getSource("cells").setData(r);
        })
        .catch(() => {});
    }
    return () => {
      live = false;
    };
  }, [ready, day, name]);

  const choose = (d) => {
    picked.current = true;
    setPick(keyOf(d));
  };

  const caught = replayed.filter((d) => RANK[d.replay.max_level] >= RANK.orange).length;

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
              <span className="tag-test">{t.replayTag}</span>
            </div>
            <h1 className="signal-head">{fill(t.regionHead, { title: t.areaShort[name] || title })}</h1>
            <p className="signal-sub">{t.regionSub}</p>
            {events && (
              <p className="signal-sub">
                {fill(t.regionScore, { n: replayed.length, k: caught, all: events.days.length })}
              </p>
            )}
            {error && <p className="error">{fill(t.error, { msg: error })}</p>}
          </div>
        </div>
      </section>

      <main className="main">
        <div className="map-col">
          <div className="map-frame">
            <div ref={mapBox} className="map" role="region" aria-label={t.regionMapHint} />
            <div className="map-key" aria-hidden="true">
              {[...LEVELS].reverse().map((l) => (
                <span key={l}>
                  <i style={{ background: COLOR[l] }} />
                  {t.level[l]}
                </span>
              ))}
              <span>
                <i className="pin" style={{ background: EVENT_INK }} />
                {t.keyEvent}
              </span>
              <span>
                <i className="line" style={{ borderColor: EVENT_INK }} />
                {t.keyDistrict}
              </span>
            </div>
          </div>
          <p className="muted small map-hint">{t.regionMapHint}</p>
        </div>
        <div className="side">
          {!events && !error && <p className="muted">{t.loadingArea}</p>}
          <DayCard d={day} replay={replay} lang={lang} t={t} />
          {events && (
            <section className="block" lang={lang}>
              <h2>{t.dayList}</h2>
              {replayed.length ? (
                <ul className="days">
                  {replayed.map((d) => (
                    <DayButton key={keyOf(d)} d={d} current={day && keyOf(d) === keyOf(day)} onPick={choose} lang={lang} t={t} />
                  ))}
                </ul>
              ) : (
                <p className="muted">{t.noReplays}</p>
              )}
              {skipped.length > 0 && (
                <details className="skipped">
                  <summary>{fill(t.notReplayed, { n: skipped.length })}</summary>
                  <ul className="days">
                    {skipped.map((d) => (
                      <DayButton key={keyOf(d)} d={d} current={day && keyOf(d) === keyOf(day)} onPick={choose} lang={lang} t={t} />
                    ))}
                  </ul>
                </details>
              )}
            </section>
          )}
        </div>
      </main>

      <div className="lower region-lower">
        <section className="block wide about" lang={lang}>
          <h2>{t.aboutArea}</h2>
          <div className="about-grid">
            <dl className="facts">
              <dt>{t.districtsLabel}</dt>
              <dd>{pack?.districts.join(", ") || "—"}</dd>
              <dt>{t.peopleTotal}</dt>
              <dd>{people(pack?.people)}</dd>
              <dt>{t.cellsTotal}</dt>
              <dd>{pack ? pack.cells.toLocaleString("en-IN") : "—"}</dd>
              <dt>{t.eventsTotal}</dt>
              <dd>{pack ? fill(t.eventsOnDays, { n: pack.events, d: pack.event_days }) : "—"}</dd>
              <dt>{t.langsHere}</dt>
              <dd>{pack?.languages.map((c) => LANGS.find((l) => l.code === c)?.label || c).join(", ")}</dd>
            </dl>
            <div>
              <p>{t.regionWhy}</p>
              <p className="muted small">{t.regionLimits}</p>
            </div>
          </div>
        </section>
      </div>

      <footer className="foot" lang={lang}>
        <p>
          <strong>{pack?.country === "NPL" ? t.emergencyNepal : t.emergencyIndia}</strong>
        </p>
        <p className="muted small">{pack?.country === "NPL" ? t.officialNepal : t.officialIndia}</p>
      </footer>
    </div>
  );
}
