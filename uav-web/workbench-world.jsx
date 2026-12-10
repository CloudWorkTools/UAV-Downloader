import React, { useEffect, useMemo, useRef } from 'react';
import { useFrame, useThree } from '@react-three/fiber';
import * as THREE from 'three';
import { EffectComposer } from 'three/addons/postprocessing/EffectComposer.js';
import { RenderPass } from 'three/addons/postprocessing/RenderPass.js';
import { UnrealBloomPass } from 'three/addons/postprocessing/UnrealBloomPass.js';
import { OutputPass } from 'three/addons/postprocessing/OutputPass.js';

// ── height field shared by terrain mesh and physics ──────────────────────────
function heightAt(x, z) {
  const r = Math.sqrt(x * x + z * z);
  // gentle ridge along the island's long axis
  const ridge = Math.max(0, 1 - r / 2.8) * (0.6 + 0.4 * Math.sin(x * 1.7) * Math.cos(z * 1.3));
  return ridge;
}

// ── terrain geometry with vertex-colour height attribute ─────────────────────
function makeTerrainGeometry() {
  const size = 6;
  const segs = 48;
  const geo = new THREE.PlaneGeometry(size, size, segs, segs);
  geo.rotateX(-Math.PI / 2);
  const pos = geo.attributes.position;
  const colors = new Float32Array(pos.count * 3);
  const c = new THREE.Color();
  for (let i = 0; i < pos.count; i++) {
    const x = pos.getX(i);
    const z = pos.getZ(i);
    const h = heightAt(x, z);
    pos.setY(i, h);
    // deep-blue base → teal mid → pale ridge tip
    c.setHSL(0.58 - h * 0.04, 0.65 + h * 0.1, 0.12 + h * 0.38);
    colors[i * 3] = c.r;
    colors[i * 3 + 1] = c.g;
    colors[i * 3 + 2] = c.b;
  }
  geo.setAttribute('color', new THREE.BufferAttribute(colors, 3));
  geo.computeVertexNormals();
  return geo;
}

// ── rock geometry (low-poly icosahedron) ─────────────────────────────────────
function makeRockGeometry(radius, detail) {
  const geo = new THREE.IcosahedronGeometry(radius, detail);
  // jitter vertices slightly for organic look
  const pos = geo.attributes.position;
  for (let i = 0; i < pos.count; i++) {
    const v = new THREE.Vector3(pos.getX(i), pos.getY(i), pos.getZ(i));
    v.multiplyScalar(1 + (Math.sin(i * 7.3) * 0.12));
    pos.setXYZ(i, v.x, v.y, v.z);
  }
  geo.computeVertexNormals();
  return geo;
}

