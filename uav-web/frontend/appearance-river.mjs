import { Container, Graphics } from './vendor/pixi.min.mjs';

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
    const reflection = new Container();
    reflection.pivot.set(reflectedX, base.y);
    reflection.position.copyFrom(reflection.pivot);
    water.addChild(reflection);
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
      const fragment = new Graphics().poly([point(start, -1, .76), point(top, 1, 1.04),
        point(end, 1, .82), point(end, -1, 1.11)])
        .fill({color: tree.color, alpha: .21 - .11 * start});
      reflection.addChild(fragment);
      reflections.push({graphic: fragment, x: tree.x, z: tree.z, phase: index * 1.71 + band * .83, depth: start});
    }
  }

  const count = mobile ? 14 : 27;
  for (let i = 0; i < count; i++) {
    const graphic = new Graphics().moveTo(-1, 0).quadraticCurveTo(-.15, -.09, 1, .018)
      .stroke({width: .035, color: 0x91a39f, alpha: mobile ? .35 : .26, cap: 'round'});
    water.addChild(graphic);
    const offset = Math.sin(i * 12.7) * .8;
    glints.push({graphic, phase: i * .618 % 1, offset,
      width: .09 + .051 * (i % 4), speed: .035 + .025 * (1 - Math.abs(offset))});
  }

  const disturbances = mobile ? [[-.42, -.68], [7, .67]]
    : [[-1.46, .69], [-.42, -.68], [1.35, .70], [5.2, -.67]];
  for (const [index, [z, offset]] of disturbances.entries()) {
    const bank = sampleRiver(z);
    const worldX = bank.x + bank.half * offset;
    const {x, y} = project(screen, worldX, 0, z);
    const width = project(screen, bank.x + bank.half * .16, 0, z).x - project(screen, bank.x, 0, z).x;
    const stone = new Graphics()
      .poly([x - width * .23, y, x - width * .10, y - width * .085, x + width * .11, y - width * .065,
        x + width * .22, y + width * .025, x - width * .07, y + width * .055])
      .fill({color: 0x596358, alpha: .70});
    water.addChild(stone);
    for (const [i, phase] of [0, .41, .76].entries()) {
      const graphic = new Graphics();
      const radius = width * (1 + i * .11);
      const rise = radius * .10;
      graphic.moveTo(-radius, rise * .1).quadraticCurveTo(-radius * .6, -rise, -radius * .18, -rise * .82)
        .moveTo(radius * .04, -rise * .75).quadraticCurveTo(radius * .42, -rise * .56, radius * .71, -rise * .12)
        .moveTo(-radius * .42, rise * .65).quadraticCurveTo(radius * .03, rise * 1.05, radius * .38, rise * .64)
        .stroke({width: Math.max(mobile ? .8 : .65, width * .026), color: 0x839995, cap: 'round'});
      water.addChild(graphic);
      waves.push({graphic, z, worldX, offset, phase: phase + index * .19, speed: .20 + index * .023});
    }
  }

  return (time, windAt) => {
    for (const {graphic, x, z, phase, depth} of reflections) {
      const wind = windAt(time - .42, x, z);
      graphic.x = depth * (wind * 3 + Math.sin(time * 1.35 + phase) * 2.4);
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
    for (const {graphic, z, worldX, offset, phase, speed} of waves) {
      const age = (phase + time * speed + .07 * Math.sin(time * .47 + phase * 8)) % 1;
      const wind = windAt(time, worldX, z);
      const bank = sampleRiver(z - age * .47);
      const crossCurrent = offset * (1 - age * .18) + wind * age * .025;
      graphic.position.copyFrom(project(screen, bank.x + bank.half * crossCurrent, 0, bank.z));
      graphic.scale.set(.55 + age * 1.35, .52 + age * .55);
      graphic.alpha = (mobile ? .48 : .33) * Math.sin(age * Math.PI) * (1 - age * .55);
    }
  };
}
