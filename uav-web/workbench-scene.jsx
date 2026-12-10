import React, { Component, useEffect, useMemo, useRef } from 'react';
import { createRoot } from 'react-dom/client';
import { Canvas, useFrame, useThree } from '@react-three/fiber';
import * as THREE from 'three';
import { World, WorkbenchEffects } from './workbench-world.jsx';

// One bounded palette per tab; hue and orbit tilt follow the caller's data.
const TABS = [
  { id: 'browse', hue: 0.52, spread: 1.0 },
  { id: 'queue', hue: 0.09, spread: 0.85 },
  { id: 'subtitles', hue: 0.76, spread: 0.9 },
  { id: 'nas-files', hue: 0.35, spread: 1.05 },
  { id: 'watcher', hue: 0.58, spread: 0.8 },
  { id: 'history', hue: 0.13, spread: 0.7 },
  { id: 'settings', hue: 0.62, spread: 0.95 },
];

const COUNT = 500;
const RADIUS = 7.5;

function makeGeometry() {
  const geometry = new THREE.BufferGeometry();
  const positions = new Float32Array(COUNT * 3);
  const colors = new Float32Array(COUNT * 3);
  const sizes = new Float32Array(COUNT);
  const phases = new Float32Array(COUNT);
  for (let i = 0; i < COUNT; i += 1) {
    // Deterministic pseudo-random keeps the field stable across remounts.
    const a = Math.sin(i * 127.1 + 311.7) * 43758.5453;
    const b = Math.sin(i * 269.5 + 183.3) * 24634.6345;
    const c = Math.sin(i * 419.2 + 371.9) * 13758.1234;
    const r0 = a - Math.floor(a);
    const r1 = b - Math.floor(b);
    const r2 = c - Math.floor(c);
    const radius = 1.2 + r0 * (RADIUS - 1.2);
    const angle = r1 * Math.PI * 2;
    positions[i * 3] = Math.cos(angle) * radius;
    positions[i * 3 + 1] = (r2 - 0.5) * 6.5;
    positions[i * 3 + 2] = Math.sin(angle) * radius * 0.72;
    sizes[i] = 0.04 + r2 * r2 * 0.3; // a few bright grains, most small
    phases[i] = r0 * Math.PI * 2;
  }
  geometry.setAttribute('position', new THREE.BufferAttribute(positions, 3));
  geometry.setAttribute('color', new THREE.BufferAttribute(colors, 3));
  geometry.setAttribute('aSize', new THREE.BufferAttribute(sizes, 1));
  geometry.setAttribute('aPhase', new THREE.BufferAttribute(phases, 1));
  return geometry;
}

const vertexShader = `
attribute float aSize;
attribute float aPhase;
varying vec3 vColor;
varying float vFade;
uniform float uTime;
void main() {
  vColor = color;
  vec3 p = position;
  // Slow drift only; no fast or hard flicker.
  p.y += sin(uTime * 0.12 + aPhase) * 0.35;
  p.x += cos(uTime * 0.09 + aPhase * 1.7) * 0.25;
  vec4 mv = modelViewMatrix * vec4(p, 1.0);
  float dist = -mv.z;
  vFade = clamp(1.6 - dist / 22.0, 0.25, 1.0);
  gl_PointSize = aSize * (320.0 / dist);
  gl_Position = projectionMatrix * mv;
}
`;

const fragmentShader = `
varying vec3 vColor;
varying float vFade;
void main() {
  vec2 uv = gl_PointCoord - 0.5;
  float d = length(uv);
  if (d > 0.5) discard;
  // Forward smoothstep: 1.0 at center, 0.0 at edge.
  float alpha = (1.0 - smoothstep(0.05, 0.5, d)) * vFade;
  gl_FragColor = vec4(vColor, alpha);
}
`;

function applyPalette(geometry, tabId) {
  const tab = TABS.find((t) => t.id === tabId) || TABS[0];
  const colorAttr = geometry.getAttribute('color');
  const base = new THREE.Color();
  for (let i = 0; i < COUNT; i += 1) {
    const h = (tab.hue + Math.sin(i * 3.7) * 0.06 * tab.spread + 1) % 1;
    const light = 0.45 + ((i * 7919) % 100) / 100 * 0.4;
    base.setHSL(h, 0.65, Math.min(light, 0.92));
    colorAttr.setXYZ(i, base.r, base.g, base.b);
  }
  colorAttr.needsUpdate = true;
}

function PointsField({ tabId, motion }) {
  const geometry = useMemo(() => makeGeometry(), []);
  useEffect(() => () => geometry.dispose(), [geometry]);
  useEffect(() => {
    applyPalette(geometry, tabId);
  }, [geometry, tabId]);

  const material = useMemo(
    () =>
      new THREE.ShaderMaterial({
        vertexShader,
        fragmentShader,
        uniforms: { uTime: { value: 0 } },
        transparent: true,
        depthWrite: false,
        blending: THREE.AdditiveBlending,
        vertexColors: true,
      }),
    [],
  );
  useEffect(() => () => material.dispose(), [material]);

  const timeRef = useRef(0);
  useFrame((_, delta) => {
    if (motion) {
      timeRef.current += Math.min(delta, 0.1);
      material.uniforms.uTime.value = timeRef.current;
    }
  });

  return <points geometry={geometry} material={material} frustumCulled={false} />;
}

