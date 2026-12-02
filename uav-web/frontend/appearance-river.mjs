import { Container, Graphics, Particle, ParticleContainer, Rectangle } from './vendor/pixi.min.mjs';

export function paintRiverSurface({water, screen, sampleRiver, shoreline, project, trees, textures}) {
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
      reflections.push({graphic: fragment, x: reflectedX, y: base.y + height * (start + end) * .5, depth: start});
    }
  }

  const particles = new ParticleContainer({
    texture: textures.glint,
    boundsArea: new Rectangle(0, 0, screen.width, screen.height),
    dynamicProperties: {position: true, vertex: true, rotation: true, color: true},
  });
  water.addChild(particles);
  const count = mobile ? 14 : 27;
  for (let i = 0; i < count; i++) {
    const graphic = new Particle({texture: textures.glint, anchorX: .5, anchorY: .5, tint: 0xa2b3aa});
    particles.addParticle(graphic);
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
    for (const [i, phase] of [0, .37, .79].entries()) {
      const graphic = new Particle({texture: textures.wake, anchorX: 0, anchorY: .5, tint: 0x9eafa6});
      particles.addParticle(graphic);
      waves.push({graphic, z, offset, width, phase: phase + index * .19, speed: .13 + index * .014 + i * .017});
    }
  }

  return (time, windAt) => {
    const activeWakes = [];
    for (const {graphic, z, offset, width, phase, speed} of waves) {
      const age = (phase + time * speed + .045 * Math.sin(time * .31 + phase * 8)) % 1;
      const bank = sampleRiver(z - age * .28);
      const x = bank.x + bank.half * offset;
      const position = project(screen, x, 0, bank.z);
      const nextBank = sampleRiver(bank.z - .12);
      const ahead = project(screen, nextBank.x + nextBank.half * offset, 0, nextBank.z);
      const angle = Math.atan2(ahead.y - position.y, ahead.x - position.x);
      const length = width * (.7 + age * 1.8);
      const fade = Math.sin(age * Math.PI) * (1 - age * .55);
      graphic.x = position.x;
      graphic.y = position.y;
      graphic.rotation = angle;
      graphic.scaleX = length / textures.wake.width;
      graphic.scaleY = Math.max(1.4, width * (.13 + age * .14)) / textures.wake.height;
      graphic.alpha = (mobile ? .34 : .26) * fade;
      activeWakes.push({x: position.x, y: position.y, radius: Math.max(10, length), fade, phase: age * Math.PI * 4});
    }

    for (const {graphic, x, y, depth} of reflections) {
      let movement = 0;
      for (const wake of activeWakes) {
        const distance = Math.hypot((x - wake.x) * .7, y - wake.y);
        const influence = Math.max(0, 1 - distance / (wake.radius * 1.8));
        movement += Math.sin(wake.phase - distance * .055) * wake.fade * influence;
      }
      graphic.x = depth * movement * 3;
    }

    for (const {graphic, phase, offset, width, speed} of glints) {
      const age = (phase + time * speed) % 1;
      const z = 11 - age * 12.85;
      const bank = sampleRiver(z);
      const wind = windAt(time, bank.x, z);
      const x = bank.x + bank.half * offset;
      const position = project(screen, x, 0, z);
      const nextBank = sampleRiver(z - .12);
      const ahead = project(screen, nextBank.x + nextBank.half * offset, 0, nextBank.z);
      const span = project(screen, x + bank.half * width, 0, z).x - position.x;
      graphic.x = position.x;
      graphic.y = position.y;
      graphic.rotation = Math.atan2(ahead.y - position.y, ahead.x - position.x);
      graphic.scaleX = span * (1 + wind * .16) * 1.2 / textures.glint.width;
      graphic.scaleY = Math.max(1, span * .06) / textures.glint.height;
      graphic.alpha = (.14 + wind * .10) * Math.min(1, age * 9, (1 - age) * 10);
    }
  };
}
