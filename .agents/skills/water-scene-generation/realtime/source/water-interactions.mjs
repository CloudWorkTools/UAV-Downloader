import { MathUtils, Vector4 } from 'three/webgpu';
import { Fn, If, Loop, mix, mx_noise_float, uniform, uniformArray, vec2, vec3, vec4 } from 'three/tsl';
import { oceanHeightAt } from './wave-physics.mjs';

export const OCEAN_WIND = { speed: 5.6, gust: 0.4 };
const RIPPLE_DURATION = 2.65;
const RIPPLE_SPEED = 3.1;
const RIPPLE_FREQUENCY = 4.3;
const RIPPLE_HEIGHT = 0.17;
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
        const turbulence = side.abs().div(width.max(0.1)).smoothstep(0.05, 0.96).oneMinus();
        const spread = aft.smoothstep(-0.22, 0.27).mul(aft.smoothstep(1.4, 4.65).oneMinus());
        const strength = wakeStrength.mul(age.smoothstep(0.10, 1.35).oneMinus()).mul(spread);
        const foam = edge.mul(brokenFoam.smoothstep(-0.35, 0.28).mul(0.34).add(0.29))
          .add(turbulence.mul(brokenFoam.add(driftNoise.mul(0.66)).smoothstep(-0.1, 0.42)).mul(0.27))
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
