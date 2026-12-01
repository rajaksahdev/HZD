import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import maplibregl from "maplibre-gl";
import { T, LANGS, fill } from "./words.js";

// Levels. Flood bands match SEVERITY_BANDS in models/risk.py; heat bands are the ERA5 1991-2020
// percentiles (models/heat.py); landslide bands the three-day rain of catalogued landslides
// (models/landslide_risk.py). Alerts go out from orange (Stage 13) for flood and heat.
const LEVELS = ["green", "yellow", "orange", "red"];
const RANK = { green: 0, yellow: 1, orange: 2, red: 3 };
const COLOR = { red: "#d32f2f", orange: "#ef6c00", yellow: "#f2b600", green: "#2e7d4f" };
const NO_DATA = "#9aa5ad";
const HAZARDS = ["flood", "heat", "landslide"];
const PLACES = { shelter: "#0b6a8a", hospital: "#7b3fa0" };
const UNSAFE = "#d32f2f";
const OFFICIAL = "#123a6b";
const EMPTY = { type: "FeatureCollection", features: [] };
const REFRESH_MS = 5 * 60 * 1000;
const STALE_MINUTES = 180; // same as api/main.py
const TILES =
  import.meta.env.VITE_TILE_URL || "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
// One tap to a well-known past day of each hazard (hindcasts kept in the database).
const PAST = { flood: "2025-08-19", heat: "2025-10-23", landslide: "2021-07-18" };
const PAST_SOURCES = ["observed", "era5", "forecast"];

const locale = (lang) => `${lang}-IN-u-nu-latn`;
const when = (iso, lang, time = true) =>
  iso
    ? new Date(iso).toLocaleString(locale(lang), {
        timeZone: "Asia/Kolkata",
        weekday: time ? "short" : undefined,
        day: "numeric",
        month: "short",
        year: time ? undefined : "numeric",
        ...(time ? { hour: "2-digit", minute: "2-digit", hour12: false } : {}),
      })
    : "—";
const istDay = (iso) =>
  new Date(iso).toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" }); // YYYY-MM-DD
const people = (n) =>
  n == null ? "—" : n >= 100000 ? `${(n / 100000).toFixed(1)} lakh` : n.toLocaleString("en-IN");
const km = (m) => (m == null ? "—" : `${(m / 1000).toFixed(1)} km`);

function ageText(minutes) {
  if (minutes < 120) return `${minutes} min`;
  if (minutes < 48 * 60) return `${Math.floor(minutes / 60)} h`;
  return `${Math.floor(minutes / 1440)} d`;
}

async function getJson(url) {
  const resp = await fetch(url);
  const body = await resp.json().catch(() => ({}));
  if (!resp.ok) throw new Error(body.detail || `${resp.status} from ${url}`);
  return body;
}

function remembered(key, fallback, ok = () => true) {
  try {
    const v = localStorage.getItem(key);
    return v && ok(v) ? v : fallback;
  } catch {
    return fallback;
  }
}
function remember(key, value) {
  try {
    if (value) localStorage.setItem(key, value);
    else localStorage.removeItem(key);
  } catch {
    /* private mode: nothing kept */
  }
}

const worstOf = (levels) =>
  levels.reduce((w, l) => (l in RANK && (w === null || RANK[l] > RANK[w]) ? l : w), null);

// What a ward's number means, in the reader's words.
function measure(w, hazard, t) {
  if (!w) return null;
  if (hazard === "flood" && w.probability != null)
    return [t.chance, `${Math.round(w.probability * 100)}%`];
  if (w.value != null)
    return [hazard === "heat" ? t.feels : t.rain3, `${w.value.toFixed(1)} ${w.unit || ""}`.trim()];
  return null;
}

function Level({ level, t, big = false }) {
  const l = level in RANK ? level : null;
  return (
    <span className={`level level-${l || "none"}${big ? " level-big" : ""}`}>
      {l ? t.level[l] : "—"}
    </span>
  );
}

// --- The signal band -----------------------------------------------------------------------

function Ladder({ level, t }) {
  return (
    <ol className="ladder" aria-label={t.ladder}>
      {LEVELS.map((l) => (
        <li
          key={l}
          className={`rung rung-${l}${l === level ? " lit" : ""}${RANK[l] < RANK[level] ? " passed" : ""}`}
          aria-current={l === level ? "true" : undefined}
        >
          {t.level[l]}
        </li>
      ))}
    </ol>
  );
}

