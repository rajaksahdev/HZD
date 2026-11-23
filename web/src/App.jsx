import { useCallback, useEffect, useRef, useState } from "react";
import maplibregl from "maplibre-gl";

// Severity colours. Flood bands match SEVERITY_BANDS in models/risk.py; heat bands are the
// ERA5 1991-2020 percentiles in models/heat.py; landslide bands are the three-day rain of the
// catalogued landslides in models/landslide_risk.py (Stage 15). Alerts go out from orange
// (Stage 13) for flood and heat.
const LEVELS = [
  { key: "red", label: "Red", color: "#c62828" },
  { key: "orange", label: "Orange", color: "#ef6c00" },
  { key: "yellow", label: "Yellow", color: "#f9a825" },
  { key: "green", label: "Green", color: "#2e7d32" },
];
// byValue: rank and show wards by their value (heat index, rain) instead of the probability.
// exposed / avoids: who the impact counts and which roads a run's routes keep off (Stage 12, 15).
const HAZARDS = {
  flood: {
    label: "Flood",
    title: "flood risk",
    ranges: { red: "probability 0.75 and above", orange: "0.50 to 0.75", yellow: "0.25 to 0.50", green: "below 0.25" },
    exposed: "on low-lying land",
    avoids: "low-lying or waterlogging-prone road",
  },
  heat: {
    label: "Heat",
    title: "heat stress",
    ranges: {
      red: "99th percentile and above",
      orange: "95th to 99th",
      yellow: "90th to 95th",
      green: "below the 90th",
    },
    byValue: true,
    valueHeader: "Feels like (max)",
    showNote: true,
  },
  landslide: {
    label: "Landslide",
    title: "landslide risk",
    ranges: {
      red: "three-day rain only a tenth of catalogued landslides had",
      orange: "rain a quarter of them had",
      yellow: "rain half of them had",
      green: "less rain, or few hillsides (one level lower in moderate wards, two in low)",
    },
    byValue: true,
    valueHeader: "Rain, 3 days",
    showNote: true,
    exposed: "on or below hillsides",
    avoids: "road on or below hillsides",
  },
};
const NO_DATA = "#9e9e9e";
// Stage 12: facilities and routes. Hospitals in purple so they never read as a severity.
const PLACES = {
  shelter: { label: "Shelter candidate (school, community centre)", color: "#1565c0" },
  hospital: { label: "Hospital", color: "#6a1b9a" },
};
const UNSAFE = "#c62828"; // a route with no way round the roads this run puts at risk
const OFFICIAL = "#0d47a1"; // outline of wards under an official (SACHET) alert, Stage 14
const EMPTY = { type: "FeatureCollection", features: [] };
const COLOR = Object.fromEntries(LEVELS.map((l) => [l.key, l.color]));
const STALE_MINUTES = 180; // same as api/main.py
const REFRESH_MS = 5 * 60 * 1000;
const TILES = import.meta.env.VITE_TILE_URL || "https://tile.openstreetmap.org/{z}/{x}/{y}.png";

const ist = (iso, withTime = true) =>
  new Date(iso).toLocaleString("en-IN", {
    timeZone: "Asia/Kolkata",
    day: "2-digit",
    month: "short",
    year: "numeric",
    ...(withTime ? { hour: "2-digit", minute: "2-digit", hour12: false } : {}),
  });

const km = (m) => (m == null ? "—" : `${(m / 1000).toFixed(1)} km`);
const people = (n) =>
  n == null ? "—" : n >= 100000 ? `${(n / 100000).toFixed(1)} lakh` : n.toLocaleString("en-IN");

function routeText(r, avoids) {
  if (!r) return "not computed";
  const where = r.facility_name || "unnamed";
  if (r.status === "no_safe_route")
    return `no safe route: every way out crosses ${avoids || "a road at risk"} (usual: ${where}, ${km(r.baseline_m)})`;
  const longer = r.baseline_m != null && r.distance_m > r.baseline_m ? `, usually ${km(r.baseline_m)}` : "";
  return `${where}, ${km(r.distance_m)} by road${longer}`;
}

function ageText(minutes) {
  if (minutes < 120) return `${minutes} min`;
  if (minutes < 48 * 60) return `${Math.floor(minutes / 60)} h`;
  return `${Math.floor(minutes / 1440)} days`;
}

// Where a run's rain came from (risk_runs.rain_source), in words.
function rainLabel(source, short = false) {
  const lead = /^forecast-lead(\d+)d$/.exec(source || "");
  if (lead) {
    const n = Number(lead[1]);
    const when = n === 0 ? "at 00:00 IST on the day" : `${n} day${n > 1 ? "s" : ""} ahead`;
    return short ? `replay, ${n === 0 ? "on the day" : when}` : `Archived forecast issued ${when} (replay)`;
  }
  if (source === "observed (replay)")
    return short ? "replay, observed" : "IMD observed, used as a perfect forecast (replay)";
  if (source === "observed") return short ? "observed" : "IMD observed (hindcast)";
  if (source === "forecast") return short ? "forecast" : "Corrected forecast";
  if (source === "era5") return short ? "ERA5" : "ERA5 reanalysis (hindcast)";
  return source;
}

