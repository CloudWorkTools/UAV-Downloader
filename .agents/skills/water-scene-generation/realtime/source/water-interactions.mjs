import { MathUtils, Vector4 } from 'three/webgpu';
import { Fn, If, Loop, mix, mx_noise_float, uniform, uniformArray, vec2, vec3 } from 'three/tsl';
import { oceanHeightAt } from './wave-physics.mjs';
import {
  RIPPLE_BANDS, RIPPLE_DAMPING, RIPPLE_DURATION, RIPPLE_SPREAD, rippleHeightAt,
} from './ripple-physics.mjs';

export const OCEAN_WIND = { speed: 5.6, gust: 0.4 };
const WAKE_DURATION = 2.7;
const WAKE_SAMPLE_SPACING = 0.36;

export function createWaterInteractions(time) {
  const ripples = Array.from({ length: 5 }, () => new Vector4(0, 0, -RIPPLE_DURATION, 0));
  const wakes = Array.from({ length: 12 }, () => new Vector4(0, 0, -WAKE_DURATION, 0));
  const rippleUniforms = uniformArray(ripples);
  const wakeUniforms = uniformArray(wakes);
  const liveWake = uniform(new Vector4(0, 0, -WAKE_DURATION, 0));
  const wakeStrength = uniform(0);
  let rippleIndex = 0;

  const rippleShader = Fn(([point]) => {
    const effect = vec3(0).toVar();
    Loop(ripples.length, ({ i }) => {
      const ripple = rippleUniforms.element(i);
      const age = time.sub(ripple.z);
      If(age.greaterThan(0).and(age.lessThan(RIPPLE_DURATION)), () => {
        const delta = point.sub(ripple.xy);
        const radius = delta.length().max(0.001);
        const spread = radius.mul(RIPPLE_SPREAD).add(1);
        const damping = age.div(RIPPLE_DURATION).oneMinus().pow(RIPPLE_DAMPING)
          .mul(age.smoothstep(0, 0.13)).div(spread.sqrt());
        for (const { k, omega, groupSpeed, amplitude, phase, reach } of RIPPLE_BANDS) {
          const span = age.mul(0.32).add(reach);
          const offset = radius.sub(age.mul(groupSpeed)).div(span);
          const kernel = offset.mul(offset).oneMinus().max(0);
          const frequency = radius.mul(k).sub(age.mul(omega)).add(phase);
          const wave = frequency.sin().mul(amplitude).mul(damping);
          const lift = wave.mul(kernel.pow(2));
          const falloff = kernel.mul(offset).div(span).mul(-4)
            .sub(kernel.pow(2).mul(RIPPLE_SPREAD / 2).div(spread));
          const slope = wave.mul(falloff)
            .add(frequency.cos().mul(amplitude * k).mul(damping).mul(kernel.pow(2)));
          const gradient = delta.div(radius).mul(slope);
          effect.addAssign(vec3(lift, gradient.x, gradient.y));
        }
      });
    });
    return effect;
  });

  const wakeShader = Fn(([point]) => {
    const effect = vec3(0).toVar();
    const latest = wakeUniforms.element(0);
    If(time.sub(latest.z).lessThan(WAKE_DURATION).and(point.sub(latest.xy).length().lessThan(7.5)), () => {
      Loop(wakes.length - 1, ({ i }) => {
        const head = wakeUniforms.element(i);
        const tail = wakeUniforms.element(i.add(1));
        const segment = tail.xy.sub(head.xy);
        const length = segment.length();
        If(length.greaterThan(0.015).and(time.sub(tail.z).lessThan(WAKE_DURATION)), () => {
          const direction = segment.div(length);
          const across = vec2(direction.y.negate(), direction.x);
          const fromHead = point.sub(head.xy);
          const along = fromHead.dot(direction);
          const nearest = along.div(length).clamp(0, 1);
          const endFade = along.sub(nearest.mul(length)).abs().smoothstep(0.025, 0.20).oneMinus();
          const side = fromHead.dot(across);
          const age = time.sub(mix(head.z, tail.z, nearest));
          const travelled = latest.w.sub(mix(head.w, tail.w, nearest)).max(0);
          const separation = travelled.mul(0.43).add(age.mul(0.10)).add(0.14);
          const crest = side.abs().sub(separation);
          const edge = crest.abs().smoothstep(0.025, 0.14).oneMinus();
          const strength = age.div(WAKE_DURATION).oneMinus().pow(1.25)
            .mul(endFade).mul(travelled.smoothstep(3.0, 4.3).oneMinus());
          const foam = edge.mul(strength).mul(0.13);
          If(foam.greaterThan(effect.z), () => {
            const slope = across.mul(side.sign()).sub(direction.mul(0.43))
              .mul(crest.mul(-13).sin().mul(strength).mul(edge).mul(0.22));
            effect.assign(vec3(slope.x, slope.y, foam));
          });
        });
      });
      const age = time.sub(liveWake.z);
      const direction = vec2(liveWake.w.cos(), liveWake.w.sin());
      const across = vec2(direction.y.negate(), direction.x);
      const offset = point.sub(liveWake.xy);
      const aft = offset.dot(direction).negate();
      const side = offset.dot(across);
      If(aft.greaterThan(-0.24).and(aft.lessThan(4.65)), () => {
        const drift = direction.mul(time.mul(0.47));
        const texturePoint = point.add(drift);
        const driftNoise = mx_noise_float(texturePoint.mul(1.6));
        const brokenFoam = mx_noise_float(texturePoint.mul(6.7));
        const width = aft.max(0).mul(0.39).add(0.155).add(driftNoise.mul(0.12));
        const crest = side.abs().sub(width);
        const crestWidth = aft.max(0).mul(0.028).add(0.08).add(driftNoise.mul(0.037));
        const edge = crest.abs().smoothstep(crestWidth.mul(0.24), crestWidth.add(0.12)).oneMinus();
        const turbulence = side.abs().div(width.max(0.1)).smoothstep(0.20, 0.95).oneMinus();
        const brokenCenter = mx_noise_float(vec2(aft.mul(2.4), side.mul(6.8)).add(texturePoint.mul(0.55)));
        const spread = aft.smoothstep(-0.22, 0.27).mul(aft.smoothstep(1.4, 4.65).oneMinus());
        const strength = wakeStrength.mul(age.smoothstep(0.10, 1.35).oneMinus()).mul(spread);
        const foam = edge.mul(brokenFoam.smoothstep(-0.35, 0.28).mul(0.34).add(0.29))
          .add(turbulence.mul(brokenCenter.smoothstep(-0.22, 0.17)).mul(0.54))
          .mul(strength);
        const slope = across.mul(side.sign()).sub(direction.mul(0.39))
          .mul(crest.mul(-11).sin().mul(edge).mul(strength).mul(0.34));
        effect.assign(vec3(effect.xy.add(slope), effect.z.max(foam)));
      });
    });
    return effect;
  });

  function heightAt(x, z, seconds = time.value) {
    let height = oceanHeightAt(x, z, seconds, OCEAN_WIND);
    for (const { x: cx, y: cz, z: started } of ripples) {
      height += rippleHeightAt(Math.max(0.001, Math.hypot(x - cx, z - cz)), seconds - started);
    }
    return height;
  }

  return {
    rippleShader,
    wakeShader,
    heightAt,
    ripple(x, z) {
      ripples[rippleIndex].set(x, z, time.value, 0);
      rippleIndex = (rippleIndex + 1) % ripples.length;
    },
    wake(x, z, heading, speed) {
      liveWake.value.set(x, z, time.value, heading);
      wakeStrength.value = 0.52 + 0.48 * MathUtils.smoothstep(speed, 0.28, 4.5);
      const head = wakes[0];
      if (time.value - head.z >= WAKE_DURATION) {
        head.set(x, z, time.value, 0);
        wakes[1].copy(head);
        return;
      }
      const distance = Math.hypot(head.x - x, head.y - z);
      if (distance < 0.012) return;
      if (head.w - wakes[1].w >= WAKE_SAMPLE_SPACING) {
        for (let i = wakes.length - 1; i >= 2; i--) wakes[i].copy(wakes[i - 1]);
        wakes[1].copy(head);
      }
      head.set(x, z, time.value, head.w + distance);
    },
  };
}
