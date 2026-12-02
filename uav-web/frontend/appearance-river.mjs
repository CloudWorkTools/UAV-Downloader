import { Graphics } from './vendor/pixi.min.mjs';

export function paintRiverSurface({water, screen, sampleRiver, shoreline, project, trees}) {
  const reflections = [];
  const glints = [];
  const waves = [];
  const mobile = screen.width < 640;

  for (const [index, tree] of trees.entries()) {
    const bank = sampleRiver(tree.z);
    const edge = shoreline(bank, tree.side);
    if (Math.abs(tree.x - edge) > (tree.broadleaf ? .21 : .15) || (mobile && index % 2)) continue;
    const base = project(screen, tree.x, 0, tree.z);
    const tip = project(screen, tree.x, tree.size, tree.z);
    const height = (base.y - tip.y) * .79;
    if (height <= 0 || base.y < screen.height * .38 || base.y > screen.height * 1.05) continue;
    const width = height * (tree.broadleaf ? .38 : .29);
    const bankX = project(screen, edge, 0, tree.z).x;
    const reflectedX = bankX - tree.side * Math.min(width, Math.abs(base.x - bankX) * .32);
    const profile = t => {
      const canopy = Math.max(0, (t - .18) / .82);
      return tree.broadleaf ? Math.sin(canopy * Math.PI) ** .72 : (1 - canopy) * (t < .18 ? .08 : 1);
    };
    const reflection = new Graphics();
    reflection.pivot.set(reflectedX, base.y);
    reflection.position.copyFrom(reflection.pivot);
    water.addChild(reflection);
    reflections.push({graphic: reflection, x: tree.x, z: tree.z, phase: index * 1.71});
    const bands = 8;
    for (let band = 0; band < bands; band++) {
      const start = band / bands;
      const end = (band + (band % 3 === 1 ? .71 : .94)) / bands;
      const top = start + (end - start) * .22;
      const drift = t => reflectedX - tree.side * height * .28 * t + Math.sin(index * 7 + t * 19) * width * .17;
      const point = (t, side, taper) => ({
        x: drift(t) + side * Math.max(.5, width * profile(t)) * taper,
        y: base.y + height * t,
      });
      reflection.poly([point(start, -1, .76), point(top, 1, 1.04),
        point(end, 1, .82), point(end, -1, 1.11)])
        .fill({color: tree.color, alpha: .25 - .12 * start});
    }
  }

  const count = mobile ? 14 : 27;
  for (let i = 0; i < count; i++) {
    const graphic = new Graphics().moveTo(-1, 0).quadraticCurveTo(-.15, -.09, 1, .018)
      .stroke({width: .035, color: 0x9abfc0, alpha: mobile ? .57 : .38, cap: 'round'});
    water.addChild(graphic);
    glints.push({graphic, phase: i * .618 % 1, offset: Math.sin(i * 12.7) * .61,
      width: .09 + .051 * (i % 4), speed: .041 + .006 * (i % 5)});
  }

  const rings = mobile ? [[-.42, -.22], [7, -.12]] : [[-1.46, .18], [-.42, -.22], [1.35, .28], [5.2, -.19]];
  for (const [index, [z, offset]] of rings.entries()) {
    const bank = sampleRiver(z);
    const worldX = bank.x + bank.half * offset;
    const {x, y} = project(screen, worldX, 0, z);
    const width = (project(screen, bank.x + bank.half * .16, 0, z).x - project(screen, bank.x, 0, z).x);
    for (const [i, phase] of [0, .33, .67].entries()) {
      const graphic = new Graphics();
      water.addChild(graphic);
      waves.push({graphic, x, y, z, worldX, phase: phase + index * .23});
      const radius = width * (1 + i * .08);
      const rise = radius * .145;
      graphic.moveTo(-radius, 0).quadraticCurveTo(-radius * .08, -rise * 1.9, radius * .73, -rise * .44)
        .moveTo(-radius * .59, rise * .72).quadraticCurveTo(radius * .42, rise * 1.6, radius, rise * .12)
        .stroke({width: Math.max(mobile ? .95 : .8, width * .035), color: 0x9bbeba, cap: 'round'});
    }
  }

  return (time, windAt) => {
    for (const {graphic, x, z, phase} of reflections) {
      const wind = windAt(time - .42, x, z);
      graphic.skew.x = -wind * .086 + Math.sin(time * 1.84 + phase) * .038;
    }
    for (const {graphic, phase, offset, width, speed} of glints) {
      const age = (phase + time * speed) % 1;
      const z = 11 - age * 12.85;
      const bank = sampleRiver(z);
      const wind = windAt(time, bank.x, z);
      const x = bank.x + bank.half * offset;
      const position = project(screen, x, 0, z);
      const span = project(screen, x + bank.half * width, 0, z).x - position.x;
      graphic.position.copyFrom(position);
      graphic.scale.set(span * (1 + wind * .24), Math.max(15, span) * (.92 + wind * .38));
      graphic.alpha = (.52 + wind * .43) * Math.min(1, age * 9, (1 - age) * 10);
    }
    for (const {graphic, x, y, z, worldX, phase} of waves) {
      const age = (phase + time * .45) % 1;
      const wind = windAt(time, worldX, z);
      graphic.position.set(x + age * 5 * wind, y + age * 3);
      graphic.scale.set(.42 + age * 1.12, .40 + age * .95);
      graphic.alpha = (mobile ? .49 : .32) * Math.sin(age * Math.PI) * (1 - age * .60);
    }
  };
}