async function getJson(url) {
  const resp = await fetch(url);
  const body = await resp.json().catch(() => ({}));
  if (!resp.ok) throw new Error(body.detail || `${resp.status} from ${url}`);
  return body;
}

// Alert languages (Stage 16): text, picture card and voice come from the API's templates.
const LANGS = [
  { code: "en", label: "English" },
  { code: "hi", label: "हिन्दी" },
  { code: "mr", label: "मराठी" },
];

// The assistant (Stage 17): answers come from templates and this API, or quote official guidance.
const ASK_HINT = {
  en: "e.g. Is there a flood risk in Andheri West today?",
  hi: "जैसे: क्या आज कुर्ला में जलभराव का खतरा है?",
  mr: "उदा. आज दादरमध्ये उष्णता किती आहे?",
};
const ASK_LABEL = { en: "Ask", hi: "पूछें", mr: "विचारा" };

function Ask({ lang }) {
  const [question, setQuestion] = useState("");
  const [reply, setReply] = useState(null);
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const submit = async (event) => {
    event.preventDefault();
    if (!question.trim()) return;
    setBusy(true);
    setProblem("");
    setReply(null); // never show an old answer under a new question
    try {
      setReply(await getJson(`/v1/ask?lang=${lang}&q=${encodeURIComponent(question.trim())}`));
    } catch (e) {
      setProblem(e.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="ask">
      <h2>{ASK_LABEL[lang]} HazardLens</h2>
      <form onSubmit={submit}>
        <input
          type="text"
          value={question}
          maxLength={500}
          lang={lang}
          placeholder={ASK_HINT[lang]}
          aria-label="Question"
          onChange={(e) => setQuestion(e.target.value)}
        />
        <button type="submit" disabled={busy}>
          {busy ? "…" : ASK_LABEL[lang]}
        </button>
      </form>
      {problem && <p className="muted">{problem}</p>}
      {reply && (
        <div className="answer" lang={reply.language}>
          <p className="answer-text">{reply.text}</p>
          {reply.quotes.length > 0 && (
            <ul className="sources">
              {[...new Map(reply.quotes.map((q) => [q.url + q.page, q])).values()].map((q) => (
                <li key={q.id}>
                  <a href={q.url} target="_blank" rel="noreferrer">
                    {q.title}
                  </a>
                  , {q.publisher}, p. {q.page}
                </li>
              ))}
            </ul>
          )}
          {reply.notes
            .filter((n) => !reply.quotes.length || !n.includes("http"))
            .map((n) => (
              <p key={n} className="muted small">
                {n}
              </p>
            ))}
        </div>
      )}
    </section>
  );
}

// Citizen reports (Stage 19). The device token is random and only used to limit how many
// reports one device sends; it is kept in this browser.
const REPORT_WORDS = {
  en: {
    title: "Report what you see",
    yes: "Flooding here",
    no: "No flooding here",
    level: "Water level",
    photo: "Photo (optional)",
    note: "Note (optional)",
    send: "Send report",
    where: "Where",
    gps: "Use my location",
    clicked: "Use the point I clicked",
    levels: [["10", "Ankle"], ["45", "Knee"], ["90", "Waist"], ["120", "Above waist"]],
  },
  hi: {
    title: "जो दिख रहा है, बताएँ",
    yes: "यहाँ पानी भरा है",
    no: "यहाँ पानी नहीं भरा",
    level: "पानी कितना",
    photo: "फ़ोटो (वैकल्पिक)",
    note: "टिप्पणी (वैकल्पिक)",
    send: "रिपोर्ट भेजें",
    where: "जगह",
    gps: "मेरी लोकेशन लें",
    clicked: "मैप पर चुनी जगह",
    levels: [["10", "टखने तक"], ["45", "घुटने तक"], ["90", "कमर तक"], ["120", "कमर से ऊपर"]],
  },
  mr: {
    title: "जे दिसते ते कळवा",
    yes: "इथे पाणी साचले आहे",
    no: "इथे पाणी साचलेले नाही",
    level: "पाणी किती",
    photo: "फोटो (ऐच्छिक)",
    note: "टीप (ऐच्छिक)",
    send: "अहवाल पाठवा",
    where: "ठिकाण",
    gps: "माझे लोकेशन घ्या",
    clicked: "नकाशावर निवडलेले ठिकाण",
    levels: [["10", "घोट्यापर्यंत"], ["45", "गुडघ्यापर्यंत"], ["90", "कमरेपर्यंत"], ["120", "कमरेच्या वर"]],
  },
};

function deviceToken() {
  try {
    let t = localStorage.getItem("hazardlens-device");
    if (!t) {
      const bytes = crypto.getRandomValues(new Uint8Array(18));
      t = btoa(String.fromCharCode(...bytes)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
      localStorage.setItem("hazardlens-device", t);
    }
    return t;
  } catch {
    return (window.__hzdToken ||= Array.from(crypto.getRandomValues(new Uint8Array(18)), (b) => b.toString(16).padStart(2, "0")).join(""));
  }
}

function ReportForm({ lang, clicked, onSent }) {
  const w = REPORT_WORDS[lang] || REPORT_WORDS.en;
  const [where, setWhere] = useState(null);
  const [flooding, setFlooding] = useState(null);
  const [level, setLevel] = useState("");
  const [photo, setPhoto] = useState(null);
  const [note, setNote] = useState("");
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (clicked) setWhere({ ...clicked, how: "map" });
  }, [clicked]);

  const locate = () =>
    navigator.geolocation?.getCurrentPosition(
      (p) => setWhere({ lat: p.coords.latitude, lon: p.coords.longitude, how: "gps" }),
      (e) => setStatus(e.message),
      { enableHighAccuracy: true, timeout: 15000 },
    );

  const send = async () => {
    if (!where || flooding === null) return;
    if (photo && photo.size > 5 * 1024 * 1024) return setStatus("Photo over 5 MB.");
    setBusy(true);
    setStatus("");
    const form = new FormData();
    form.append("lat", where.lat.toFixed(5));
    form.append("lon", where.lon.toFixed(5));
    form.append("flooding", flooding ? "true" : "false");
    form.append("lang", lang);
    if (flooding && level) form.append("water_level_cm", level);
    if (note.trim()) form.append("note", note.trim());
    if (photo) form.append("photo", photo);
    try {
      const resp = await fetch("/v1/reports", { method: "POST", body: form, headers: { "X-Device-Token": deviceToken() } });
      const body = await resp.json();
      if (!resp.ok) throw new Error(body.detail || `${resp.status}`);
      setStatus(`Saved for ward ${body.ward_id}: score ${body.validation_score.toFixed(2)}, waiting for a person to check it.`);
      setFlooding(null);
      setLevel("");
      setPhoto(null);
      setNote("");
      onSent?.();
    } catch (e) {
      setStatus(e.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="report" lang={lang}>
      <h2>{w.title}</h2>
      <div className="report-row">
        <span className="muted small">{w.where}:</span>
        <button type="button" className="secondary" onClick={locate}>
          {w.gps}
        </button>
        <span className="muted small">
          {where ? `${where.lat.toFixed(4)}, ${where.lon.toFixed(4)} (${where.how === "gps" ? "GPS" : w.clicked})` : w.clicked}
        </span>
      </div>
      <div className="report-row">
        <button type="button" aria-pressed={flooding === true} onClick={() => setFlooding(true)}>
          {w.yes}
        </button>
        <button type="button" aria-pressed={flooding === false} onClick={() => setFlooding(false)}>
          {w.no}
        </button>
      </div>
      {flooding && (
        <>
          <div className="report-row" role="group" aria-label={w.level}>
            {w.levels.map(([cm, label]) => (
              <button key={cm} type="button" className="chip-button" aria-pressed={level === cm} onClick={() => setLevel(cm)}>
                {label}
              </button>
            ))}
          </div>
          <label className="small">
            {w.photo}{" "}
            <input type="file" accept="image/jpeg,image/png,image/webp" capture="environment" onChange={(e) => setPhoto(e.target.files?.[0] || null)} />
          </label>
          <textarea value={note} maxLength={500} placeholder={w.note} onChange={(e) => setNote(e.target.value)} />
        </>
      )}
      <button type="button" className="send" disabled={busy || !where || flooding === null} onClick={send}>
        {busy ? "…" : w.send}
      </button>
      {status && <p className="muted small">{status}</p>}
    </section>
  );
}

// Web push (Stage 18): the browser subscribes with the VAPID key; /sw.js shows the alerts.
function vapidBytes(key) {
  const b64 = (key + "=".repeat((4 - (key.length % 4)) % 4)).replace(/-/g, "+").replace(/_/g, "/");
  return Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
}

function PushAlerts({ wards, lang, picked }) {
  const supported = "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
  const [ward, setWard] = useState("");
  const [consent, setConsent] = useState(false);
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (picked?.ward_id) setWard(picked.ward_id);
  }, [picked?.ward_id]);
  if (!supported) return null;

  const subscribe = async () => {
    setBusy(true);
    setStatus("");
    try {
      if ((await Notification.requestPermission()) !== "granted") throw new Error("Notifications are blocked in this browser.");
      const reg = await navigator.serviceWorker.register("/sw.js");
      await navigator.serviceWorker.ready;
      const { public_key } = await getJson("/v1/push/key");
      const sub =
        (await reg.pushManager.getSubscription()) ||
        (await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: vapidBytes(public_key) }));
      const resp = await fetch("/v1/push/subscribe", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ subscription: sub.toJSON(), wards: [ward], lang, consent }),
      });
      const body = await resp.json();
      if (!resp.ok) throw new Error(body.detail || `${resp.status}`);
      setStatus(`Subscribed: alerts for ward ${body.wards.join(", ")} in ${lang}, via ${body.push_service}.`);
    } catch (e) {
      setStatus(e.message);
    } finally {
      setBusy(false);
    }
  };

  const unsubscribe = async () => {
    setBusy(true);
    try {
      const reg = await navigator.serviceWorker.getRegistration("/sw.js");
      const sub = reg && (await reg.pushManager.getSubscription());
      if (sub) {
        await fetch("/v1/push/unsubscribe", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ endpoint: sub.endpoint }),
        });
        await sub.unsubscribe();
      }
      setStatus("Unsubscribed.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="push">
      <h2>Alerts in this browser</h2>
      <div className="push-row">
        <select value={ward} onChange={(e) => setWard(e.target.value)} aria-label="Ward">
          <option value="">Choose a ward…</option>
          {wards.map((w) => (
            <option key={w.ward_id} value={w.ward_id}>
              {w.name}
            </option>
          ))}
        </select>
        <button type="button" disabled={busy || !ward || !consent} onClick={subscribe}>
          Subscribe
        </button>
        <button type="button" className="secondary" disabled={busy} onClick={unsubscribe}>
          Stop
        </button>
      </div>
      <label className="small">
        <input type="checkbox" checked={consent} onChange={(e) => setConsent(e.target.checked)} /> I agree to get
        HazardLens TEST alerts for this ward. The address is kept for 90 days.
      </label>
      {status && <p className="muted small">{status}</p>}
    </section>
  );
}

