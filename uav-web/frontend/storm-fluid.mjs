// 暴風雨細紋：船邊一小池流體，接進 Ocean fragment 的 STORM_FLUID 路徑。
// 沒有浮點渲染目標時沒有池也沒有紋理，createStormFluid 直接回 null，呼叫端照舊渲海面。
import { fluid } from '@clarity-js/gl';

// 每條船尾每 RIPPLE_EVERY 秒發一次細紋：波方程每秒 30 步，這個間隔讓每一道紋
// 在下一道落下前已走開，慢船或停泊時不會在固定位置快速堆水。
const RIPPLE_EVERY = 0.25;

// 船尾偏移（公尺）：細紋起點在浮標沿航向後方 STERN 公尺處。
const STERN = 1.4;

export function createStormFluid(renderer, desktop) {
  if (!renderer || !renderer.floatTargets) return null;
  const size = desktop ? 96 : 64;
  const wakeRadius = 1.6 * 34 / size;
  const pool = fluid(renderer, {
    size,
    extent: [34, 34],
    origin: [-17, -15],
    speed: 2,
    calm: 0.55,
    rate: 30,
  });
  // shortcut: due 以 buoy 物件為鍵、與池同壽；只要船不是每幀重建就沒問題
  const due = new Map();
  let elapsed = 0;

  // 只有呼叫端更新時才動水：獨立經過時間控制每條船的注入，與幀率無關。
  const step = (dt, boats = []) => {
    elapsed += dt;
    for (const { buoy } of boats) {
      if (elapsed < (due.get(buoy) ?? 0)) continue;
      due.set(buoy, elapsed + RIPPLE_EVERY);
      const sx = buoy.x - Math.cos(buoy.heading) * STERN;
      const sz = buoy.z - Math.sin(buoy.heading) * STERN;
      pool.wake(sx, sz, wakeRadius, 0.014);
    }
    pool.step(dt);
  };

  return {
    uniforms: { tFluid: pool.uniform, uFluidBox: pool.box },
    step,
    dispose: () => pool.dispose(),
  };
}