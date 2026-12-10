import { GRAVITY } from './wave-physics.mjs';

export const RIPPLE_DURATION = 2.85;
export const RIPPLE_SPREAD = 0.63;
export const RIPPLE_DAMPING = 1.47;
// 波包依群速移動，各波峰依相速穿過波包。速度沿用深水重力波的公尺與秒。
export const RIPPLE_BANDS = [
  { wavelength: 1.24, amplitude: 0.132, phase: 0.55, reach: 2.26 },
  { wavelength: 0.82, amplitude: 0.091, phase: 2.7, reach: 1.66 },
  { wavelength: 0.58, amplitude: 0.047, phase: 4.5, reach: 1.40 },
].map(({ wavelength, amplitude, phase, reach }) => {
  const k = 2 * Math.PI / wavelength;
  const omega = Math.sqrt(GRAVITY * k);
  return { k, omega, groupSpeed: omega / (2 * k), amplitude, phase, reach };
});

export function rippleHeightAt(radius, age) {
  if (age <= 0 || age >= RIPPLE_DURATION) return 0;
  const onset = Math.min(age / 0.13, 1);
  const fade = onset * onset * (3 - 2 * onset) * (1 - age / RIPPLE_DURATION) ** RIPPLE_DAMPING;
  const spread = 1 + radius * RIPPLE_SPREAD;
  let height = 0;
  for (const { k, omega, groupSpeed, amplitude, phase, reach } of RIPPLE_BANDS) {
    const span = reach + 0.32 * age;
    const offset = (radius - age * groupSpeed) / span;
    const envelope = Math.max(0, 1 - offset * offset);
    height += Math.sin(k * radius - omega * age + phase) * amplitude * envelope ** 2;
  }
  return height * fade / Math.sqrt(spread);
}
