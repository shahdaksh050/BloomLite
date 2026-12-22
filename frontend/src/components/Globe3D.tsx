"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { buildWorldSvgPaths, createWorldMapCanvas, lonLatToXY } from "@/lib/worldMap";

export interface MapHotspot {
  lat: number;
  lon: number;
  frp_mw: number;
  zone?: string;
}

interface HubNode {
  id: string;
  label: string;
  lat: number;
  lon: number;
  kind: "market" | "chokepoint";
  labelDx?: number;
  labelDy?: number;
}

interface Globe3DProps {
  className?: string;
  activeChokepointIds?: string[];
  riskScore?: number;
  hotspots?: MapHotspot[];
  defaultMode?: "3d" | "2d";
}

const DEFAULT_HUBS: HubNode[] = [
  { id: "NYC", label: "NYC", lat: 40.71, lon: -74.0, kind: "market", labelDx: -6, labelDy: -7 },
  { id: "LON", label: "LON", lat: 51.5, lon: -0.12, kind: "market", labelDx: 0, labelDy: -7 },
  { id: "MUM", label: "Mumbai", lat: 19.07, lon: 72.87, kind: "market", labelDx: 6, labelDy: 10 },
  { id: "STRAIT_OF_HORMUZ", label: "Hormuz", lat: 26.56, lon: 56.25, kind: "chokepoint", labelDx: 6, labelDy: -6 },
  { id: "RED_SEA_BAB_EL_MANDEB", label: "Red Sea", lat: 12.58, lon: 43.33, kind: "chokepoint", labelDx: -8, labelDy: 11 },
  { id: "SUEZ_CANAL", label: "Suez", lat: 30.58, lon: 32.27, kind: "chokepoint", labelDx: -10, labelDy: -6 },
  { id: "STRAIT_OF_MALACCA", label: "Malacca", lat: 2.5, lon: 101.2, kind: "chokepoint", labelDx: 0, labelDy: 11 },
  { id: "TAIWAN_STRAIT", label: "Taiwan", lat: 24.5, lon: 119.5, kind: "chokepoint", labelDx: 8, labelDy: -5 },
];

const ARCS: [string, string][] = [
  ["STRAIT_OF_HORMUZ", "MUM"],
  ["STRAIT_OF_HORMUZ", "RED_SEA_BAB_EL_MANDEB"],
  ["RED_SEA_BAB_EL_MANDEB", "SUEZ_CANAL"],
  ["SUEZ_CANAL", "LON"],
  ["LON", "NYC"],
  ["MUM", "STRAIT_OF_MALACCA"],
  ["STRAIT_OF_MALACCA", "TAIWAN_STRAIT"],
  ["TAIWAN_STRAIT", "NYC"],
];

function latLonToVec3(lat: number, lon: number, r: number): [number, number, number] {
  const phi = (90 - lat) * (Math.PI / 180);
  const theta = (lon + 180) * (Math.PI / 180);
  return [
    -(r * Math.sin(phi) * Math.cos(theta)),
    r * Math.cos(phi),
    r * Math.sin(phi) * Math.sin(theta),
  ];
}