function Signal({ hazard, wards, alerts, guide, run, places, lang, t, onWard, ageMinutes, isPast }) {
  const [listen, setListen] = useState(false);
  useEffect(() => setListen(false), [hazard, lang, alerts]);
  const sent = alerts.filter((a) => a.hazard === hazard);
  const forecastWorst = worstOf(wards.map((w) => w.severity));
  const alertWorst = worstOf(sent.map((a) => a.severity));
  const level = alertWorst ?? forecastWorst ?? "green";
  const mode = sent.length ? "alert" : RANK[level] >= RANK.yellow ? "risk" : "calm";
  const atLevel =
    mode === "alert"
      ? [...new Set(sent.map((a) => a.ward_id))]
      : wards.filter((w) => RANK[w.severity] >= RANK.orange || (level === "yellow" && w.severity === "yellow")).map((w) => w.ward_id);
  const shown = atLevel.slice(0, 8);
  // Wards the forecast puts at orange or red that have no alert (yet).
  const unsent = mode === "alert" ? wards.filter((w) => RANK[w.severity] >= RANK.orange && !atLevel.includes(w.ward_id)) : [];
  const unsentLevel = worstOf(unsent.map((w) => w.severity));
  const until = sent.length ? sent.reduce((m, a) => (a.expires_at > m ? a.expires_at : m), "") : run?.valid_to;
  const advice = guide?.advice?.[hazard]?.[level];
  const first = sent[0];
  const loud = mode !== "calm" && RANK[level] >= RANK.orange;

  let head;
  if (mode === "calm") head = t.calm[hazard];
  else if (mode === "alert") head = `${guide?.levels?.[level] || t.level[level]}: ${t.headAlert[hazard]}`;
  else head = `${t.level[level]}: ${t.headRisk[hazard]}`;

  return (
    <section className={`signal signal-${level}${loud ? " loud" : ""}`} role={loud ? "alert" : "status"} aria-live="polite">
      <div className="signal-inner">
        <div className="signal-main">
          <div className="signal-tags">
            {loud && <span className="beacon" aria-hidden="true" />}
            {run?.is_test && <span className="tag-test">{t.testBand}</span>}
          </div>
          <h1 className="signal-head" lang={lang}>
            {head}
          </h1>
          {mode === "calm" && <p className="signal-sub">{t.calmSub}</p>}
          {mode !== "calm" && (
            <>
              <p className="signal-sub">
                {mode === "alert"
                  ? fill(atLevel.length === 1 ? t.alertWard1 : t.alertWards, { n: atLevel.length })
                  : fill(atLevel.length === 1 ? t.riskWard1 : t.riskWards, { n: atLevel.length, level: t.level[level] })}
              </p>
              <ul className="ward-chips">
                {shown.map((id) => (
                  <li key={id}>
                    <button type="button" onClick={() => onWard(id)}>
                      {places?.[id]?.area || id}
                    </button>
                  </li>
                ))}
                {atLevel.length > shown.length && <li className="more">{fill(t.more, { n: atLevel.length - shown.length })}</li>}
              </ul>
              {unsent.length > 0 && (
                <p className="signal-sub">{fill(unsent.length === 1 ? t.alsoRisk1 : t.alsoRisk, { n: unsent.length, level: t.level[unsentLevel] })}</p>
              )}
              {advice && (
                <p className="signal-advice">
                  <span className="advice-label">{t.whatToDo}.</span> {advice}
                </p>
              )}
            </>
          )}
          <div className="signal-foot">
            {until && <span>{fill(t.until, { when: when(until, lang) })}</span>}
            {first && (
              <>
                <button type="button" className="on-band" onClick={() => setListen((v) => !v)} aria-expanded={listen}>
                  {t.listen}
                </button>
                <a className="on-band" href={`/v1/alerts/${encodeURIComponent(first.alert_id)}/card.svg?lang=${lang}&sequence=${first.sequence}`} target="_blank" rel="noreferrer">
                  {t.card}
                </a>
              </>
            )}
            {!isPast && ageMinutes > STALE_MINUTES && <span className="stale-note">{fill(t.stale, { age: ageText(ageMinutes) })}</span>}
          </div>
          {listen && first && (
            <audio
              className="signal-audio"
              controls
              autoPlay
              src={`/v1/alerts/${encodeURIComponent(first.alert_id)}/audio.wav?lang=${lang}&sequence=${first.sequence}`}
            />
          )}
        </div>
        <Ladder level={level} t={t} />
      </div>
    </section>
  );
}

// --- Your ward ------------------------------------------------------------------------------

function routeText(r, t) {
  if (!r) return "—";
  if (r.status === "no_safe_route") return t.noSafe;
  return `${r.facility_name || "—"}, ${fill(t.byRoad, { km: km(r.distance_m) })}`;
}

function AlertWords({ alert, lang, t }) {
  const [words, setWords] = useState(null);
  const base = `/v1/alerts/${encodeURIComponent(alert.alert_id)}`;
  const q = `lang=${lang}&sequence=${alert.sequence}`;
  useEffect(() => {
    let live = true;
    setWords(null);
    getJson(`${base}/text?${q}`)
      .then((w) => live && setWords(w))
      .catch(() => live && setWords(false));
    return () => {
      live = false;
    };
  }, [base, q]);
  if (words === null) return <p className="muted">…</p>;
  if (!words) return null;
  return (
    <div className="alert-words" lang={lang}>
      <p className="alert-headline">{words.headline}</p>
      {words.until && <p>{words.until}</p>}
      <p>{words.instruction}</p>
      {words.notes.map((n) => (
        <p key={n} className="muted small">
          {n}
        </p>
      ))}
      <audio controls preload="none" src={`${base}/audio.wav?${q}`} aria-label={`${words.headline} (${t.listen})`} />
    </div>
  );
}