// ── World component ──────────────────────────────────────────────────────────
export function World({ tab, motion, dropId, onCollision }) {
  const { viewport, size } = useThree();

  // responsive placement: right side of screen, scale down on narrow viewports
  const aspect = viewport.aspect || 1;
  const isNarrow = aspect < 0.9;
  let worldX = 3.8;
  let worldY = -2.0;
  let worldScale = 1.0;

  if (size.width >= 1350) {
    worldX = Math.min(8.8, Math.max(5.8, viewport.width * 0.38));
    worldY = -1.2;
    worldScale = 0.76;
  } else if (isNarrow) {
    worldX = 0.25;
    worldY = 1.8;
    worldScale = 0.52;
  }

  const worldZ = -2;

  // terrain
  const terrainGeo = useMemo(() => makeTerrainGeometry(), []);
  useEffect(() => () => terrainGeo.dispose(), [terrainGeo]);

  // rocks — two static colliders
  const rockA = useMemo(() => ({ pos: [-0.8, heightAt(-0.8, 0.6) + 0.28, 0.6], r: 0.35 }), []);
  const rockB = useMemo(() => ({ pos: [1.1, heightAt(1.1, -0.4) + 0.22, -0.4], r: 0.28 }), []);
  const rockAGeo = useMemo(() => makeRockGeometry(rockA.r, 1), [rockA.r]);
  const rockBGeo = useMemo(() => makeRockGeometry(rockB.r, 1), [rockB.r]);
  useEffect(() => () => { rockAGeo.dispose(); rockBGeo.dispose(); }, [rockAGeo, rockBGeo]);

  // trees — small group of cone-stacked trees
  const treePositions = useMemo(() => [
    [-1.6, heightAt(-1.6, -0.8), -0.8],
    [-0.3, heightAt(-0.3, -1.4), -1.4],
    [0.9,  heightAt(0.9, 1.2),   1.2],
    [1.7,  heightAt(1.7, 0.3),   0.3],
    [-1.2, heightAt(-1.2, 1.0),  1.0],
  ], []);

  // grass tufts — tiny cone clusters
  const grassPositions = useMemo(() => {
    const pts = [];
    for (let i = 0; i < 18; i++) {
      const a = (i / 18) * Math.PI * 2 + Math.sin(i * 3.1) * 0.4;
      const r = 0.6 + (i % 5) * 0.35;
      const x = Math.cos(a) * r;
      const z = Math.sin(a) * r;
      pts.push([x, heightAt(x, z), z]);
    }
    return pts;
  }, []);

  // ── light ball physics state ───────────────────────────────────────────────
  const ballRef = useRef(null);
  const physRef = useRef({ active: false, vel: new THREE.Vector3(), pos: new THREE.Vector3(0, heightAt(0, 0) + 3.5, 0), collided: false });
  const prevDropId = useRef(dropId);

  // reset ball when dropId changes
  useEffect(() => {
    if (dropId !== prevDropId.current) {
      prevDropId.current = dropId;
      const p = physRef.current;

      // determine target based on dropId cycle: ground center, rockA, rockB
      const targetIdx = (dropId - 1) % 3;
      let startX = 0;
      let startZ = 0;

      if (targetIdx === 1) {
        startX = rockA.pos[0];
        startZ = rockA.pos[2];
      } else if (targetIdx === 2) {
        startX = rockB.pos[0];
        startZ = rockB.pos[2];
      }

      p.pos.set(startX, heightAt(startX, startZ) + 3.5, startZ);
      p.vel.set(0, 0, 0);
      p.active = true;
      p.collided = false;
    }
  }, [dropId]);

  // materials
  const terrainMat = useMemo(() => new THREE.MeshStandardMaterial({
    vertexColors: true, roughness: 0.82, metalness: 0.05, flatShading: false,
  }), []);
  useEffect(() => () => terrainMat.dispose(), [terrainMat]);

  const rockMat = useMemo(() => new THREE.MeshStandardMaterial({
    color: 0x4a6070, roughness: 0.95, metalness: 0.1, flatShading: true,
  }), []);
  useEffect(() => () => rockMat.dispose(), [rockMat]);

  const treeTrunkMat = useMemo(() => new THREE.MeshStandardMaterial({
    color: 0x3a2810, roughness: 0.9, metalness: 0.0,
  }), []);
  useEffect(() => () => treeTrunkMat.dispose(), [treeTrunkMat]);

  const treeLeafMat = useMemo(() => new THREE.MeshStandardMaterial({
    color: 0x1a5c3a, roughness: 0.75, metalness: 0.0, flatShading: true,
  }), []);
  useEffect(() => () => treeLeafMat.dispose(), [treeLeafMat]);

  const grassMat = useMemo(() => new THREE.MeshStandardMaterial({
    color: 0x2a7a50, roughness: 0.8, metalness: 0.0, flatShading: true,
  }), []);
  useEffect(() => () => grassMat.dispose(), [grassMat]);

  const ballMat = useMemo(() => new THREE.MeshStandardMaterial({
    color: 0x60d4ff, emissive: 0x2090c0, emissiveIntensity: 1.8,
    roughness: 0.1, metalness: 0.3,
  }), []);
  useEffect(() => () => ballMat.dispose(), [ballMat]);

  // ── physics step (called from useFrame) ────────────────────────────────────
  const GRAVITY = -9.8;
  const BALL_R = 0.18;
  const RESTITUTION = 0.52;
  const DAMPING = 0.97;
  const MAX_SUBSTEP = 1 / 120;

  function stepPhysics(dt) {
    const p = physRef.current;
    if (!p.active) return;

    let remaining = dt;
    while (remaining > 0) {
      const sub = Math.min(remaining, MAX_SUBSTEP);
      remaining -= sub;

      // gravity
      p.vel.y += GRAVITY * sub;
      p.pos.addScaledVector(p.vel, sub);

      // terrain collision
      const th = heightAt(p.pos.x, p.pos.z) + BALL_R;
      if (p.pos.y < th) {
        p.pos.y = th;
        p.vel.y = -p.vel.y * RESTITUTION;
        p.vel.x *= DAMPING;
        p.vel.z *= DAMPING;
        if (!p.collided) {
          p.collided = true;
          if (onCollision) onCollision('terrain');
        }
      }

      // rock A collision (sphere)
      const da = p.pos.distanceTo(new THREE.Vector3(...rockA.pos));
      if (da < rockA.r + BALL_R) {
        const n = p.pos.clone().sub(new THREE.Vector3(...rockA.pos)).normalize();
        p.pos.copy(new THREE.Vector3(...rockA.pos)).addScaledVector(n, rockA.r + BALL_R);
        const vn = p.vel.dot(n);
        if (vn < 0) {
          p.vel.addScaledVector(n, -vn * (1 + RESTITUTION));
          if (!p.collided) {
            p.collided = true;
            if (onCollision) onCollision('rock');
          }
        }
      }

      // rock B collision (sphere)
      const db = p.pos.distanceTo(new THREE.Vector3(...rockB.pos));
      if (db < rockB.r + BALL_R) {
        const n = p.pos.clone().sub(new THREE.Vector3(...rockB.pos)).normalize();
        p.pos.copy(new THREE.Vector3(...rockB.pos)).addScaledVector(n, rockB.r + BALL_R);
        const vn = p.vel.dot(n);
        if (vn < 0) {
          p.vel.addScaledVector(n, -vn * (1 + RESTITUTION));
          if (!p.collided) {
            p.collided = true;
            if (onCollision) onCollision('rock');
          }
        }
      }

      // boundary — keep ball within island radius
      const r = Math.sqrt(p.pos.x * p.pos.x + p.pos.z * p.pos.z);
      if (r > 2.6) {
        const n = new THREE.Vector3(p.pos.x, 0, p.pos.z).normalize();
        p.vel.addScaledVector(n, -p.vel.dot(n) * 1.4);
        p.pos.x = n.x * 2.58;
        p.pos.z = n.z * 2.58;
      }

      // stop if very slow and on ground
      if (p.vel.length() < 0.08 && p.pos.y <= th + 0.01) {
        p.active = false;
        return;
      }
    }
  }

  useFrame((_, delta) => {
    if (!motion) return;
    stepPhysics(Math.min(delta, 0.1));
    if (ballRef.current) {
      ballRef.current.position.copy(physRef.current.pos);
    }
  });

  // ── lighting ────────────────────────────────────────────────────────────────
  const lightRef = useRef(null);

  return (
    <group position={[worldX, worldY, worldZ]} scale={worldScale}>
      {/* directional light with shadow */}
      <directionalLight
        ref={lightRef}
        position={[4, 6, 3]}
        intensity={2.2}
        castShadow
        shadow-mapSize-width={512}
        shadow-mapSize-height={512}
        shadow-camera-near={0.5}
        shadow-camera-far={20}
        shadow-camera-left={-5}
        shadow-camera-right={5}
        shadow-camera-top={5}
        shadow-camera-bottom={-5}
      />
      {/* ambient + hemisphere fill */}
      <ambientLight intensity={0.28} color={0x1a3050} />
      <hemisphereLight args={[0x204060, 0x0a1520, 0.5]} />

      {/* terrain */}
      <mesh
        geometry={terrainGeo}
        material={terrainMat}
        receiveShadow
      />

      {/* rocks */}
      <mesh geometry={rockAGeo} material={rockMat} position={rockA.pos} castShadow receiveShadow />
      <mesh geometry={rockBGeo} material={rockMat} position={rockB.pos} castShadow receiveShadow />

      {/* trees — trunk + 3 cone layers each */}
      {treePositions.map((pos, i) => (
        <group key={i} position={pos}>
          <mesh castShadow position={[0, 0.18, 0]}>
            <cylinderGeometry args={[0.04, 0.06, 0.36, 5]} />
            <primitive object={treeTrunkMat} attach="material" />
          </mesh>
          {[0.38, 0.52, 0.64].map((y, j) => (
            <mesh key={j} castShadow position={[0, y, 0]}>
              <coneGeometry args={[0.18 - j * 0.04, 0.22, 6]} />
              <primitive object={treeLeafMat} attach="material" />
            </mesh>
          ))}
        </group>
      ))}

      {/* grass tufts */}
      {grassPositions.map((pos, i) => (
        <mesh key={i} position={pos} castShadow>
          <coneGeometry args={[0.04 + (i % 3) * 0.01, 0.12 + (i % 4) * 0.02, 4]} />
          <primitive object={grassMat} attach="material" />
        </mesh>
      ))}

      {/* light ball */}
      <mesh ref={ballRef} castShadow position={[0, heightAt(0, 0) + 3.5, 0]}>
        <sphereGeometry args={[BALL_R, 12, 8]} />
        <primitive object={ballMat} attach="material" />
      </mesh>
    </group>
  );
}