function OrbitRings({ tabId }) {
  const group = useRef();
  const tab = TABS.find((t) => t.id === tabId) || TABS[0];
  useEffect(() => {
    if (group.current) {
      group.current.rotation.x = Math.PI / 2.4 + tab.spread * 0.35;
      group.current.rotation.z = tab.hue * Math.PI;
    }
  }, [tabId]);
  return (
    <group ref={group}>
      {[2.6, 4.4, 6.1].map((r, i) => (
        <mesh key={i} rotation={[Math.PI / 2, 0, 0]}>
          <torusGeometry args={[r, 0.008, 8, 96]} />
          <meshBasicMaterial
            color={new THREE.Color().setHSL(tab.hue, 0.5, 0.35)}
            transparent
            opacity={0.22 - i * 0.05}
            toneMapped={false}
          />
        </mesh>
      ))}
    </group>
  );
}

function Scene({ tabId, motion, dropId, onCollision }) {
  const { camera } = useThree();

  // Fit wide and tall viewports so particles stay visible at the edges.
  const fitCamera = () => {
    const aspect = camera.aspect || 1;
    camera.position.set(0, 0.6, aspect < 0.8 ? 13 : 10);
    camera.lookAt(0, 0, 0);
    camera.updateProjectionMatrix();
  };

  useEffect(() => {
    fitCamera();
    window.addEventListener('resize', fitCamera);
    return () => window.removeEventListener('resize', fitCamera);
  }, [camera]);
  return (
    <>
      <OrbitRings tabId={tabId} />
      <PointsField tabId={tabId} motion={motion} />
      <World tab={tabId} motion={motion} dropId={dropId} onCollision={onCollision} />
      <WorkbenchEffects />
    </>
  );
}

class SceneErrorBoundary extends Component {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  componentDidCatch() {
    this.props.onFailure();
  }
  render() {
    return this.state.failed ? null : this.props.children;
  }
}

const NOOP = { available: false, update() {}, dispose() {} };

export function mountWorkbenchScene(host) {
  if (!host || typeof host.setAttribute !== 'function') return { ...NOOP };

  const probe = document.createElement('canvas');
  const probeGl = probe.getContext('webgl2');
  probeGl?.getExtension('WEBGL_lose_context')?.loseContext();
  if (!probeGl) return { ...NOOP };

  let ariaHiddenSet = false;
  if (!host.hasAttribute('aria-hidden')) {
    host.setAttribute('aria-hidden', 'true');
    ariaHiddenSet = true;
  }

  const root = createRoot(host);
  let canvasEl = null;
  let lostHandler = null;
  let disposed = false;
  let failed = false;
  let updateFn = () => {};
  let setFrameloop = null;

  const onFailure = () => {
    failed = true;
    delete host.dataset.sceneReady;
    delete host.dataset.particles;
    if (setFrameloop) setFrameloop('never');
    if (!disposed) host.dispatchEvent(new CustomEvent('uav:workbench-fallback'));
  };

  const onReady = (el) => {
    canvasEl = el;
    lostHandler = () => {
      onFailure();
    };
    el.addEventListener('webglcontextlost', lostHandler);
    host.dataset.sceneReady = 'true';
  };

  const state = { tabId: 'browse', motion: false, dropId: 0 };
  let firstUpdate = true;

  function WorkbenchScene() {
    return (
      <SceneErrorBoundary onFailure={onFailure}>
        <Canvas
          frameloop={state.motion ? 'always' : 'demand'}
          dpr={[1, 1.5]}
          shadows
          camera={{ position: [0, 0.6, 10], fov: 55, near: 0.1, far: 80 }}
          gl={{ antialias: true, alpha: true }}
          onCreated={(st) => {
            setFrameloop = st.setFrameloop;
            onReady(st.gl.domElement);
          }}
        >
          <Scene tabId={state.tabId} motion={state.motion} dropId={state.dropId} onCollision={handleCollision} />
        </Canvas>
      </SceneErrorBoundary>
    );
  }

  function handleCollision(surface) {
    host.dispatchEvent(new CustomEvent('uav:workbench-collision', { detail: { surface } }));
  }

  function render() {
    if (disposed || failed) return;
    root.render(<WorkbenchScene />);
  }

  updateFn = ({ tab, motion, dropId = 0 }) => {
    if (disposed || failed) return;
    const nextTab = typeof tab === 'string' && TABS.some((t) => t.id === tab) ? tab : 'browse';
    const nextMotion = Boolean(motion);
    const nextDropId = Number(dropId) || 0;

    // Only render on first update to avoid initial motion frame.
    if (firstUpdate) {
      firstUpdate = false;
      state.tabId = nextTab;
      state.motion = nextMotion;
      state.dropId = nextDropId;
      render();
    } else if (nextTab !== state.tabId || nextMotion !== state.motion || nextDropId !== state.dropId) {
      state.tabId = nextTab;
      state.motion = nextMotion;
      state.dropId = nextDropId;
      render();
    }

    host.dataset.particles = state.motion ? 'running' : 'paused';
  };

  return {
    update: updateFn,
    dispose() {
      disposed = true;
      if (canvasEl && lostHandler) {
        canvasEl.removeEventListener('webglcontextlost', lostHandler);
      }
      onFailure();
      if (ariaHiddenSet) host.removeAttribute('aria-hidden');
      root.unmount();
    },
  };
}