function YourWard({ wardId, setWardId, wards, hazard, guide, impact, alerts, official, lang, t, places, problem, oldDay }) {
  const w = wards.find((x) => x.ward_id === wardId);
  const level = w?.severity;
  const m = measure(w, hazard, t);
  const advice =
    guide?.advice?.[hazard]?.[level] ||
    (hazard === "landslide" && RANK[level] >= RANK.yellow ? t.noAdviceLandslide : level === "yellow" ? t.yellowAdvice : t.calmAdvice);
  const mine = impact?.wards?.[0];
  const myAlerts = alerts.filter((a) => a.ward_id === wardId && a.hazard === hazard);
  const myOfficial = (official?.alerts || []).filter((a) => a.wards.includes(wardId));
  const sorted = [...wards].sort((a, b) => (places?.[a.ward_id]?.area || a.ward_id).localeCompare(places?.[b.ward_id]?.area || b.ward_id));
  return (
    <section className="block your-ward" lang={lang}>
      <h2>{t.yourWard}</h2>
      <label className="ward-pick">
        <span className="sr-only">{t.pickWard}</span>
        <select value={wardId || ""} onChange={(e) => setWardId(e.target.value)}>
          <option value="">{t.pickWard}</option>
          {sorted.map((x) => (
            <option key={x.ward_id} value={x.ward_id}>
              {places?.[x.ward_id]?.label || x.name}
            </option>
          ))}
        </select>
      </label>
      {!wardId && <p className="muted">{t.orTap}</p>}
      {problem && <p className="muted">{problem}</p>}
      {w && (
        <>
          {oldDay && <p className="old-day">{fill(t.fromDay, { date: oldDay })}</p>}
          <div className={`ward-status rail-${level || "none"}`}>
            <div>
              <p className="ward-area">{places?.[wardId]?.area || w.name}</p>
              <p className="muted small">{places?.[wardId]?.label || w.name}</p>
            </div>
            <div className="ward-level">
              <Level level={level} t={t} big />
              {m && (
                <p className="small">
                  {m[0]} <strong>{m[1]}</strong>
                </p>
              )}
            </div>
          </div>
          <div className="advice">
            <h3>{t.whatToDo}</h3>
            <p>{advice}</p>
          </div>
          {myAlerts.map((a) => (
            <div key={`${a.alert_id}-${a.sequence}`} className="ward-alert">
              <h3>{t.alertForWard}</h3>
              <AlertWords alert={a} lang={lang} t={t} />
            </div>
          ))}
          {myOfficial.map((a) => (
            <div key={a.identifier} className="ward-official">
              <h3>{t.officialForWard}</h3>
              <p>
                <strong>{a.event || "—"}</strong>, {a.agency || a.sender}. {fill(t.until, { when: when(a.expires, lang) })}
              </p>
            </div>
          ))}
          {mine && (
            <dl className="ward-facts">
              <dt>{t.peopleRisk}</dt>
              <dd>{people(mine.people_at_risk)}</dd>
              <dt>
                <span className="dot" style={{ background: PLACES.shelter }} />
                {t.shelter}
              </dt>
              <dd>{routeText(mine.shelter, t)}</dd>
              <dt>
                <span className="dot" style={{ background: PLACES.hospital }} />
                {t.hospital}
              </dt>
              <dd>{routeText(mine.hospital, t)}</dd>
            </dl>
          )}
        </>
      )}
    </section>
  );
}

// --- Since the last forecast ----------------------------------------------------------------

function Changes({ run, runs, hazard, wards, places, lang, t, onWard }) {
  const [before, setBefore] = useState(null);
  const prev = useMemo(() => {
    if (!run?.valid_from) return null;
    const day = istDay(run.valid_from);
    return (runs || []).find((r) => r.valid_from && istDay(r.valid_from) < day) || null;
  }, [run, runs]);
  useEffect(() => {
    let live = true;
    setBefore(null);
    if (!prev) return undefined;
    getJson(`/v1/wards?hazard=${hazard}&run_id=${encodeURIComponent(prev.run_id)}`)
      .then((d) => live && setBefore(d))
      .catch(() => live && setBefore(false));
    return () => {
      live = false;
    };
  }, [prev, hazard]);

  const was = Object.fromEntries((before?.features || []).map((f) => [f.properties.ward_id, f.properties.severity]));
  const moved = wards
    .filter((w) => was[w.ward_id] && w.severity && was[w.ward_id] !== w.severity)
    .map((w) => ({ id: w.ward_id, from: was[w.ward_id], to: w.severity, up: RANK[w.severity] > RANK[was[w.ward_id]] }))
    .sort((a, b) => Number(b.up) - Number(a.up) || RANK[b.to] - RANK[a.to]);
  const worse = moved.filter((m) => m.up).length;

  return (
    <section className="block changes" lang={lang}>
      <h2>{t.since}</h2>
      {!prev && <p className="muted">{t.noEarlier}</p>}
      {prev && before === null && <p className="muted">…</p>}
      {prev && before && (
        <>
          <p className="muted small">{fill(t.comparedWith, { date: when(prev.valid_from, lang, false) })}</p>
          {moved.length === 0 ? (
            <p>{t.same}</p>
          ) : (
            <>
              <p className="change-count">
                <span className="worse">{fill(t.worse, { n: worse })}</span>
                <span className="better">{fill(t.better, { n: moved.length - worse })}</span>
              </p>
              <ul className="moves">
                {moved.slice(0, 10).map((m) => (
                  <li key={m.id}>
                    <button type="button" onClick={() => onWard(m.id)}>
                      {places?.[m.id]?.area || m.id}
                    </button>
                    <span className="move">
                      <Level level={m.from} t={t} />
                      <span className={m.up ? "arrow up" : "arrow down"} aria-label={m.up ? t.worseWord : t.betterWord}>
                        {m.up ? "▲" : "▼"}
                      </span>
                      <Level level={m.to} t={t} />
                    </span>
                  </li>
                ))}
              </ul>
              {moved.length > 10 && <p className="muted small">{fill(t.more, { n: moved.length - 10 })}</p>}
            </>
          )}
        </>
      )}
    </section>
  );
}