/** Crisp 2D equirectangular Natural Earth world map with labels, arcs & NASA FIRMS thermal dots. */
function WorldMap2D({
  activeChokepointIds = [],
  riskScore = 50,
  hotspots = [],
}: {
  activeChokepointIds: string[];
  riskScore: number;
  hotspots: MapHotspot[];
}) {
  const W = 720;
  const H = 360;
  const countryPaths = useMemo(() => buildWorldSvgPaths(W, H), []);
  const activeSet = useMemo(() => new Set(activeChokepointIds), [activeChokepointIds]);
  const hubMap = useMemo(() => new Map(DEFAULT_HUBS.map((h) => [h.id, h])), []);
  const hotColor = riskScore >= 70 ? "#e5484d" : "#eab308";

  // Slight vertical crop to remove mostly empty Antarctica/far Arctic padding
  return (
    <svg
      viewBox="0 16 720 300"
      className="w-full h-full rounded-md bg-[#0b0f14] border border-[#1d222b]"
      role="img"
      aria-label="Global map of financial hubs, maritime chokepoints, and live thermal anomalies"
    >
      {/* Subtle lat/lon grid */}
      {[-120, -60, 0, 60, 120].map((lon) => {
        const [x] = lonLatToXY(lon, 0, W, H);
        return <line key={`lon-${lon}`} x1={x} y1={0} x2={x} y2={H} stroke="#141a23" strokeWidth="0.7" />;
      })}
      {[-30, 0, 30, 60].map((lat) => {
        const [, y] = lonLatToXY(0, lat, W, H);
        return <line key={`lat-${lat}`} x1={0} y1={y} x2={W} y2={y} stroke="#141a23" strokeWidth="0.7" />;
      })}

      {/* Real Natural Earth countries */}
      <g>
        {countryPaths.map((d, idx) => (
          <path key={idx} d={d} fill="#1d2430" stroke="#364152" strokeWidth="0.65" strokeLinejoin="round" />
        ))}
      </g>

      {/* Curved shipping & contagion arcs */}
      {ARCS.map(([aId, bId]) => {
        const a = hubMap.get(aId);
        const b = hubMap.get(bId);
        if (!a || !b) return null;
        const [x1, y1] = lonLatToXY(a.lon, a.lat, W, H);
        const [x2, y2] = lonLatToXY(b.lon, b.lat, W, H);
        if (Math.abs(x2 - x1) > W * 0.52) return null; // avoid messy edge-crossing line
        const mx = (x1 + x2) / 2;
        const my = (y1 + y2) / 2 - Math.min(28, Math.abs(x2 - x1) * 0.14);
        const hot = activeSet.has(aId) || activeSet.has(bId);
        return (
          <path
            key={`${aId}-${bId}`}
            d={`M${x1.toFixed(1)},${y1.toFixed(1)} Q${mx.toFixed(1)},${my.toFixed(1)} ${x2.toFixed(1)},${y2.toFixed(1)}`}
            fill="none"
            stroke={hot ? hotColor : "#5b667a"}
            strokeWidth={hot ? "1.3" : "0.9"}
            strokeDasharray={hot ? "none" : "3 3"}
            opacity={hot ? 0.85 : 0.65}
          />
        );
      })}

      {/* Live NASA FIRMS satellite thermal anomaly dots */}
      {hotspots.map((hs, idx) => {
        const [x, y] = lonLatToXY(hs.lon, hs.lat, W, H);
        return (
          <circle
            key={`hs-${idx}`}
            cx={x}
            cy={y}
            r={Math.min(4.2, Math.max(2, hs.frp_mw / 25))}
            fill="#f59e0b"
            fillOpacity={0.78}
            stroke="#0b0f14"
            strokeWidth="0.6"
          >
            <title>NASA FIRMS thermal anomaly: {hs.frp_mw} MW ({hs.lat.toFixed(2)}°, {hs.lon.toFixed(2)}°)</title>
          </circle>
        );
      })}

      {/* Hubs & Chokepoint markers with crisp readable labels */}
      {DEFAULT_HUBS.map((hub) => {
        const [x, y] = lonLatToXY(hub.lon, hub.lat, W, H);
        const isHot = hub.kind === "chokepoint" && activeSet.has(hub.id);
        return (
          <g key={hub.id}>
            {isHot && (
              <circle cx={x} cy={y} r={8.5} fill={hotColor} fillOpacity={0.2} stroke={hotColor} strokeWidth="0.9" />
            )}
            <circle
              cx={x}
              cy={y}
              r={hub.kind === "market" ? 3.2 : 3.8}
              fill={hub.kind === "market" ? "#eceef1" : isHot ? hotColor : "#9aa1ac"}
              stroke="#0b0f14"
              strokeWidth="0.9"
            />
            <text
              x={x + (hub.labelDx ?? 6)}
              y={y + (hub.labelDy ?? 3)}
              fontSize="9"
              fontWeight={isHot ? "600" : "500"}
              fill={isHot ? "#f8fafc" : "#cbd5e1"}
              textAnchor={(hub.labelDx ?? 0) < 0 ? "end" : "start"}
              className="font-mono select-none"
              style={{ paintOrder: "stroke", stroke: "#0b0f14", strokeWidth: 2.5 }}
            >
              {hub.label}
            </text>
          </g>
        );
      })}
    </svg>
  );
}