function AlertWords({ alert, lang }) {
  const [words, setWords] = useState(null);
  const [problem, setProblem] = useState("");
  const base = `/v1/alerts/${encodeURIComponent(alert.alert_id)}`;
  const q = `lang=${lang}&sequence=${alert.sequence}`;
  useEffect(() => {
    let live = true;
    setWords(null);
    setProblem("");
    getJson(`${base}/text?${q}`)
      .then((t) => live && setWords(t))
      .catch((e) => live && setProblem(e.message));
    return () => {
      live = false;
    };
  }, [base, q]);
  if (problem) return <p className="muted">{problem}</p>;
  if (!words) return <p className="muted">Loading…</p>;
  return (
    <div className="alert-words" lang={lang}>
      <p>
        <strong>{words.headline}</strong>
      </p>
      {words.until && <p>{words.until}</p>}
      <p>{words.instruction}</p>
      {words.notes.map((n) => (
        <p key={n} className="muted">
          {n}
        </p>
      ))}
      <audio controls preload="none" src={`${base}/audio.wav?${q}`} aria-label={`${words.headline} (audio)`} />
      <a href={`${base}/card.svg?${q}`} target="_blank" rel="noreferrer">
        Picture card
      </a>
    </div>
  );
}

export default function App() {
  const mapBox = useRef(null);
  const map = useRef(null);
  const [runs, setRuns] = useState([]);
  // ?hazard=heat&run=<run_id> opens a given run, so a past event can be linked to directly.
  const [hazard, setHazard] = useState(() => {
    const asked = new URLSearchParams(location.search).get("hazard");
    return asked in HAZARDS ? asked : "flood";
  });
  const [runId, setRunId] = useState(() => new URLSearchParams(location.search).get("run") || "");
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [picked, setPicked] = useState(null);
  const [now, setNow] = useState(Date.now());
  const [ready, setReady] = useState(null); // the map, once its layers exist
  const [impact, setImpact] = useState(null); // GET /v1/impact for the shown run
  const [wardImpact, setWardImpact] = useState(null); // the picked ward's impact and routes
  const [ours, setOurs] = useState(null); // GET /v1/alerts: HazardLens alerts in force
  const [official, setOfficial] = useState(null); // GET /v1/official-alerts: SACHET
  const [clicked, setClicked] = useState(null); // the last point clicked on the map (Stage 19)
  const [lang, setLang] = useState(() => {
    const asked = new URLSearchParams(location.search).get("lang");
    return LANGS.some((l) => l.code === asked) ? asked : "en";
  }); // language of our alerts' text, card and voice (Stage 16)

  const load = useCallback(async () => {
    try {
      const q = new URLSearchParams({ hazard });
      if (runId) q.set("run_id", runId);
      const [runList, wards, people] = await Promise.all([
        getJson(`/v1/runs?hazard=${hazard}&limit=50`),
        getJson(`/v1/wards?${q}`),
        getJson(`/v1/impact?${q}`).catch(() => null),
      ]);
      setRuns(runList);
      setData(wards);
      setImpact(people);
      setError("");
    } catch (e) {
      setError(`Cannot load risk: ${e.message}`);
    }
  }, [runId, hazard]);

  useEffect(() => {
    const url = new URL(location.href);
    if (runId) url.searchParams.set("run", runId);
    else url.searchParams.delete("run");
    if (hazard !== "flood") url.searchParams.set("hazard", hazard);
    else url.searchParams.delete("hazard");
    history.replaceState(null, "", url);
  }, [runId, hazard]);

  const switchHazard = (next) => {
    if (next === hazard) return;
    setHazard(next);
    setRunId("");
    setPicked(null);
    setWardImpact(null);
  };

  useEffect(() => {
    load();
    const timer = setInterval(load, REFRESH_MS);
    return () => clearInterval(timer);
  }, [load]);

  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 60 * 1000);
    return () => clearInterval(timer);
  }, []);

  // Create the map once.
  useEffect(() => {
    const m = new maplibregl.Map({
      container: mapBox.current,
      center: [72.87, 19.08],
      zoom: 10.2,
      style: {
        version: 8,
        glyphs: "https://demotiles.maplibre.org/font/{fontstack}/{range}.pbf",
        sources: {
          base: {
            type: "raster",
            tiles: [TILES],
            tileSize: 256,
            attribution: "© OpenStreetMap contributors",
          },
        },
        layers: [{ id: "base", type: "raster", source: "base" }],
      },
    });
    m.addControl(new maplibregl.NavigationControl(), "top-right");
    m.on("load", () => {
      m.addSource("wards", { type: "geojson", data: { type: "FeatureCollection", features: [] } });
      m.addLayer({
        id: "ward-fill",
        type: "fill",
        source: "wards",
        paint: {
          "fill-color": ["match", ["get", "severity"], ...LEVELS.flatMap((l) => [l.key, l.color]), NO_DATA],
          "fill-opacity": 0.45,
        },
      });
      m.addLayer({
        id: "ward-line",
        type: "line",
        source: "wards",
        paint: { "line-color": "#263238", "line-width": 1 },
      });
      m.addLayer({
        id: "ward-label",
        type: "symbol",
        source: "wards",
        layout: { "text-field": ["get", "ward_id"], "text-font": ["Open Sans Semibold"], "text-size": 12 },
        paint: { "text-color": "#102027", "text-halo-color": "#ffffff", "text-halo-width": 1.5 },
      });
      m.addLayer({
        id: "official-line",
        type: "line",
        source: "wards",
        filter: ["in", ["get", "ward_id"], ["literal", []]],
        paint: { "line-color": OFFICIAL, "line-width": 3, "line-dasharray": [2, 1] },
      });
      m.addSource("routes", { type: "geojson", data: EMPTY });
      const unsafe = ["==", ["get", "status"], "no_safe_route"];
      m.addLayer({
        id: "route-line",
        type: "line",
        source: "routes",
        filter: ["!", unsafe],
        layout: { "line-cap": "round", "line-join": "round" },
        paint: {
          "line-color": ["match", ["get", "kind"], "hospital", PLACES.hospital.color, PLACES.shelter.color],
          "line-width": 4,
        },
      });
      m.addLayer({
        id: "route-unsafe",
        type: "line",
        source: "routes",
        filter: unsafe,
        paint: { "line-color": UNSAFE, "line-width": 4, "line-dasharray": [1, 1.5] },
      });
      m.addSource("facilities", { type: "geojson", data: EMPTY });
      m.addLayer({
        id: "facility-dot",
        type: "circle",
        source: "facilities",
        minzoom: 12,
        paint: {
          "circle-radius": ["interpolate", ["linear"], ["zoom"], 12, 2.5, 16, 6],
          "circle-color": ["match", ["get", "group"], "hospital", PLACES.hospital.color, PLACES.shelter.color],
          "circle-stroke-color": "#ffffff",
          "circle-stroke-width": 1,
        },
      });
      // Stage 19: citizen reports, blue for flooding, green for no flooding.
      m.addSource("reports", { type: "geojson", data: EMPTY });
      m.addLayer({
        id: "report-dot",
        type: "circle",
        source: "reports",
        paint: {
          "circle-radius": ["interpolate", ["linear"], ["zoom"], 10, 3, 16, 8],
          "circle-color": ["case", ["get", "flooding"], "#1565c0", "#2e7d32"],
          "circle-stroke-color": "#ffffff",
          "circle-stroke-width": 1.5,
          "circle-opacity": ["case", ["==", ["get", "status"], "validated"], 1, 0.7],
        },
      });
      m.on("mouseenter", "ward-fill", () => (m.getCanvas().style.cursor = "pointer"));
      m.on("mouseleave", "ward-fill", () => (m.getCanvas().style.cursor = ""));
      setReady(m);
    });
    map.current = m;
    return () => m.remove();
  }, []);

  // Clicking anywhere asks the API which ward the point is in (GET /v1/risk).
  useEffect(() => {
    if (!ready) return undefined;
    const onClick = async (e) => {
      const { lat, lng } = e.lngLat;
      setClicked({ lat, lon: lng });
      const q = new URLSearchParams({ lat: lat.toFixed(5), lon: lng.toFixed(5), hazard });
      if (runId) q.set("run_id", runId);
      try {
        setPicked({ loading: true });
        setWardImpact(null);
        setPicked(await getJson(`/v1/risk?${q}`));
      } catch (err) {
        setPicked({ error: err.message });
      }
    };
    ready.on("click", onClick);
    return () => ready.off("click", onClick);
  }, [ready, runId, hazard]);

  useEffect(() => {
    if (ready && data) ready.getSource("wards").setData(data);
  }, [ready, data]);

  // Citizen reports of the last 24 hours (Stage 19): on load, after sending one, every 5 min.
  const [reportsTick, setReportsTick] = useState(0);
  useEffect(() => {
    if (!ready) return undefined;
    const load = () =>
      getJson("/v1/reports?hours=24")
        .then((r) => ready.getSource("reports").setData(r))
        .catch(() => {});
    load();
    const timer = setInterval(load, REFRESH_MS);
    return () => clearInterval(timer);
  }, [ready, reportsTick]);

  // Facilities never change during a session: load them once.
  useEffect(() => {
    if (!ready) return;
    getJson("/v1/facilities")
      .then((f) => ready.getSource("facilities").setData(f))
      .catch(() => {});
  }, [ready]);

  // The picked ward's people, shelter and hospital, for the run shown.
  const pickedWard = picked?.ward_id;
  useEffect(() => {
    if (!pickedWard) return;
    const q = new URLSearchParams({ hazard });
    if (runId) q.set("run_id", runId);
    getJson(`/v1/wards/${pickedWard}/impact?${q}`)
      .then(setWardImpact)
      .catch(() => setWardImpact(null));
  }, [pickedWard, runId, hazard]);

  useEffect(() => {
    if (ready) ready.getSource("routes").setData(wardImpact?.routes || EMPTY);
  }, [ready, wardImpact]);

  // Alerts in force: now for the current run, or when a past run was issued (Stages 13-14).
  const at = runId && data?.run ? data.run.issued_at : "";
  const loadAlerts = useCallback(async () => {
    const q = at ? `&at=${encodeURIComponent(at)}` : "";
    const [mine, theirs] = await Promise.all([
      getJson(`/v1/alerts?hazard=${hazard}${q}`).catch(() => null),
      getJson(`/v1/official-alerts?recent=5${q}`).catch(() => null),
    ]);
    setOurs(mine);
    setOfficial(theirs);
  }, [at, hazard]);

  useEffect(() => {
    loadAlerts();
    const timer = setInterval(loadAlerts, REFRESH_MS);
    return () => clearInterval(timer);
  }, [loadAlerts]);

  const officialWards = [...new Set((official?.alerts || []).flatMap((a) => a.wards))];
  const officialKey = officialWards.join(",");
  useEffect(() => {
    if (!ready) return;
    const wards = officialKey ? officialKey.split(",") : [];
    ready.setFilter("official-line", ["in", ["get", "ward_id"], ["literal", wards]]);
  }, [ready, officialKey]);

  const run = data?.run;
  const ageMinutes = run ? Math.max(0, Math.floor((now - new Date(run.data_time)) / 60000)) : null;
  const wards = (data?.features || []).map((f) => f.properties);
  const cfg = HAZARDS[hazard];
  const score = (w) => (cfg.byValue ? w.value : w.probability) ?? -Infinity;
  const ranked = [...wards].sort((a, b) => score(b) - score(a));
  const isAlarm = (w) => /^\w+ risk (RED|ORANGE):/.test(w);
  const alarming = (data?.warnings || []).filter(isAlarm);
  const otherWarnings = [
    ...(data?.warnings || []).filter((w) => !isAlarm(w)),
    ...(impact?.warnings || []),
  ];
  const impactOf = Object.fromEntries((impact?.wards || []).map((w) => [w.ward_id, w]));
  const mine = wardImpact?.wards?.[0];
  const ranges = cfg.ranges;
  const officialHere = (official?.alerts || []).filter((a) => a.wards.includes(picked?.ward_id));

  return (
    <div className="layout">
      <div className="map-wrap">
        <div ref={mapBox} className="map" />
        {alarming.length > 0 && (
          <div className="alarm" role="alert">
            {run?.is_test && <span className="badge test">TEST</span>}
            {alarming.map((w) => (
              <div key={w}>{w}</div>
            ))}
          </div>
        )}
      </div>

      <aside className="panel">
        <header>
          <h1>HazardLens {cfg.title}</h1>
          {run?.is_test && <span className="badge test">TEST</span>}
        </header>

        <div className="toggle" role="group" aria-label="Hazard">
          {Object.keys(HAZARDS).map((h) => (
            <button key={h} type="button" aria-pressed={h === hazard} onClick={() => switchHazard(h)}>
              {HAZARDS[h].label}
            </button>
          ))}
        </div>

        {error && <p className="error">{error}</p>}

        <label className="field">
          Run
          <select value={runId} onChange={(e) => setRunId(e.target.value)}>
            <option value="">Current (newest run valid now)</option>
            {runs.map((r) => (
              <option key={r.run_id} value={r.run_id}>
                {r.valid_from ? ist(r.valid_from, false) : "?"} · {rainLabel(r.rain_source, true)}
                {r.is_test ? " · TEST" : ""}
              </option>
            ))}
          </select>
        </label>

        {run && (
          <dl className="facts">
            <dt>Valid for</dt>
            <dd>{ist(run.valid_from, false)} (IST day)</dd>
            <dt>{hazard === "heat" ? "Inputs" : "Rain from"}</dt>
            <dd>{rainLabel(run.rain_source)}</dd>
            {cfg.showNote && run.note && (
              <>
                <dt>Levels</dt>
                <dd>{run.note}</dd>
              </>
            )}
            <dt>Data age</dt>
            <dd className={ageMinutes > STALE_MINUTES ? "stale" : ""}>
              {ageText(ageMinutes)} (newest input {ist(run.data_time)})
            </dd>
            <dt>Issued</dt>
            <dd>{ist(run.issued_at)}</dd>
          </dl>
        )}

        {otherWarnings.length > 0 && (
          <ul className="warnings">
            {otherWarnings.map((w) => (
              <li key={w}>{w}</li>
            ))}
          </ul>
        )}

        <Ask lang={lang} />

        <ReportForm lang={lang} clicked={clicked} onSent={() => setReportsTick((t) => t + 1)} />

        <PushAlerts
          wards={[...wards].sort((a, b) => a.ward_id.localeCompare(b.ward_id))}
          lang={lang}
          picked={picked}
        />

        <section>
          <h2>Alerts in force {at ? ist(at) : "now"}</h2>
          <div className="alerts-grid">
            <div>
              <h3>Official (SACHET)</h3>
              {!official && <p className="muted">Official feed not available.</p>}
              {official?.alerts.length === 0 && <p className="muted">None for the 24 wards.</p>}
              {(official?.alerts || []).map((a) => (
                <article key={a.identifier} className="alert-card">
                  <span className="chip" style={{ background: COLOR[a.colour] || NO_DATA }}>
                    {a.severity || "?"}
                  </span>{" "}
                  <strong>{a.event || "Alert"}</strong>
                  <div className="muted">
                    {a.agency || a.sender} · until {a.expires ? ist(a.expires) : "?"}
                  </div>
                  <p>{a.headline}</p>
                  {a.headline_local && (
                    <p lang={(a.language_local || "mr").toLowerCase()}>{a.headline_local}</p>
                  )}
                  <div className="muted">Wards: {a.wards.join(", ")}</div>
                  {a.link && (
                    <a href={a.link} target="_blank" rel="noreferrer">
                      CAP file
                    </a>
                  )}
                </article>
              ))}
            </div>
            <div>
              <h3>HazardLens</h3>
              <div className="toggle small" role="group" aria-label="Alert language">
                {LANGS.map((l) => (
                  <button
                    key={l.code}
                    type="button"
                    lang={l.code}
                    aria-pressed={l.code === lang}
                    onClick={() => setLang(l.code)}
                  >
                    {l.label}
                  </button>
                ))}
              </div>
              {!ours && <p className="muted">Alerts not available.</p>}
              {ours?.alerts.length === 0 && <p className="muted">None in force.</p>}
              {(ours?.alerts || []).map((a) => (
                <article key={`${a.alert_id}-${a.sequence}`} className="alert-card">
                  <span className="chip" style={{ background: COLOR[a.severity] }}>
                    {a.severity}
                  </span>{" "}
                  <strong>
                    {a.hazard} · ward {a.ward_id}
                  </strong>
                  {a.is_test && <span className="badge test">TEST</span>}
                  <div className="muted">
                    {a.message_type} #{a.sequence} · until {ist(a.expires_at)} · trust {a.trust}
                  </div>
                  <div className="muted">signed {a.key_id}</div>
                  <AlertWords alert={a} lang={lang} />
                </article>
              ))}
              {ours?.waiting > 0 && (
                <p className="muted">
                  {ours.waiting} draft{ours.waiting > 1 ? "s" : ""} waiting for an operator
                </p>
              )}
            </div>
          </div>
          {(official?.warnings || []).map((w) => (
            <p key={w} className="muted small">
              {w}
            </p>
          ))}
          {official?.recent?.length > 0 && (
            <details className="recent">
              <summary>Latest official alerts in Maharashtra</summary>
              <ul>
                {official.recent.map((a) => (
                  <li key={a.identifier}>
                    <span className="swatch" style={{ background: COLOR[a.colour] || NO_DATA }} />
                    {ist(a.sent)} · {a.agency || a.sender} · {a.event}
                    <div className="muted">{a.area_desc}</div>
                  </li>
                ))}
              </ul>
            </details>
          )}
          {official?.last_fetch && (
            <p className="muted small">
              Official feed checked {ist(official.last_fetch)}. {official.source}
            </p>
          )}
        </section>

        <section>
          <h2>Picked point</h2>
          {!picked && <p className="muted">Click the map to see the risk for that place.</p>}
          {picked?.loading && <p className="muted">Looking up…</p>}
          {picked?.error && <p className="muted">{picked.error}</p>}
          {picked?.ward_id && (
            <div className="picked">
              <strong>Ward {picked.name}</strong>
              {picked.risks.length === 0 && <span className="muted"> no risk in this run</span>}
              {picked.risks.map((r) => (
                <span key={r.hazard} className="chip" style={{ background: COLOR[r.severity] }}>
                  {r.hazard} {r.severity} ·{" "}
                  {r.value != null ? `${r.value.toFixed(1)} ${r.unit || ""}` : `p ${r.probability.toFixed(2)}`} ·
                  trust {r.trust}
                </span>
              ))}
              {officialHere.map((a) => (
                <div key={a.identifier} className="official-note">
                  Official: {a.event || "alert"} from {a.agency || a.sender}, until{" "}
                  {a.expires ? ist(a.expires) : "?"}
                </div>
              ))}
              {mine && (
                <dl className="facts impact">
                  <dt>People</dt>
                  <dd>
                    {people(mine.population)}
                    {mine.exposed != null && cfg.exposed && (
                      <span className="muted">
                        {" "}
                        · {people(mine.exposed)} {cfg.exposed}
                      </span>
                    )}
                  </dd>
                  <dt>At risk</dt>
                  <dd>
                    {people(mine.people_at_risk)}
                    {mine.impact_score != null && (
                      <span className="muted"> · impact score {people(mine.impact_score)}</span>
                    )}
                  </dd>
                  <dt>Vulnerability</dt>
                  <dd>
                    {mine.vulnerability_index != null ? mine.vulnerability_index.toFixed(2) : "—"}{" "}
                    <span className="muted">(0 to 1, rank among the 24 wards)</span>
                  </dd>
                  <dt>
                    <span className="dot" style={{ background: PLACES.shelter.color }} />
                    Shelter
                  </dt>
                  <dd>{routeText(mine.shelter, cfg.avoids)}</dd>
                  <dt>
                    <span className="dot" style={{ background: PLACES.hospital.color }} />
                    Hospital
                  </dt>
                  <dd>{routeText(mine.hospital, cfg.avoids)}</dd>
                  {mine.shelter?.avoided_km > 0 && (
                    <>
                      <dt>Avoided</dt>
                      <dd>
                        {mine.shelter.avoided_km.toFixed(1)} km of {cfg.avoids || "road at risk"}
                        {mine.shelter.people_cut_off > 0 &&
                          `; ${people(mine.shelter.people_cut_off)} people cannot reach a shelter without using one`}
                      </dd>
                    </>
                  )}
                </dl>
              )}
            </div>
          )}
        </section>

        <section>
          <h2>Severity</h2>
          <ul className="legend">
            {LEVELS.map((l) => (
              <li key={l.key}>
                <span className="swatch" style={{ background: l.color }} />
                {l.label} <span className="muted">{ranges[l.key]}</span>
              </li>
            ))}
            <li>
              <span className="swatch" style={{ background: NO_DATA }} />
              No data
            </li>
          </ul>
          <ul className="legend">
            {Object.entries(PLACES).map(([key, p]) => (
              <li key={key}>
                <span className="dot" style={{ background: p.color }} />
                {p.label} <span className="muted">(zoom in)</span>
              </li>
            ))}
            <li>
              <span className="dash" style={{ borderColor: UNSAFE }} />
              Route with no way round the roads at risk in this run
            </li>
            <li>
              <span className="dash" style={{ borderColor: OFFICIAL }} />
              Ward under an official (SACHET) alert
            </li>
          </ul>
        </section>

        <section>
          <h2>Wards</h2>
          <table className="wards">
            <thead>
              <tr>
                <th>Ward</th>
                <th>Level</th>
                <th className="num">{cfg.byValue ? cfg.valueHeader : "Probability"}</th>
                <th className="num" title="Probability x people exposed">
                  At risk
                </th>
              </tr>
            </thead>
            <tbody>
              {ranked.map((w) => (
                <tr key={w.ward_id}>
                  <td>{w.name}</td>
                  <td>
                    <span className="swatch" style={{ background: COLOR[w.severity] || NO_DATA }} />
                    {w.severity || "—"}
                  </td>
                  <td className="num">
                    {cfg.byValue
                      ? w.value != null
                        ? `${w.value.toFixed(1)} ${w.unit || ""}`
                        : "—"
                      : w.probability != null
                        ? w.probability.toFixed(2)
                        : "—"}
                  </td>
                  <td className="num">{people(impactOf[w.ward_id]?.people_at_risk)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>

        <footer className="muted">{data?.disclaimer}</footer>
      </aside>
    </div>
  );
}
