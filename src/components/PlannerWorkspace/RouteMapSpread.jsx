import { useEffect, useMemo, useRef, useState } from "react";
import {
  LngLatBounds,
  Map as MapLibreMap,
  Marker as MapLibreMarker,
  setWorkerUrl,
} from "maplibre-gl";
import maplibreWorkerUrl from "maplibre-gl/dist/maplibre-gl-worker.mjs?url";
import "maplibre-gl/dist/maplibre-gl.css";
import { HandNote } from "./ScrapbookPrimitives.jsx";

if (typeof setWorkerUrl === "function" && maplibreWorkerUrl) {
  setWorkerUrl(maplibreWorkerUrl);
}

const API_BASE_URL = (
  import.meta.env.VITE_API_BASE_URL || "http://localhost:8000"
)
  .trim()
  .replace(/\/+$/, "");

const CARTO_API_KEY = (import.meta.env.VITE_CARTO_API_KEY || "").trim();

function withCartoKey(url) {
  if (!CARTO_API_KEY || !url) return url;
  if (/[?&]key=/.test(url)) return url;
  const separator = url.includes("?") ? "&" : "?";
  return `${url}${separator}key=${encodeURIComponent(CARTO_API_KEY)}`;
}

const CARTO_POSITRON_GL_STYLE = withCartoKey(
  "https://basemaps.cartocdn.com/gl/positron-gl-style/style.json"
);

const RASTER_FALLBACK_STYLE = {
  version: 8,
  sources: {
    "carto-light": {
      type: "raster",
      tiles: [
        withCartoKey(
          "https://a.basemaps.cartocdn.com/rastertiles/light_all/{z}/{x}/{y}@2x.png"
        ),
        withCartoKey(
          "https://b.basemaps.cartocdn.com/rastertiles/light_all/{z}/{x}/{y}@2x.png"
        ),
        withCartoKey(
          "https://c.basemaps.cartocdn.com/rastertiles/light_all/{z}/{x}/{y}@2x.png"
        ),
      ],
      tileSize: 512,
      attribution: "© OpenStreetMap contributors © CARTO",
    },
  },
  layers: [
    {
      id: "carto-light-layer",
      type: "raster",
      source: "carto-light",
      paint: {
        "raster-saturation": -0.85,
        "raster-contrast": -0.05,
      },
    },
  ],
};

const geocodeCache = new Map();

function haversineKm(a, b) {
  if (!a || !b) return null;
  const toRad = (deg) => (deg * Math.PI) / 180;
  const R = 6371;
  const dLat = toRad(b.lat - a.lat);
  const dLon = toRad(b.lon - a.lon);
  const lat1 = toRad(a.lat);
  const lat2 = toRad(b.lat);
  const h =
    Math.sin(dLat / 2) ** 2 +
    Math.cos(lat1) * Math.cos(lat2) * Math.sin(dLon / 2) ** 2;
  return 2 * R * Math.asin(Math.min(1, Math.sqrt(h)));
}

function formatLegEstimate(pointA, pointB) {
  const km = haversineKm(pointA, pointB);
  if (km == null || !Number.isFinite(km)) return "Short hop";
  if (km < 1.8) {
    const mins = Math.max(4, Math.round((km / 4.5) * 60));
    return `~${mins} min walk`;
  }
  const mins = Math.max(8, Math.round((km / 22) * 60) + 4);
  return `~${mins} min transit · ${km.toFixed(1)} km`;
}

function restyleToMonochromePaper(map) {
  try {
    const layers = map.getStyle()?.layers || [];
    for (const layer of layers) {
      if (layer.type === "background") {
        map.setPaintProperty(layer.id, "background-color", "#F6F5F2");
      } else if (layer.type === "fill") {
        if (/water/i.test(layer.id)) {
          map.setPaintProperty(layer.id, "fill-color", "#E6E8EB");
        } else if (/park|landcover|wood|grass/i.test(layer.id)) {
          map.setPaintProperty(layer.id, "fill-color", "#ECEEE9");
        } else if (/building/i.test(layer.id)) {
          map.setPaintProperty(layer.id, "fill-color", "#EAE8E3");
        }
      } else if (
        layer.type === "line" &&
        /road|highway|street|rail/i.test(layer.id)
      ) {
        map.setPaintProperty(layer.id, "line-color", "#DCDAD4");
      }
    }
  } catch {
    // Keep base Positron style if a layer rejects paint overrides
  }
}

