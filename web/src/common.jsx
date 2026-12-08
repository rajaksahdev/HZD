// Pieces both pages use: level colours, the base map, fetch and number helpers.
import maplibregl from "maplibre-gl";

// Levels. Flood bands match SEVERITY_BANDS in models/risk.py; heat bands are the ERA5 1991-2020
// percentiles (models/heat.py); landslide bands the three-day rain of catalogued landslides
// (models/landslide_risk.py). Alerts go out from orange (Stage 13) for flood and heat.
export const LEVELS = ["green", "yellow", "orange", "red"];
export const RANK = { green: 0, yellow: 1, orange: 2, red: 3 };
export const COLOR = { red: "#d32f2f", orange: "#ef6c00", yellow: "#f2b600", green: "#2e7d4f" };
export const NO_DATA = "#9aa5ad";
export const EMPTY = { type: "FeatureCollection", features: [] };
export const TILES =
  import.meta.env.VITE_TILE_URL || "https://tile.openstreetmap.org/{z}/{x}/{y}.png";

const locale = (lang) => `${lang}-IN-u-nu-latn`;
export const when = (iso, lang, time = true) =>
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
export const people = (n) =>
  n == null ? "—" : n >= 100000 ? `${(n / 100000).toFixed(1)} lakh` : n.toLocaleString("en-IN");

export async function getJson(url) {
  const resp = await fetch(url);
  const body = await resp.json().catch(() => ({}));
  if (!resp.ok) throw new Error(body.detail || `${resp.status} from ${url}`);
  return body;
}

export function remembered(key, fallback, ok = () => true) {
  try {
    const v = localStorage.getItem(key);
    return v && ok(v) ? v : fallback;
  } catch {
    return fallback;
  }
}
export function remember(key, value) {
  try {
    if (value) localStorage.setItem(key, value);
    else localStorage.removeItem(key);
  } catch {
    /* private mode: nothing kept */
  }
}

export function Level({ level, t, big = false }) {
  const l = level in RANK ? level : null;
  return (
    <span className={`level level-${l || "none"}${big ? " level-big" : ""}`}>
      {l ? t.level[l] : "—"}
    </span>
  );
}

// A map on the greyed-out OpenStreetMap base, so that only the risk colours stand out.
export function baseMap(container, view) {
  const m = new maplibregl.Map({
    container,
    ...view,
    attributionControl: { compact: true },
    style: {
      version: 8,
      glyphs: "https://demotiles.maplibre.org/font/{fontstack}/{range}.pbf",
      sources: {
        base: { type: "raster", tiles: [TILES], tileSize: 256, attribution: "© OpenStreetMap contributors" },
      },
      layers: [{ id: "base", type: "raster", source: "base", paint: { "raster-saturation": -0.75, "raster-contrast": -0.15, "raster-brightness-min": 0.12 } }],
    },
  });
  m.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
  return m;
}

// The area switch above both pages: Mumbai's live wards, then the packs with past events only.
export function AreaBar({ areas, area, setArea, t, view, setView }) {
  if (!areas?.length) return null;
  return (
    <nav className="areas" aria-label={t.areaNav}>
      <span className="areas-label">{t.areaNav}</span>
      {areas.map((a) => (
        <button key={a.name} type="button" aria-pressed={a.name === area} onClick={() => setArea(a.name)} title={a.title}>
          {t.areaShort[a.name] || a.title}
          <span className={a.live ? "area-tag live" : "area-tag"}>{a.live ? t.areaLive : t.areaPast}</span>
        </button>
      ))}
      {setView && (
        <span className="views" role="group" aria-label={t.viewNav || "View"}>
          {["map", "command"].map((v) => (
            <button key={v} type="button" aria-pressed={view === v} onClick={() => setView(v)}>
              {(t.viewName || { map: "Map", command: "Command center" })[v]}
            </button>
          ))}
        </span>
      )}
    </nav>
  );
}