// ── WorkbenchEffects: post-processing composer with graceful fallback ─────────
export function WorkbenchEffects() {
  const { gl, scene, camera, size } = useThree();
  const composerRef = useRef(null);
  const failedRef = useRef(false);

  useEffect(() => {
    try {
      const composer = new EffectComposer(gl);
      const renderPass = new RenderPass(scene, camera);
      composer.addPass(renderPass);

      const bloomPass = new UnrealBloomPass(
        new THREE.Vector2(size.width, size.height),
        0.35,  // strength
        0.6,   // radius
        0.85,  // threshold
      );
      composer.addPass(bloomPass);

      const outputPass = new OutputPass();
      composer.addPass(outputPass);

      composerRef.current = { composer, renderPass, bloomPass, outputPass };
    } catch (e) {
      failedRef.current = true;
      console.warn('[WorkbenchEffects] composer init failed, falling back to renderer.render', e);
    }

    return () => {
      const ref = composerRef.current;
      if (!ref) return;
      try {
        ref.renderPass.dispose?.();
        ref.bloomPass.dispose?.();
        ref.outputPass.dispose?.();
        ref.composer.dispose?.();
      } catch (_) {}
      composerRef.current = null;
    };
  }, [gl, scene, camera]); // eslint-disable-line react-hooks/exhaustive-deps

  // sync size / pixel ratio
  useEffect(() => {
    const ref = composerRef.current;
    if (!ref || failedRef.current) return;
    try {
      ref.composer.setSize(size.width, size.height);
      ref.bloomPass?.resolution?.set(size.width, size.height);
    } catch (_) {}
  }, [size]);

  // take over render at priority 1
  useFrame(() => {
    const ref = composerRef.current;
    if (failedRef.current || !ref) {
      gl.render(scene, camera);
      return;
    }
    try {
      ref.composer.render();
    } catch (_) {
      failedRef.current = true;
      gl.render(scene, camera);
    }
  }, 1);

  return null;
}
