import { Box3, MathUtils, Matrix4, Plane, Ray, Raycaster, Sphere, Vector2, Vector3 } from 'three/webgpu';
import { BOAT_DECK, BOAT_DRAFT, BOAT_LENGTH, BOAT_WIDTH } from './samurai-boat.mjs';
import { OCEAN_WIND } from './water-interactions.mjs';
import { createBoatBuoyancy, updateBoatBuoyancy } from './wave-physics.mjs';

const NEAR_LIMIT = -5.8;
const FAR_LIMIT = -18;
const MAX_RIPPLE_DISTANCE = 55;
const ARROW_STEPS = {
  ArrowLeft: [-0.75, 0],
  ArrowRight: [0.75, 0],
  ArrowUp: [0, -0.9],
  ArrowDown: [0, 0.9],
};

function intersectWater(ray, heightAt, point) {
  let previous = 0;
  for (let distance = 0.35; distance <= MAX_RIPPLE_DISTANCE; distance += 0.35 + distance * 0.035) {
    ray.at(distance, point);
    if (point.y > heightAt(point.x, point.z)) {
      previous = distance;
      continue;
    }
    let far = distance;
    for (let i = 0; i < 8; i++) {
      const middle = (previous + far) / 2;
      ray.at(middle, point);
      if (point.y > heightAt(point.x, point.z)) previous = middle;
      else far = middle;
    }
    return ray.at((previous + far) / 2, point);
  }
  return null;
}