function Official({ official, lang, t }) {
  return (
    <section className="block official" lang={lang}>
      <h2>{t.official}</h2>
      {!official && <p className="muted">{t.officialDown}</p>}
      {official?.alerts?.length === 0 && <p>{t.officialNone}</p>}
      {(official?.alerts || []).map((a) => (
        <article key={a.identifier} className="official-item">
          <p>
            <span className="sw" style={{ background: COLOR[a.colour] || NO_DATA }} />
            <strong>{a.event || "—"}</strong>, {a.agency || a.sender}
          </p>
          <p>{a.headline_local && lang !== "en" ? a.headline_local : a.headline}</p>
          <p className="muted small">
            {fill(t.until, { when: when(a.expires, lang) })}. {a.wards.join(", ")}
          </p>
        </article>
      ))}
      {official?.last_fetch && <p className="muted small">{fill(t.officialChecked, { time: when(official.last_fetch, lang) })}</p>}
    </section>
  );
}

// --- Ask, report, get alerts (Stages 17-19) -------------------------------------------------

function Ask({ lang, t }) {
  const [question, setQuestion] = useState("");
  const [reply, setReply] = useState(null);
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const submit = async (event) => {
    event.preventDefault();
    if (!question.trim()) return;
    setBusy(true);
    setProblem("");
    setReply(null);
    try {
      setReply(await getJson(`/v1/ask?lang=${lang}&q=${encodeURIComponent(question.trim())}`));
    } catch (e) {
      setProblem(e.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="block" lang={lang}>
      <h2>{t.askTitle}</h2>
      <form className="ask-form" onSubmit={submit}>
        <input type="text" value={question} maxLength={500} placeholder={t.askHint} aria-label={t.askTitle} onChange={(e) => setQuestion(e.target.value)} />
        <button type="submit" className="primary" disabled={busy}>
          {busy ? "…" : t.ask}
        </button>
      </form>
      {problem && <p className="error">{problem}</p>}
      {reply && (
        <div className="answer" lang={reply.language}>
          <p>{reply.text}</p>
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

function deviceToken() {
  try {
    let tok = localStorage.getItem("hazardlens-device");
    if (!tok) {
      const bytes = crypto.getRandomValues(new Uint8Array(18));
      tok = btoa(String.fromCharCode(...bytes)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
      localStorage.setItem("hazardlens-device", tok);
    }
    return tok;
  } catch {
    return (window.__hzdToken ||= Array.from(crypto.getRandomValues(new Uint8Array(18)), (b) => b.toString(16).padStart(2, "0")).join(""));
  }
}

function ReportForm({ lang, t, clicked, onSent }) {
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
    if (photo && photo.size > 5 * 1024 * 1024) return setStatus(t.photoBig);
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
      setStatus(fill(t.reportSaved, { ward: body.ward_id }));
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
    <section className="block" lang={lang}>
      <h2>{t.reportTitle}</h2>
      <div className="row">
        <button type="button" onClick={locate}>
          {t.gps}
        </button>
        <span className="muted small">{where ? `${where.lat.toFixed(4)}, ${where.lon.toFixed(4)} (${where.how === "gps" ? "GPS" : t.mapPoint})` : t.orTapMap}</span>
      </div>
      <div className="row choice">
        <button type="button" aria-pressed={flooding === true} onClick={() => setFlooding(true)}>
          {t.yes}
        </button>
        <button type="button" aria-pressed={flooding === false} onClick={() => setFlooding(false)}>
          {t.no}
        </button>
      </div>
      {flooding && (
        <>
          <div className="row" role="group" aria-label={t.waterLevel}>
            {t.levels.map(([cm, label]) => (
              <button key={cm} type="button" className="chip" aria-pressed={level === cm} onClick={() => setLevel(cm)}>
                {label}
              </button>
            ))}
          </div>
          <label className="small file">
            {t.photo} <input type="file" accept="image/jpeg,image/png,image/webp" capture="environment" onChange={(e) => setPhoto(e.target.files?.[0] || null)} />
          </label>
          <textarea value={note} maxLength={500} placeholder={t.note} onChange={(e) => setNote(e.target.value)} />
        </>
      )}
      <button type="button" className="primary" disabled={busy || !where || flooding === null} onClick={send}>
        {busy ? "…" : t.send}
      </button>
      {status && <p className="muted small">{status}</p>}
    </section>
  );
}

function vapidBytes(key) {
  const b64 = (key + "=".repeat((4 - (key.length % 4)) % 4)).replace(/-/g, "+").replace(/_/g, "/");
  return Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
}

function PushAlerts({ wardId, places, wards, lang, t }) {
  const supported = "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
  const [ward, setWard] = useState(wardId || "");
  const [consent, setConsent] = useState(false);
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (wardId) setWard(wardId);
  }, [wardId]);
  const subscribe = async () => {
    setBusy(true);
    setStatus("");
    try {
      if ((await Notification.requestPermission()) !== "granted") throw new Error(t.pushBlocked);
      const reg = await navigator.serviceWorker.register("/sw.js");
      await navigator.serviceWorker.ready;
      const { public_key } = await getJson("/v1/push/key");
      const sub = (await reg.pushManager.getSubscription()) || (await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: vapidBytes(public_key) }));
      const resp = await fetch("/v1/push/subscribe", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ subscription: sub.toJSON(), wards: [ward], lang, consent }),
      });
      const body = await resp.json();
      if (!resp.ok) throw new Error(body.detail || `${resp.status}`);
      setStatus(fill(t.pushOn, { ward: places?.[ward]?.area || ward }));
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
        await fetch("/v1/push/unsubscribe", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ endpoint: sub.endpoint }) });
        await sub.unsubscribe();
      }
      setStatus(t.pushOff);
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="block" lang={lang}>
      <h2>{t.pushTitle}</h2>
      {!supported ? (
        <p className="muted">{t.pushNo}</p>
      ) : (
        <>
          <select value={ward} onChange={(e) => setWard(e.target.value)} aria-label={t.pickWard}>
            <option value="">{t.pickWard}</option>
            {[...wards]
              .sort((a, b) => (places?.[a.ward_id]?.area || a.ward_id).localeCompare(places?.[b.ward_id]?.area || b.ward_id))
              .map((w) => (
                <option key={w.ward_id} value={w.ward_id}>
                  {places?.[w.ward_id]?.label || w.name}
                </option>
              ))}
          </select>
          <label className="consent small">
            <input type="checkbox" checked={consent} onChange={(e) => setConsent(e.target.checked)} /> {t.pushConsent}
          </label>
          <div className="row">
            <button type="button" className="primary" disabled={busy || !ward || !consent} onClick={subscribe}>
              {t.subscribe}
            </button>
            <button type="button" disabled={busy} onClick={unsubscribe}>
              {t.stop}
            </button>
          </div>
          {status && <p className="muted small">{status}</p>}
        </>
      )}
    </section>
  );
}