function addRouteOverlay(map, points) {
  if (!map || points.length < 2) return;
  try {
    if (map.getSource("sb-pencil-route")) {
      return;
    }
    map.addSource("sb-pencil-route", {
      type: "geojson",
      data: {
        type: "Feature",
        geometry: {
          type: "LineString",
          coordinates: points.map((pt) => [pt.lon, pt.lat]),
        },
      },
    });

    map.addLayer({
      id: "sb-pencil-route-line",
      type: "line",
      source: "sb-pencil-route",
      layout: {
        "line-join": "round",
        "line-cap": "round",
      },
      paint: {
        "line-color": "#2C2A27",
        "line-width": 2.4,
        "line-dasharray": [2, 2.5],
        "line-opacity": 0.72,
      },
    });
  } catch {
    // Ignore if style is mid-swap
  }
}

export default function RouteMapSpread({
  destination,
  stops,
  places,
  onSelectPlace,
}) {
  const mapContainerRef = useRef(null);
  const mapInstanceRef = useRef(null);
  const placesRef = useRef(places);
  const onSelectPlaceRef = useRef(onSelectPlace);
  placesRef.current = places;
  onSelectPlaceRef.current = onSelectPlace;
  const [points, setPoints] = useState([]);
  const [loading, setLoading] = useState(false);
  const [mapFailed, setMapFailed] = useState(false);

  const stopNames = useMemo(() => {
    if (Array.isArray(stops) && stops.length > 0) {
      return stops.filter((s) => typeof s === "string" && s.trim()).slice(0, 8);
    }
    if (Array.isArray(places) && places.length > 0) {
      return places
        .map((p) => p?.title || p?.name)
        .filter((s) => typeof s === "string" && s.trim())
        .slice(0, 8);
    }
    return [];
  }, [stops, places]);

  const cacheKey = `${(destination || "").toLowerCase()}::${stopNames
    .map((n) => n.toLowerCase())
    .join("|")}`;

  useEffect(() => {
    if (stopNames.length === 0) {
      setPoints([]);
      return undefined;
    }
    if (geocodeCache.has(cacheKey)) {
      setPoints(geocodeCache.get(cacheKey));
      return undefined;
    }

    let cancelled = false;
    setLoading(true);

    fetch(`${API_BASE_URL}/api/planner/geocode`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        names: stopNames,
        near: destination || undefined,
      }),
    })
      .then(async (res) => {
        if (!res.ok) return [];
        const payload = await res.json();
        const rawPoints = payload?.data?.points ?? payload?.points ?? [];
        return Array.isArray(rawPoints)
          ? rawPoints.filter(
              (pt) =>
                typeof pt?.lat === "number" &&
                typeof pt?.lon === "number" &&
                Number.isFinite(pt.lat) &&
                Number.isFinite(pt.lon)
            )
          : [];
      })
      .catch(() => [])
      .then((resolved) => {
        // Only cache non-empty results so transient network errors can recover
        if (resolved.length > 0) {
          geocodeCache.set(cacheKey, resolved);
        }
        if (!cancelled) {
          setPoints(resolved);
          setLoading(false);
        }
      });

    return () => {
      cancelled = true;
    };
  }, [cacheKey, destination, stopNames]);

  const pointsKey = useMemo(
    () => points.map((pt) => `${pt.name}:${pt.lat.toFixed(5)},${pt.lon.toFixed(5)}`).join("|"),
    [points]
  );

  useEffect(() => {
    const container = mapContainerRef.current;
    if (!container || points.length === 0) return undefined;

    const MapCtor = MapLibreMap;
    const MarkerCtor = MapLibreMarker;
    const BoundsCtor = LngLatBounds;

    if (!MapCtor || !MarkerCtor || !BoundsCtor) {
      setMapFailed(true);
      return undefined;
    }

    let map;
    let usedFallbackStyle = false;
    let resizeObserver = null;
    const markers = [];
    setMapFailed(false);

    const mountMarkersAndBounds = () => {
      markers.forEach((m) => m.remove());
      markers.length = 0;

      const bounds = new BoundsCtor();
      points.forEach((pt, idx) => {
        bounds.extend([pt.lon, pt.lat]);
        const pinEl = document.createElement("button");
        pinEl.type = "button";
        pinEl.className = "sb-map-pin";
        pinEl.textContent = String(idx + 1);
        pinEl.title = pt.name;
        pinEl.setAttribute("aria-label", `Stop ${idx + 1}: ${pt.name}`);

        const matchedPlace = (placesRef.current || []).find(
          (p) =>
            (p?.title || p?.name || "").toLowerCase() ===
            (pt.name || "").toLowerCase()
        );
        if (matchedPlace && onSelectPlaceRef.current) {
          pinEl.addEventListener("click", (e) => {
            e.stopPropagation();
            onSelectPlaceRef.current?.(matchedPlace);
          });
        }

        const marker = new MarkerCtor({ element: pinEl })
          .setLngLat([pt.lon, pt.lat])
          .addTo(map);
        markers.push(marker);
      });

      if (points.length >= 2) {
        map.fitBounds(bounds, { padding: 54, maxZoom: 14, duration: 350 });
      } else {
        map.setCenter([points[0].lon, points[0].lat]);
        map.setZoom(13.2);
      }
    };

    try {
      map = new MapCtor({
        container,
        style: CARTO_POSITRON_GL_STYLE,
        center: [points[0].lon, points[0].lat],
        zoom: 12.5,
        attributionControl: false,
        refreshExpiredTiles: false,
        maxTileCacheSize: 50,
        transformRequest: (url) => {
          if (CARTO_API_KEY && /cartocdn\.com|carto\.com/i.test(url)) {
            return { url: withCartoKey(url) };
          }
          return { url };
        },
      });
      mapInstanceRef.current = map;

      map.on("error", () => {
        if (!usedFallbackStyle && !map.isStyleLoaded()) {
          usedFallbackStyle = true;
          try {
            map.setStyle(RASTER_FALLBACK_STYLE);
          } catch {
            setMapFailed(true);
          }
        } else if (usedFallbackStyle && !map.isStyleLoaded()) {
          setMapFailed(true);
        }
      });

      map.on("style.load", () => {
        if (!usedFallbackStyle) {
          restyleToMonochromePaper(map);
        }
        addRouteOverlay(map, points);
        mountMarkersAndBounds();
        map.resize();
      });

      if (typeof ResizeObserver !== "undefined") {
        resizeObserver = new ResizeObserver(() => {
          map?.resize();
        });
        resizeObserver.observe(container);
      }
    } catch {
      setMapFailed(true);
    }

    return () => {
      if (resizeObserver) {
        resizeObserver.disconnect();
      }
      markers.forEach((m) => m.remove());
      if (map) {
        map.remove();
      }
      mapInstanceRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pointsKey]);

  if (stopNames.length === 0) return null;

  const displayStops =
    points.length > 0
      ? points
      : stopNames.map((name) => {
          const matched = (places || []).find(
            (p) =>
              (p?.title || p?.name || "").toLowerCase() === name.toLowerCase()
          );
          return {
            name,
            area: matched?.neighborhood || destination || "",
            lat: null,
            lon: null,
          };
        });

  return (
    <section
      className="sb-spread sb-spread-map"
      aria-label={`Route map for ${destination || "this spread"}`}
    >
      <div className="sb-spread-kicker">
        <span>03 · Sketch Route Map</span>
        <span className="sb-spread-pill">
          {displayStops.length} {displayStops.length === 1 ? "stop" : "stops"}
        </span>
      </div>

      <div className="sb-spread-header">
        <h3 className="sb-spread-title">
          On foot &amp; transit around {destination || "town"}
        </h3>
        <HandNote text="numbered in order" color="#FF5364" tilt={2} />
      </div>

      <div className="sb-map-layout">
        <div
          className="sb-map-canvas-wrap"
          onWheel={(event) => event.stopPropagation()}
        >
          {points.length > 0 && !mapFailed ? (
            <div ref={mapContainerRef} className="sb-map-canvas rm-map" />
          ) : (
            <div className="sb-map-fallback">
              <svg
                width="44"
                height="44"
                viewBox="0 0 48 48"
                fill="none"
                stroke="#8c8881"
                strokeWidth="1.6"
                strokeLinecap="round"
                strokeLinejoin="round"
                aria-hidden="true"
              >
                <path
                  d="M8 36 C 14 20, 22 28, 28 16 C 32 10, 38 14, 40 10"
                  strokeDasharray="3 4"
                />
                <circle cx="8" cy="36" r="3.5" fill="#FF5364" stroke="#ffffff" />
                <circle
                  cx="28"
                  cy="16"
                  r="3.5"
                  fill="#FF5364"
                  stroke="#ffffff"
                />
                <circle
                  cx="40"
                  cy="10"
                  r="3.5"
                  fill="#FF5364"
                  stroke="#ffffff"
                />
              </svg>
              <strong style={{ fontSize: "14px", color: "#111111" }}>
                {loading
                  ? "Plotting stops on the map…"
                  : `Route sketch for ${destination || "your stops"}`}
              </strong>
              <span
                style={{
                  fontSize: "12.5px",
                  maxWidth: "240px",
                  lineHeight: 1.45,
                }}
              >
                {loading
                  ? "Geocoding neighborhoods and dotted walking legs."
                  : "Stops are listed in sequence on the right. Live tiles appear automatically when coordinates are available."}
              </span>
            </div>
          )}
        </div>

        <div className="sb-map-stops">
          {displayStops.map((stop, idx) => {
            const nextStop = displayStops[idx + 1];
            const matchedPlace = (places || []).find(
              (p) =>
                (p?.title || p?.name || "").toLowerCase() ===
                (stop.name || "").toLowerCase()
            );
            return (
              <div key={`${stop.name}-${idx}`}>
                <div
                  className="sb-map-stop-row"
                  role={matchedPlace && onSelectPlace ? "button" : undefined}
                  tabIndex={matchedPlace && onSelectPlace ? 0 : undefined}
                  style={{
                    cursor:
                      matchedPlace && onSelectPlace ? "pointer" : "default",
                  }}
                  onClick={() => {
                    if (matchedPlace && onSelectPlace) {
                      onSelectPlace(matchedPlace);
                    }
                  }}
                  onKeyDown={(e) => {
                    if (
                      matchedPlace &&
                      onSelectPlace &&
                      (e.key === "Enter" || e.key === " ")
                    ) {
                      e.preventDefault();
                      onSelectPlace(matchedPlace);
                    }
                  }}
                >
                  <span className="sb-map-stop-num">{idx + 1}</span>
                  <div>
                    <div className="sb-map-stop-name">{stop.name}</div>
                    {stop.area ? (
                      <div className="sb-map-stop-area">{stop.area}</div>
                    ) : null}
                  </div>
                </div>
                {nextStop ? (
                  <div className="sb-map-leg">
                    <span className="sb-map-leg-dots" aria-hidden="true" />
                    <span>
                      {stop.lat != null && nextStop.lat != null
                        ? formatLegEstimate(stop, nextStop)
                        : "Next stop"}
                    </span>
                  </div>
                ) : null}
              </div>
            );
          })}
        </div>
      </div>
    </section>
  );
}