/**
 * Real Natural Earth Global Map Widget with seamless `3D Globe` (Three.js WebGL) <-> `2D Map` toggle.
 * Displays actual continents, country borders, trade corridors, chokepoints & live NASA FIRMS thermal hotspots.
 */
export function Globe3D({
  className = "",
  activeChokepointIds = [],
  riskScore = 50,
  hotspots = [],
  defaultMode = "3d",
}: Globe3DProps) {
  const [mode, setMode] = useState<"3d" | "2d">(defaultMode);
  const mountRef = useRef<HTMLDivElement | null>(null);
  const [webglOk, setWebglOk] = useState(true);
  const [ready, setReady] = useState(false);
  const activeKey = activeChokepointIds.join(",");
  const hsKey = JSON.stringify(hotspots);

  useEffect(() => {
    if (mode !== "3d") return;
    const container = mountRef.current;
    if (!container) return;

    let disposed = false;
    let rafId = 0;
    let cleanupFn: (() => void) | null = null;

    try {
      const testCanvas = document.createElement("canvas");
      const gl = testCanvas.getContext("webgl2");
      gl?.getExtension("WEBGL_lose_context")?.loseContext();
      if (!gl) {
        setWebglOk(false);
        return;
      }
    } catch {
      setWebglOk(false);
      return;
    }

    setReady(false);

    (async () => {
      const THREE = await import("three");
      const { OrbitControls } = await import("three/examples/jsm/controls/OrbitControls.js");
      if (disposed || !mountRef.current) return;

      const isMobile = /iPhone|iPad|Android/i.test(navigator.userAgent);
      const prefersReduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;

      const width = container.clientWidth || 440;
      const height = container.clientHeight || 280;

      const scene = new THREE.Scene();
      const camera = new THREE.PerspectiveCamera(40, width / height, 0.1, 100);
      // Aim straight at Middle East / India / Europe / Africa on first load!
      const [camX, camY, camZ] = latLonToVec3(22, 52, 2.85);
      camera.position.set(camX, camY, camZ);

      const renderer = new THREE.WebGLRenderer({
        antialias: true,
        alpha: true,
        powerPreference: "high-performance",
      });
      renderer.setPixelRatio(isMobile ? 1 : Math.min(window.devicePixelRatio || 1, 2));
      renderer.setSize(width, height);
      renderer.outputColorSpace = THREE.SRGBColorSpace;
      container.innerHTML = "";
      container.appendChild(renderer.domElement);

      const controls = new OrbitControls(camera, renderer.domElement);
      controls.enableDamping = true;
      controls.dampingFactor = 0.05;
      controls.enablePan = false;
      controls.enableZoom = false; // Never hijack scrolling
      controls.autoRotate = !prefersReduced;
      controls.autoRotateSpeed = 0.35;

      const R = 1.0;
      const geometries: { dispose: () => void }[] = [];
      const materials: { dispose: () => void }[] = [];

      // Real Natural Earth 110m equirectangular canvas texture mapped onto sphere
      const mapCanvas = createWorldMapCanvas(2048, 1024);
      const mapTexture = new THREE.CanvasTexture(mapCanvas);
      mapTexture.colorSpace = THREE.SRGBColorSpace;
      mapTexture.anisotropy = 4;

      const globeGeo = new THREE.SphereGeometry(R, 64, 48);
      const globeMat = new THREE.MeshBasicMaterial({ map: mapTexture });
      scene.add(new THREE.Mesh(globeGeo, globeMat));
      geometries.push(globeGeo);
      materials.push(globeMat);

      // Subtle atmospheric rim border
      const atmoGeo = new THREE.SphereGeometry(R * 1.03, 48, 36);
      const atmoMat = new THREE.MeshBasicMaterial({
        color: 0x475569,
        transparent: true,
        opacity: 0.14,
        side: THREE.BackSide,
      });
      scene.add(new THREE.Mesh(atmoGeo, atmoMat));
      geometries.push(atmoGeo);
      materials.push(atmoMat);

      // Hub & Chokepoint markers
      const activeSet = new Set(activeChokepointIds);
      const posMap = new Map<string, InstanceType<typeof THREE.Vector3>>();

      const marketGeo = new THREE.SphereGeometry(0.02, 12, 12);
      const chokeGeo = new THREE.SphereGeometry(0.028, 14, 14);
      const ringGeo = new THREE.RingGeometry(0.044, 0.054, 24);
      const hsGeo = new THREE.SphereGeometry(0.015, 8, 8);
      geometries.push(marketGeo, chokeGeo, ringGeo, hsGeo);

      const hotColorHex = riskScore >= 70 ? 0xe5484d : 0xeab308;
      const matMarket = new THREE.MeshBasicMaterial({ color: 0xeceef1 });
      const matChokeCalm = new THREE.MeshBasicMaterial({ color: 0x9aa1ac });
      const matChokeHot = new THREE.MeshBasicMaterial({ color: hotColorHex });
      const matRingHot = new THREE.MeshBasicMaterial({
        color: hotColorHex,
        side: THREE.DoubleSide,
        transparent: true,
        opacity: 0.72,
      });
      const matHotspot = new THREE.MeshBasicMaterial({ color: 0xf59e0b, transparent: true, opacity: 0.9 });
      materials.push(matMarket, matChokeCalm, matChokeHot, matRingHot, matHotspot);

      for (const hub of DEFAULT_HUBS) {
        const [x, y, z] = latLonToVec3(hub.lat, hub.lon, R * 1.012);
        const vec = new THREE.Vector3(x, y, z);
        posMap.set(hub.id, vec);
        const isHot = hub.kind === "chokepoint" && activeSet.has(hub.id);
        const mesh = new THREE.Mesh(
          hub.kind === "market" ? marketGeo : chokeGeo,
          hub.kind === "market" ? matMarket : isHot ? matChokeHot : matChokeCalm
        );
        mesh.position.copy(vec);
        scene.add(mesh);

        if (isHot) {
          const halo = new THREE.Mesh(ringGeo, matRingHot);
          halo.position.copy(vec.clone().multiplyScalar(1.006));
          halo.lookAt(vec.clone().multiplyScalar(2));
          scene.add(halo);
        }
      }

      // Live NASA FIRMS satellite detections plotted at real lat/lon
      for (const hs of hotspots.slice(0, 40)) {
        const [x, y, z] = latLonToVec3(hs.lat, hs.lon, R * 1.015);
        const dot = new THREE.Mesh(hsGeo, matHotspot);
        dot.position.set(x, y, z);
        scene.add(dot);
      }

      // Geodesic shipping & contagion arcs
      const arcMatCalm = new THREE.LineBasicMaterial({ color: 0x64748b, transparent: true, opacity: 0.6 });
      const arcMatHot = new THREE.LineBasicMaterial({ color: hotColorHex, transparent: true, opacity: 0.85 });
      materials.push(arcMatCalm, arcMatHot);

      for (const [aId, bId] of ARCS) {
        const a = posMap.get(aId);
        const b = posMap.get(bId);
        if (!a || !b) continue;
        const mid = a.clone().add(b).multiplyScalar(0.5);
        const lift = 1.06 + a.distanceTo(b) * 0.22;
        mid.normalize().multiplyScalar(lift);
        const curve = new THREE.QuadraticBezierCurve3(a, mid, b);
        const pts = curve.getPoints(40);
        const arcGeo = new THREE.BufferGeometry().setFromPoints(pts);
        const hot = activeSet.has(aId) || activeSet.has(bId);
        scene.add(new THREE.Line(arcGeo, hot ? arcMatHot : arcMatCalm));
        geometries.push(arcGeo);
      }

      const ro = new ResizeObserver(() => {
        if (!mountRef.current || disposed) return;
        const nw = mountRef.current.clientWidth || 440;
        const nh = mountRef.current.clientHeight || 280;
        camera.aspect = nw / nh;
        camera.updateProjectionMatrix();
        renderer.setSize(nw, nh);
      });
      ro.observe(container);

      const animate = () => {
        if (disposed) return;
        controls.update();
        renderer.render(scene, camera);
        rafId = requestAnimationFrame(animate);
      };
      setReady(true);
      animate();

      cleanupFn = () => {
        ro.disconnect();
        controls.dispose();
        mapTexture.dispose();
        geometries.forEach((g) => g.dispose());
        materials.forEach((m) => m.dispose());
        renderer.dispose();
        if (renderer.domElement.parentNode === container) {
          container.removeChild(renderer.domElement);
        }
      };
    })().catch(() => {
      if (!disposed) setWebglOk(false);
    });

    return () => {
      disposed = true;
      if (rafId) cancelAnimationFrame(rafId);
      cleanupFn?.();
    };
  }, [mode, activeKey, riskScore, hsKey]);

  const show2d = mode === "2d" || !webglOk;

  return (
    <div className={`relative ${className}`}>
      {/* Clean 3D / 2D view switcher */}
      <div className="absolute top-2 right-2 z-20 inline-flex rounded border border-[#2a2f3a] bg-[#0a0b0d]/90 p-0.5 text-[10px] font-mono">
        <button
          onClick={() => setMode("3d")}
          disabled={!webglOk}
          className={`px-2 py-0.5 rounded-sm cursor-pointer disabled:opacity-40 ${
            !show2d ? "bg-[#eceef1] text-[#0a0b0d] font-semibold" : "text-[#9aa1ac] hover:text-white"
          }`}
        >
          3D Globe
        </button>
        <button
          onClick={() => setMode("2d")}
          className={`px-2 py-0.5 rounded-sm cursor-pointer ${
            show2d ? "bg-[#eceef1] text-[#0a0b0d] font-semibold" : "text-[#9aa1ac] hover:text-white"
          }`}
        >
          2D Map
        </button>
      </div>

      {/* Tiny legend */}
      <div className="absolute bottom-2 left-2 z-20 flex items-center gap-2.5 rounded border border-[#23272f] bg-[#0a0b0d]/85 px-2 py-1 text-[9.5px] font-mono text-[#9aa1ac] pointer-events-none">
        <span className="inline-flex items-center gap-1">
          <span className="h-1.5 w-1.5 rounded-full bg-[#eceef1]" /> Hub
        </span>
        <span className="inline-flex items-center gap-1">
          <span className={`h-1.5 w-1.5 rounded-full ${riskScore >= 70 ? "bg-[#e5484d]" : "bg-[#eab308]"}`} /> Chokepoint
        </span>
        {hotspots.length > 0 && (
          <span className="inline-flex items-center gap-1">
            <span className="h-1.5 w-1.5 rounded-full bg-[#f59e0b]" /> FIRMS ({hotspots.length})
          </span>
        )}
      </div>

      {show2d ? (
        <WorldMap2D activeChokepointIds={activeChokepointIds} riskScore={riskScore} hotspots={hotspots} />
      ) : (
        <>
          {!ready && (
            <div className="absolute inset-0 flex items-center justify-center text-xs font-mono text-[#929ba9]">
              Loading world map...
            </div>
          )}
          <div
            ref={mountRef}
            className="w-full h-full cursor-grab active:cursor-grabbing"
            aria-label="Interactive 3D Natural Earth global chokepoint globe"
          />
        </>
      )}
    </div>
  );
}