// --- All wards, about this forecast ---------------------------------------------------------

function WardTable({ wards, impact, hazard, places, lang, t, wardId, onWard }) {
  const score = (w) => (hazard === "flood" ? w.probability : w.value) ?? -Infinity;
  const ranked = [...wards].sort((a, b) => (RANK[b.severity] ?? -1) - (RANK[a.severity] ?? -1) || score(b) - score(a));
  const impactOf = Object.fromEntries((impact?.wards || []).map((w) => [w.ward_id, w]));
  return (
    <section className="block wide" lang={lang}>
      <h2>{t.allWards}</h2>
      <div className="table-wrap">
        <table className="wards">
          <thead>
            <tr>
              <th>{t.colWard}</th>
              <th>{t.colLevel}</th>
              <th className="num">{t.colValue[hazard]}</th>
              <th className="num">{t.peopleRisk}</th>
            </tr>
          </thead>
          <tbody>
            {ranked.map((w) => {
              const m = measure(w, hazard, t);
              return (
                <tr key={w.ward_id} className={w.ward_id === wardId ? "current" : undefined}>
                  <td>
                    <button type="button" className="link" onClick={() => onWard(w.ward_id)}>
                      {places?.[w.ward_id]?.area || w.name}
                    </button>{" "}
                    <span className="muted small">{w.name}</span>
                  </td>
                  <td>
                    <Level level={w.severity} t={t} />
                  </td>
                  <td className="num">{m ? m[1] : "—"}</td>
                  <td className="num">{people(impactOf[w.ward_id]?.people_at_risk)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function About({ run, runs, runId, setRunId, hazard, warnings, lang, t, onPast, ageMinutes, disclaimer, guide }) {
  return (
    <section className="block wide about" lang={lang}>
      <h2>{t.about}</h2>
      <div className="about-grid">
        <div>
          <label className="field">
            {t.run}
            <select value={runId} onChange={(e) => setRunId(e.target.value)}>
              <option value="">{t.current}</option>
              {runs.map((r) => (
                <option key={r.run_id} value={r.run_id}>
                  {r.valid_from ? when(r.valid_from, lang, false) : "?"}, {r.rain_source}
                  {r.is_test ? ", TEST" : ""}
                </option>
              ))}
            </select>
          </label>
          <p className="past">
            {t.past}:{" "}
            {HAZARDS.map((h) => (
              <button key={h} type="button" className="link" onClick={() => onPast(h)}>
                {t.events[h]}
              </button>
            ))}
          </p>
          {run && (
            <dl className="facts">
              <dt>{t.validFor}</dt>
              <dd>{when(run.valid_from, lang, false)}</dd>
              <dt>{t.source}</dt>
              <dd>{run.rain_source}</dd>
              <dt>{t.age}</dt>
              <dd className={ageMinutes > STALE_MINUTES ? "stale" : undefined}>
                {ageText(ageMinutes)} ({when(run.data_time, lang)})
              </dd>
              <dt>{t.issued}</dt>
              <dd>{when(run.issued_at, lang)}</dd>
              <dt>{t.model}</dt>
              <dd>{run.model}</dd>
            </dl>
          )}
          {run?.note && hazard !== "flood" && <p className="muted small">{run.note}</p>}
        </div>
        <div>
          {warnings.length > 0 && (
            <ul className="notes">
              {warnings.map((w) => (
                <li key={w}>{w}</li>
              ))}
            </ul>
          )}
          {guide?.unreviewed && <p className="muted small">{guide.unreviewed}</p>}
          <p className="muted small">{disclaimer}</p>
        </div>
      </div>
    </section>
  );
}

function MapKey({ t }) {
  return (
    <div className="map-key" aria-hidden="true">
      {[...LEVELS].reverse().map((l) => (
        <span key={l}>
          <i style={{ background: COLOR[l] }} />
          {t.level[l]}
        </span>
      ))}
      <span>
        <i className="ring" style={{ borderColor: OFFICIAL }} />
        {t.keyOfficial}
      </span>
      <span>
        <i className="pin" style={{ background: "#1e63b5" }} />
        {t.keyReport}
      </span>
    </div>
  );
}

// --- The page -------------------------------------------------------------------------------

export default function App() {
  const mapBox = useRef(null);
  const [ready, setReady] = useState(null);
  const params = new URLSearchParams(location.search);
  const [lang, setLang] = useState(() => {
    const asked = params.get("lang");
    return LANGS.some((l) => l.code === asked) ? asked : remembered("hazardlens-lang", "en", (v) => LANGS.some((l) => l.code === v));
  });
  const [hazard, setHazard] = useState(() => (HAZARDS.includes(params.get("hazard")) ? params.get("hazard") : "flood"));
  const [runId, setRunId] = useState(() => params.get("run") || "");
  const [wardId, setWardIdRaw] = useState(() => remembered("hazardlens-ward", ""));
  const [data, setData] = useState(null);
  const [runs, setRuns] = useState([]);
  const [impact, setImpact] = useState(null);
  const [wardImpact, setWardImpact] = useState(null);
  const [ours, setOurs] = useState(null);
  const [official, setOfficial] = useState(null);
  const [guide, setGuide] = useState(null);
  const [tabs, setTabs] = useState({});
  const [error, setError] = useState("");
  const [clicked, setClicked] = useState(null);
  const [pickProblem, setPickProblem] = useState("");
  const [pending, setPending] = useState(null); // a past event waiting for its run list
  const [reportsTick, setReportsTick] = useState(0);
  const [now, setNow] = useState(Date.now());
  const t = T[lang];

  const setWardId = useCallback((id) => {
    setWardIdRaw(id);
    remember("hazardlens-ward", id);
  }, []);

  useEffect(() => {
    remember("hazardlens-lang", lang);
    document.documentElement.lang = lang;
    document.title = `HazardLens: ${t.titleHazard}`;
  }, [lang, t]);

  useEffect(() => {
    const url = new URL(location.href);
    runId ? url.searchParams.set("run", runId) : url.searchParams.delete("run");
    hazard !== "flood" ? url.searchParams.set("hazard", hazard) : url.searchParams.delete("hazard");
    lang !== "en" ? url.searchParams.set("lang", lang) : url.searchParams.delete("lang");
    history.replaceState(null, "", url);
  }, [runId, hazard, lang]);

  useEffect(() => {
    getJson(`/v1/guidance?lang=${lang}`).then(setGuide).catch(() => setGuide(null));
  }, [lang]);

  const load = useCallback(async () => {
    try {
      const q = new URLSearchParams({ hazard });
      if (runId) q.set("run_id", runId);
      const [runList, wards, ppl] = await Promise.all([
        getJson(`/v1/runs?hazard=${hazard}&limit=60`),
        getJson(`/v1/wards?${q}`),
        getJson(`/v1/impact?${q}`).catch(() => null),
      ]);
      setRuns(runList);
      setData(wards);
      setImpact(ppl);
      setError("");
    } catch (e) {
      setError(e.message);
    }
  }, [runId, hazard]);

  useEffect(() => {
    load();
    const timer = setInterval(load, REFRESH_MS);
    return () => clearInterval(timer);
  }, [load]);

  // The worst level today for each hazard, for the tabs.
  useEffect(() => {
    const loadTabs = () =>
      Promise.all(
        HAZARDS.map((h) =>
          getJson(`/v1/wards?hazard=${h}`)
            .then((d) => [
              h,
              d.run?.valid_to && new Date(d.run.valid_to).getTime() < Date.now()
                ? null
                : worstOf(d.features.map((f) => f.properties.severity)),
            ])
            .catch(() => [h, null]),
        ),
      ).then((pairs) => setTabs(Object.fromEntries(pairs)));
    loadTabs();
    const timer = setInterval(loadTabs, REFRESH_MS);
    return () => clearInterval(timer);
  }, []);

  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 60 * 1000);
    return () => clearInterval(timer);
  }, []);

  // A past event: once its hazard's runs are loaded, open the run for that day.
  useEffect(() => {
    if (!pending || pending.hazard !== hazard || !runs.length) return;
    const found = runs.find((r) => r.valid_from && istDay(r.valid_from) === pending.day && PAST_SOURCES.includes(r.rain_source));
    setPending(null);
    if (found) setRunId(found.run_id);
  }, [pending, hazard, runs]);

  const switchHazard = (next) => {
    if (next === hazard) return;
    setHazard(next);
    setRunId("");
    setWardImpact(null);
  };
  const openPast = (h) => {
    setPending({ hazard: h, day: PAST[h] });
    if (h !== hazard) {
      setHazard(h);
      setWardImpact(null);
    }
    setRunId("");
  };

  const run = data?.run;
  // Alerts in force: now, or for a past run during the day it was for.
  const at = runId && run?.valid_from ? new Date(new Date(run.valid_from).getTime() + 12 * 3600 * 1000).toISOString() : "";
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

  // The map, once.
  useEffect(() => {
    const m = new maplibregl.Map({
      container: mapBox.current,
      center: [72.87, 19.08],
      zoom: 10.1,
      attributionControl: { compact: true },
      style: {
        version: 8,
        glyphs: "https://demotiles.maplibre.org/font/{fontstack}/{range}.pbf",
        sources: {
          base: { type: "raster", tiles: [TILES], tileSize: 256, attribution: "© OpenStreetMap contributors" },
        },
        // The base map is greyed out so that only the risk colours stand out.
        layers: [{ id: "base", type: "raster", source: "base", paint: { "raster-saturation": -0.75, "raster-contrast": -0.15, "raster-brightness-min": 0.12 } }],
      },
    });
    m.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
    m.on("load", () => {
      m.addSource("wards", { type: "geojson", data: EMPTY });
      m.addLayer({
        id: "ward-fill",
        type: "fill",
        source: "wards",
        paint: {
          "fill-color": ["match", ["get", "severity"], ...LEVELS.flatMap((l) => [l, COLOR[l]]), NO_DATA],
          "fill-opacity": ["match", ["get", "severity"], "green", 0.28, 0.55],
        },
      });
      m.addLayer({ id: "ward-line", type: "line", source: "wards", paint: { "line-color": "#ffffff", "line-width": 1.2 } });
      m.addLayer({
        id: "official-line",
        type: "line",
        source: "wards",
        filter: ["in", ["get", "ward_id"], ["literal", []]],
        paint: { "line-color": OFFICIAL, "line-width": 3, "line-dasharray": [2, 1] },
      });
      m.addLayer({
        id: "ward-focus",
        type: "line",
        source: "wards",
        filter: ["==", ["get", "ward_id"], ""],
        paint: { "line-color": "#0e1f2e", "line-width": 3.5 },
      });
      m.addLayer({
        id: "ward-label",
        type: "symbol",
        source: "wards",
        layout: { "text-field": ["get", "ward_id"], "text-font": ["Open Sans Semibold"], "text-size": 11 },
        paint: { "text-color": "#0e1f2e", "text-halo-color": "#ffffff", "text-halo-width": 1.6 },
      });
      m.addSource("routes", { type: "geojson", data: EMPTY });
      const unsafe = ["==", ["get", "status"], "no_safe_route"];
      m.addLayer({
        id: "route-line",
        type: "line",
        source: "routes",
        filter: ["!", unsafe],
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": ["match", ["get", "kind"], "hospital", PLACES.hospital, PLACES.shelter], "line-width": 4 },
      });
      m.addLayer({ id: "route-unsafe", type: "line", source: "routes", filter: unsafe, paint: { "line-color": UNSAFE, "line-width": 4, "line-dasharray": [1, 1.5] } });
      m.addSource("facilities", { type: "geojson", data: EMPTY });
      m.addLayer({
        id: "facility-dot",
        type: "circle",
        source: "facilities",
        minzoom: 12,
        paint: {
          "circle-radius": ["interpolate", ["linear"], ["zoom"], 12, 2.5, 16, 6],
          "circle-color": ["match", ["get", "group"], "hospital", PLACES.hospital, PLACES.shelter],
          "circle-stroke-color": "#ffffff",
          "circle-stroke-width": 1,
        },
      });
      m.addSource("reports", { type: "geojson", data: EMPTY });
      m.addLayer({
        id: "report-dot",
        type: "circle",
        source: "reports",
        paint: {
          "circle-radius": ["interpolate", ["linear"], ["zoom"], 10, 3.5, 16, 8],
          "circle-color": ["case", ["get", "flooding"], "#1e63b5", "#2e7d4f"],
          "circle-stroke-color": "#ffffff",
          "circle-stroke-width": 1.5,
        },
      });
      m.on("mouseenter", "ward-fill", () => (m.getCanvas().style.cursor = "pointer"));
      m.on("mouseleave", "ward-fill", () => (m.getCanvas().style.cursor = ""));
      setReady(m);
    });
    return () => m.remove();
  }, []);

  useEffect(() => {
    if (ready && data) ready.getSource("wards").setData(data);
  }, [ready, data]);

  const outdated = !runId && Boolean(data?.run?.valid_to) && new Date(data.run.valid_to).getTime() < now;
  useEffect(() => {
    if (!ready) return;
    ready.setPaintProperty("ward-fill", "fill-opacity", outdated ? 0.12 : ["match", ["get", "severity"], "green", 0.28, 0.55]);
  }, [ready, outdated]);

  useEffect(() => {
    if (ready) ready.setFilter("ward-focus", ["==", ["get", "ward_id"], wardId || ""]);
  }, [ready, wardId]);

  // Tapping the map asks which ward the point is in (GET /v1/risk).
  useEffect(() => {
    if (!ready) return undefined;
    const onClick = async (e) => {
      const { lat, lng } = e.lngLat;
      setClicked({ lat, lon: lng });
      try {
        const found = await getJson(`/v1/risk?lat=${lat.toFixed(5)}&lon=${lng.toFixed(5)}&hazard=${hazard}`);
        setPickProblem("");
        setWardId(found.ward_id);
      } catch (err) {
        setPickProblem(err.message);
      }
    };
    ready.on("click", onClick);
    return () => ready.off("click", onClick);
  }, [ready, hazard, setWardId]);

  useEffect(() => {
    if (!ready) return undefined;
    const loadReports = () =>
      getJson("/v1/reports?hours=24")
        .then((r) => ready.getSource("reports").setData(r))
        .catch(() => {});
    loadReports();
    const timer = setInterval(loadReports, REFRESH_MS);
    return () => clearInterval(timer);
  }, [ready, reportsTick]);

  useEffect(() => {
    if (!ready) return;
    getJson("/v1/facilities")
      .then((f) => ready.getSource("facilities").setData(f))
      .catch(() => {});
  }, [ready]);

  useEffect(() => {
    if (!wardId) {
      setWardImpact(null);
      return undefined;
    }
    let live = true;
    const q = new URLSearchParams({ hazard });
    if (runId) q.set("run_id", runId);
    getJson(`/v1/wards/${encodeURIComponent(wardId)}/impact?${q}`)
      .then((d) => live && setWardImpact(d))
      .catch(() => live && setWardImpact(null));
    return () => {
      live = false;
    };
  }, [wardId, runId, hazard]);

  useEffect(() => {
    if (ready) ready.getSource("routes").setData(wardImpact?.routes || EMPTY);
  }, [ready, wardImpact]);

  const officialWards = [...new Set((official?.alerts || []).flatMap((a) => a.wards))].join(",");
  useEffect(() => {
    if (ready) ready.setFilter("official-line", ["in", ["get", "ward_id"], ["literal", officialWards ? officialWards.split(",") : []]]);
  }, [ready, officialWards]);

  const wards = (data?.features || []).map((f) => f.properties);
  const alerts = ours?.alerts || [];
  const places = guide?.places;
  const ageMinutes = run ? Math.max(0, Math.floor((now - new Date(run.data_time)) / 60000)) : null;
  const warnings = [...(data?.warnings || []).filter((w) => !/^\w+ risk (RED|ORANGE):/.test(w)), ...(impact?.warnings || [])];

  const focusWard = (id) => {
    setWardId(id);
    document.getElementById("your-ward")?.scrollIntoView({ behavior: "smooth", block: "start" });
  };

  return (
    <div className="page" lang={lang}>
      <header className="top">
        <a className="wordmark" href="/" aria-label="HazardLens">
          Hazard<span>Lens</span>
        </a>
        <nav className="hazards" aria-label={t.hazardNav}>
          {HAZARDS.map((h) => (
            <button key={h} type="button" aria-pressed={h === hazard} onClick={() => switchHazard(h)}>
              <span className={`tab-dot dot-${tabs[h] || "none"}`} aria-hidden="true" />
              {t.hazard[h]}
              <span className="sr-only">: {tabs[h] ? t.level[tabs[h]] : "—"}</span>
            </button>
          ))}
        </nav>
        <div className="langs" role="group" aria-label="Language">
          {LANGS.map((l) => (
            <button key={l.code} type="button" lang={l.code} aria-pressed={l.code === lang} onClick={() => setLang(l.code)}>
              {l.label}
            </button>
          ))}
        </div>
      </header>

      {error ? (
        <section className="signal signal-none">
          <div className="signal-inner">
            <div className="signal-main">
              <h1 className="signal-head">{fill(t.error, { msg: error })}</h1>
            </div>
          </div>
        </section>
      ) : !data ? (
        <section className="signal signal-none">
          <div className="signal-inner">
            <p className="signal-sub">{t.loading}</p>
          </div>
        </section>
      ) : !runId && run?.valid_to && new Date(run.valid_to).getTime() < now ? (
        // The newest run is for a day already over: never sound an alarm from it.
        <section className="signal signal-none" role="status">
          <div className="signal-inner">
            <div className="signal-main">
              {run.is_test && (
                <div className="signal-tags">
                  <span className="tag-test">{t.testBand}</span>
                </div>
              )}
              <h1 className="signal-head">{t.noToday[hazard]}</h1>
              <p className="signal-sub">{fill(t.newestIs, { date: when(run.valid_from, lang, false) })}</p>
              <div className="signal-foot">
                <button type="button" className="on-band" onClick={() => setRunId(run.run_id)}>
                  {t.openIt}
                </button>
              </div>
            </div>
          </div>
        </section>
      ) : (
        <Signal hazard={hazard} wards={wards} alerts={alerts} guide={guide} run={run} places={places} lang={lang} t={t} onWard={focusWard} ageMinutes={ageMinutes} isPast={Boolean(runId)} />
      )}

      {runId && run && (
        <p className="past-banner" lang={lang}>
          {fill(t.showingPast, { date: when(run.valid_from, lang, false) })}{" "}
          <button type="button" className="link" onClick={() => setRunId("")}>
            {t.backToLatest}
          </button>
        </p>
      )}

      <main className="main">
        <div className="map-col">
          <div className="map-frame">
            <div ref={mapBox} className="map" role="region" aria-label={t.mapHint} />
            <MapKey t={t} />
          </div>
          <p className="muted small map-hint">{t.mapHint}</p>
        </div>
        <div className="side" id="your-ward">
          <YourWard
            wardId={wardId}
            setWardId={setWardId}
            wards={wards}
            hazard={hazard}
            guide={guide}
            impact={wardImpact}
            alerts={alerts}
            official={official}
            lang={lang}
            t={t}
            places={places}
            problem={pickProblem}
            oldDay={outdated || runId ? when(run?.valid_from, lang, false) : null}
          />
          <Changes run={run} runs={runs} hazard={hazard} wards={wards} places={places} lang={lang} t={t} onWard={focusWard} />
          <Official official={official} lang={lang} t={t} />
        </div>
      </main>

      <div className="tools">
        <Ask lang={lang} t={t} />
        <ReportForm lang={lang} t={t} clicked={clicked} onSent={() => setReportsTick((n) => n + 1)} />
        <PushAlerts wardId={wardId} places={places} wards={wards} lang={lang} t={t} />
      </div>

      <div className="lower">
        <WardTable wards={wards} impact={impact} hazard={hazard} places={places} lang={lang} t={t} wardId={wardId} onWard={focusWard} />
        <About
          run={run}
          runs={runs}
          runId={runId}
          setRunId={setRunId}
          hazard={hazard}
          warnings={warnings}
          lang={lang}
          t={t}
          onPast={openPast}
          ageMinutes={ageMinutes}
          disclaimer={data?.disclaimer}
          guide={guide}
        />
      </div>

      <footer className="foot" lang={lang}>
        <p>
          <strong>{guide?.emergency || "Emergency 112 · BMC disaster helpline 1916"}</strong>
        </p>
        <p className="muted small">{guide?.official}</p>
      </footer>
    </div>
  );
}