export function createBoatControls(canvas, camera, { boat, rider }, water, parallax, signal) {
  const state = createBoatBuoyancy(1, -8.8, 0.30, BOAT_LENGTH, BOAT_WIDTH);
  state.y = water.heightAt(state.x, state.z);
  const target = new Vector2(state.x, state.z);
  const pointer = new Vector2();
  const raycaster = new Raycaster();
  const dragPlane = new Plane(new Vector3(0, 1, 0));
  const hullHit = new Box3(new Vector3(-1.86, -0.32, -0.61), new Vector3(1.86, 0.42, 0.61));
  const riderHit = new Sphere(new Vector3(0, 1.0, 0), 0.62);
  const shipRay = new Ray();
  const worldToBoat = new Matrix4();
  const point = new Vector3();
  const deckSample = new Vector3();
  const dragOffset = new Vector2();
  let activePointer = null;
  let paused = false;
  let lastAspect;

  canvas.style.touchAction = 'pinch-zoom';
  boat.rotation.order = 'YXZ';
  placeBoat();

  function placeBoat() {
    boat.position.set(state.x, state.y - BOAT_DRAFT, state.z);
    boat.rotation.set(-state.roll, -state.heading, state.pitch);
    let clearance = 0;
    for (const x of [-0.95, 0, 0.95]) {
      for (const z of [-0.31, 0.31]) {
        deckSample.set(x, BOAT_DECK, z).applyEuler(boat.rotation).add(boat.position);
        clearance = Math.max(clearance, water.heightAt(deckSample.x, deckSample.z) - deckSample.y + 0.024);
      }
    }
    boat.position.y += Math.min(clearance, 0.16);
    rider.rotation.y = state.heading + Math.atan2(camera.position.x - state.x, camera.position.z - state.z);
  }

  function setTarget(x, z) {
    const nearest = camera.aspect < 0.7 ? -8.8 : NEAR_LIMIT;
    const depth = MathUtils.clamp(z, FAR_LIMIT, nearest);
    const visibleWidth = -depth * Math.tan(MathUtils.degToRad(camera.fov / 2)) * camera.aspect;
    const limit = Math.max(0.35, visibleWidth * 0.81 - 1.25);
    target.set(MathUtils.clamp(x, -limit, limit), depth);
  }

  function hoverBoat() {
    worldToBoat.copy(boat.matrixWorld).invert();
    shipRay.copy(raycaster.ray).applyMatrix4(worldToBoat);
    return shipRay.intersectsBox(hullHit) || shipRay.intersectsSphere(riderHit);
  }

  function pointerRay(event) {
    const rect = canvas.getBoundingClientRect();
    pointer.set((event.clientX - rect.left) / rect.width * 2 - 1,
      1 - (event.clientY - rect.top) / rect.height * 2);
    raycaster.setFromCamera(pointer, camera);
    return raycaster.ray;
  }

  function down(event) {
    if (paused || !event.isPrimary || event.button !== 0) return;
    const ray = pointerRay(event);
    dragPlane.constant = -state.y;
    const dragging = hoverBoat() && ray.intersectPlane(dragPlane, point) !== null;
    activePointer = { id: event.pointerId, x: event.clientX, y: event.clientY, dragging, moved: false };
    canvas.setPointerCapture(event.pointerId);
    if (dragging) {
      dragOffset.set(state.x - point.x, state.z - point.z);
      canvas.style.cursor = 'grabbing';
    }
  }

  function move(event) {
    if (paused || !event.isPrimary) return;
    const ray = pointerRay(event);
    if (activePointer?.id === event.pointerId) {
      activePointer.moved ||= Math.hypot(event.clientX - activePointer.x, event.clientY - activePointer.y) > 5;
      if (activePointer.dragging && activePointer.moved) {
        if (!ray.intersectPlane(dragPlane, point)) ray.at(FAR_LIMIT / ray.direction.z, point);
        setTarget(point.x + dragOffset.x, point.z + dragOffset.y);
      }
      return;
    }
    const overBoat = hoverBoat();
    canvas.style.cursor = overBoat ? 'grab' : 'crosshair';
    if (!overBoat && event.pointerType === 'mouse') {
      parallax.set(pointer.x * 0.6, pointer.y * 0.225);
    }
  }

  function release(event) {
    if (activePointer?.id !== event.pointerId) return;
    activePointer = null;
    canvas.style.cursor = paused ? '' : 'crosshair';
    if (event.pointerType !== 'mouse') parallax.set(0, 0);
  }

  function up(event) {
    if (activePointer?.id !== event.pointerId) return;
    const ray = pointerRay(event);
    if (!activePointer.dragging && !activePointer.moved && intersectWater(ray, water.heightAt, point)) {
      water.ripple(point.x, point.z);
    }
    const overBoat = hoverBoat();
    release(event);
    if (overBoat && event.pointerType === 'mouse') canvas.style.cursor = 'grab';
  }

  function keydown(event) {
    if (paused) return;
    const step = ARROW_STEPS[event.key];
    if (step) {
      event.preventDefault();
      setTarget(target.x + step[0], target.y + step[1]);
    } else if (event.key === 'Enter' && !event.repeat) {
      event.preventDefault();
      water.ripple(state.x - 1.25, state.z + 1.05);
    }
  }

  const options = { signal };
  canvas.addEventListener('pointerdown', down, options);
  canvas.addEventListener('pointermove', move, options);
  canvas.addEventListener('pointerup', up, options);
  canvas.addEventListener('pointercancel', release, options);
  canvas.addEventListener('lostpointercapture', release, options);
  canvas.addEventListener('pointerleave', () => {
    if (!paused && !activePointer) parallax.set(0, 0);
  }, options);
  canvas.addEventListener('keydown', keydown, options);

  return {
    pause(value) {
      paused = value;
      canvas.setAttribute('aria-disabled', String(paused));
      if (activePointer && canvas.hasPointerCapture(activePointer.id)) {
        canvas.releasePointerCapture(activePointer.id);
      }
      activePointer = null;
      canvas.style.cursor = paused ? '' : 'crosshair';
    },
    resize() {
      if (camera.aspect === lastAspect) return;
      if (lastAspect === undefined && camera.aspect < 0.7) {
        target.set(0, -12.5);
        state.x = target.x;
        state.z = target.y;
        state.y = water.heightAt(state.x, state.z);
        placeBoat();
      }
      lastAspect = camera.aspect;
      setTarget(target.x, target.y);
    },
    update(time, dt) {
      const dx = target.x - state.x;
      const dz = target.y - state.z;
      const distance = Math.hypot(dx, dz);
      if (distance > 0.006) {
        const speed = Math.min(distance * 7, 6.5);
        const step = Math.min(1, speed * dt / distance);
        state.x += dx * step;
        state.z += dz * step;
        if (speed > 0.28) {
          const heading = Math.atan2(dz, dx);
          const turn = MathUtils.euclideanModulo(heading - state.heading + Math.PI, 2 * Math.PI) - Math.PI;
          state.heading += turn * Math.min(1, dt * 6.5);
          const sternX = state.x - Math.cos(state.heading) * BOAT_LENGTH * 0.49;
          const sternZ = state.z - Math.sin(state.heading) * BOAT_LENGTH * 0.49;
          water.wake(sternX, sternZ, state.heading, speed);
        }
      }
      if (dt > 0) updateBoatBuoyancy(state, time, OCEAN_WIND, dt, water.heightAt);
      placeBoat();
    },
  };
}
