import { feature } from "topojson-client";
import worldAtlas from "world-atlas/countries-110m.json";

type LonLat = number[];
type Ring = LonLat[];
type PolygonCoords = Ring[];
type MultiPolygonCoords = PolygonCoords[];

interface SimpleGeometry {
  type: "Polygon" | "MultiPolygon" | string;
  coordinates: PolygonCoords | MultiPolygonCoords;
}

interface SimpleFeature {
  geometry?: SimpleGeometry | null;
}

interface SimpleCollection {
  features: SimpleFeature[];
}

let _cachedGeo: SimpleCollection | null = null;

export function getWorldCountriesGeo(): SimpleCollection {
  if (_cachedGeo) return _cachedGeo;
  const topo = worldAtlas as unknown as { objects: { countries: unknown } };
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  _cachedGeo = feature(topo as any, topo.objects.countries as any) as unknown as SimpleCollection;
  return _cachedGeo;
}

export function lonLatToXY(lon: number, lat: number, width: number, height: number): [number, number] {
  return [((lon + 180) / 360) * width, ((90 - lat) / 180) * height];
}

function ringToSvgPath(ring: Ring, width: number, height: number): string {
  if (!ring.length) return "";
  let d = "";
  let prevLon = ring[0][0];
  for (let i = 0; i < ring.length; i++) {
    const [lon, lat] = ring[i];
    const [x, y] = lonLatToXY(lon, lat, width, height);
    if (i === 0 || Math.abs(lon - prevLon) > 180) {
      d += `M${x.toFixed(1)},${y.toFixed(1)}`;
    } else {
      d += `L${x.toFixed(1)},${y.toFixed(1)}`;
    }
    prevLon = lon;
  }
  return `${d}Z`;
}

/** Build equirectangular SVG path strings for every country (real Natural Earth 110m). */
export function buildWorldSvgPaths(width = 720, height = 360): string[] {
  const geo = getWorldCountriesGeo();
  const paths: string[] = [];
  for (const f of geo.features) {
    const g = f.geometry;
    if (!g) continue;
    if (g.type === "Polygon") {
      const p = (g.coordinates as PolygonCoords).map((ring: Ring) => ringToSvgPath(ring, width, height)).join(" ");
      if (p) paths.push(p);
    } else if (g.type === "MultiPolygon") {
      const p = (g.coordinates as MultiPolygonCoords)
        .map((poly: PolygonCoords) => poly.map((ring: Ring) => ringToSvgPath(ring, width, height)).join(" "))
        .join(" ");
      if (p) paths.push(p);
    }
  }
  return paths;
}

/** Render a crisp dark institutional equirectangular world map onto an HTML5 Canvas for Three.js SphereGeometry. */
export function createWorldMapCanvas(width = 2048, height = 1024): HTMLCanvasElement {
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext("2d");
  if (!ctx) return canvas;

  // Deep calm ocean
  ctx.fillStyle = "#0b0f14";
  ctx.fillRect(0, 0, width, height);

  // Subtle lat/lon graticule grid
  ctx.strokeStyle = "rgba(148, 163, 184, 0.08)";
  ctx.lineWidth = 1;
  for (let lon = -150; lon <= 180; lon += 30) {
    const [x] = lonLatToXY(lon, 0, width, height);
    ctx.beginPath();
    ctx.moveTo(x, 0);
    ctx.lineTo(x, height);
    ctx.stroke();
  }
  for (let lat = -60; lat <= 60; lat += 30) {
    const [, y] = lonLatToXY(0, lat, width, height);
    ctx.beginPath();
    ctx.moveTo(0, y);
    ctx.lineTo(width, y);
    ctx.stroke();
  }

  // Equator hair-highlight
  const [, eqY] = lonLatToXY(0, 0, width, height);
  ctx.strokeStyle = "rgba(148, 163, 184, 0.16)";
  ctx.lineWidth = 1.2;
  ctx.beginPath();
  ctx.moveTo(0, eqY);
  ctx.lineTo(width, eqY);
  ctx.stroke();

  const drawRing = (ring: Ring) => {
    if (!ring.length) return;
    ctx.beginPath();
    let prevLon = ring[0][0];
    for (let i = 0; i < ring.length; i++) {
      const [lon, lat] = ring[i];
      const [x, y] = lonLatToXY(lon, lat, width, height);
      if (i === 0 || Math.abs(lon - prevLon) > 180) {
        ctx.moveTo(x, y);
      } else {
        ctx.lineTo(x, y);
      }
      prevLon = lon;
    }
    ctx.closePath();
  };

  // Real Natural Earth continents & country borders
  const geo = getWorldCountriesGeo();
  ctx.fillStyle = "#1f2733";
  ctx.strokeStyle = "#3c485a";
  ctx.lineWidth = 1.2;
  ctx.lineJoin = "round";

  for (const f of geo.features) {
    const g = f.geometry;
    if (!g) continue;
    if (g.type === "Polygon") {
      for (const ring of g.coordinates as PolygonCoords) {
        drawRing(ring);
        ctx.fill();
        ctx.stroke();
      }
    } else if (g.type === "MultiPolygon") {
      for (const poly of g.coordinates as MultiPolygonCoords) {
        for (const ring of poly) {
          drawRing(ring);
          ctx.fill();
          ctx.stroke();
        }
      }
    }
  }

  return canvas;
}
