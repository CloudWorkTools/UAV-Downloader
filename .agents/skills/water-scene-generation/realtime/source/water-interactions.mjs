import { MathUtils, Vector4 } from 'three/webgpu';
import { Fn, If, Loop, uniformArray, vec2, vec4 } from 'three/tsl';
import { oceanHeightAt } from './wave-physics.mjs';

export const OCEAN_WIND = { speed: 5.6, gust: 0.4 };
const RIPPLE_DURATION = 2.65;
const RIPPLE_SPEED = 3.1;
const RIPPLE_FREQUENCY = 4.3;
const RIPPLE_HEIGHT = 0.17;
const WAKE_DURATION = 2.1;

export function createWaterInteractions(time) {
  const ripples = Array.from({ length: 5 }, () => new Vector4(0, 0, -RIPPLE_DURATION, 0));
  const wakes = Array.from({ length: 14 }, () => new Vector4(0, 0, -WAKE_DURATION, 0));
  const rippleUniforms = uniformArray(ripples);
  const wakeUniforms = uniformArray(wakes);
  let rippleIndex = 0;
  let wakeIndex = 1;

  const shader = Fn(([point]) => {
    const effect = vec4(0).toVar();
    Loop(ripples.length, ({ i }) => {
      const ripple = rippleUniforms.element(i);
      const age = time.sub(ripple.z);
      If(age.lessThan(RIPPLE_DURATION), () => {
        const delta = point.sub(ripple.xy);
        const radius = delta.length().max(0.001);
        const offset = radius.sub(age.mul(RIPPLE_SPEED));
        const envelope = offset.abs().div(age.mul(0.16).add(0.85)).oneMinus().max(0).pow(2);
        const fade = age.div(RIPPLE_DURATION).oneMinus().pow(1.4).mul(age.smoothstep(0, 0.12));
        const profile = offset.mul(RIPPLE_FREQUENCY);
        const scale = fade.mul(envelope);
        const lift = profile.sin().mul(scale).mul(RIPPLE_HEIGHT);
        const slope = delta.div(radius).mul(profile.cos().mul(scale).mul(RIPPLE_HEIGHT * RIPPLE_FREQUENCY));
        effect.addAssign(vec4(lift, slope.x, slope.y, profile.cos().max(0).mul(scale).mul(0.28)));
      });
    });
    Loop(wakes.length, ({ i }) => {
      const wake = wakeUniforms.element(i);
      const age = time.sub(wake.z);
      If(age.lessThan(WAKE_DURATION), () => {
        const direction = vec2(wake.w.cos(), wake.w.sin());
        const delta = point.sub(wake.xy);
        const across = vec2(direction.y.negate(), direction.x);
        const aft = delta.dot(direction).negate();
        const side = delta.dot(across);
        const width = aft.mul(0.27).add(age.mul(0.84)).add(0.13);
        const ridge = side.abs().sub(width);
        const edge = ridge.abs().smoothstep(0.025, 0.26).oneMinus();
        const length = aft.abs().smoothstep(0.12, 0.52).oneMinus();
        const strength = length.mul(age.div(WAKE_DURATION).oneMinus().pow(1.7));
        const slope = across.mul(side.sign()).add(direction.mul(0.27))
          .mul(ridge.mul(-7).sin().mul(strength).mul(edge).mul(0.24));
        effect.xyz.addAssign(vec4(0, slope.x, slope.y, 0).xyz);
        effect.w.assign(effect.w.max(edge.mul(strength).mul(0.24)));
      });
    });
    return effect;
  });

  function heightAt(x, z, seconds = time.value) {
    let height = oceanHeightAt(x, z, seconds, OCEAN_WIND);
    for (const { x: cx, y: cz, z: started } of ripples) {
      const age = seconds - started;
      if (age >= RIPPLE_DURATION) continue;
      const offset = Math.max(0.001, Math.hypot(x - cx, z - cz)) - age * RIPPLE_SPEED;
      const envelope = Math.max(0, 1 - Math.abs(offset) / (0.85 + 0.16 * age)) ** 2;
      const fade = (1 - age / RIPPLE_DURATION) ** 1.4 * MathUtils.smoothstep(age, 0, 0.12);
      height += Math.sin(offset * RIPPLE_FREQUENCY) * RIPPLE_HEIGHT * envelope * fade;
    }
    return height;
  }

  return {
    shader,
    heightAt,
    ripple(x, z) {
      ripples[rippleIndex].set(x, z, time.value, 0);
      rippleIndex = (rippleIndex + 1) % ripples.length;
    },
    wake(x, z, heading) {
      wakes[wakeIndex].set(x, z, time.value, heading);
      wakeIndex = wakeIndex % (wakes.length - 1) + 1;
    },
    liveWake(x, z, heading) {
      wakes[0].set(x, z, time.value, heading);
    },
  };
}
