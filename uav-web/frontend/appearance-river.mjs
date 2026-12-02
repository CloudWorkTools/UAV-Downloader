import { Container, Graphics, Particle, ParticleContainer, Rectangle, Texture } from './vendor/pixi.min.mjs';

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

  const disturbances = mobile ? [[.66, -.45], [7, .30]]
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
      const length = width * (.56 + age * 1.18);
      const fade = Math.sin(age * Math.PI) * (1 - age * .55);
      graphic.x = position.x;
      graphic.y = position.y;
      graphic.rotation = angle;
      graphic.scaleX = length / textures.wake.width;
      graphic.scaleY = Math.max(mobile ? 9 : 3, width * (.40 + age * .38)) / textures.wake.height;
      graphic.alpha = (mobile ? .75 : .55) * fade;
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
      const crossAngle = (offset > 0 ? .78 : -.88) + .18 * Math.sin(time * .64 + phase * 14);
      graphic.rotation = Math.atan2(ahead.y - position.y, ahead.x - position.x) + crossAngle;
      graphic.scaleX = span * (.34 + phase * .40 + wind * .12) / textures.glint.width;
      graphic.scaleY = Math.max(2, span * .08) / textures.glint.height;
      graphic.alpha = (.24 + wind * .12) * Math.min(1, age * 9, (1 - age) * 10);
    }
  };
}

export function createRiverTextures() {
  const canvas = document.createElement('canvas');
  canvas.width = 304;
  canvas.height = 80;
  const context = canvas.getContext('2d');

  const glint = context.createLinearGradient(4, 16, 124, 16);
  glint.addColorStop(0, 'rgba(255,255,255,0)');
  glint.addColorStop(.19, 'rgba(255,255,255,.20)');
  glint.addColorStop(.41, 'rgba(255,255,255,.68)');
  glint.addColorStop(.56, 'rgba(255,255,255,.20)');
  glint.addColorStop(.68, 'rgba(255,255,255,.40)');
  glint.addColorStop(.76, 'rgba(255,255,255,.52)');
  glint.addColorStop(1, 'rgba(255,255,255,0)');
  context.fillStyle = glint;
  context.beginPath();
  context.moveTo(4, 16);
  context.bezierCurveTo(33, 12, 79, 12, 124, 16);
  context.bezierCurveTo(86, 19, 46, 20, 4, 16);
  context.fill();

  context.save();
  context.translate(144, 0);
  context.lineCap = 'round';
  const paths = [
    [24, 39, 48, 31, 89, 19, 144, 15],
    [27, 41, 51, 48, 97, 62, 148, 65],
    [45, 40, 62, 36, 91, 30, 113, 27],
  ];
  for (const [index, points] of paths.entries()) {
    const [x, y, c1x, c1y, c2x, c2y, endX, endY] = points;
    const gradient = context.createLinearGradient(x, y, endX, endY);
    gradient.addColorStop(0, 'rgba(255,255,255,0)');
    gradient.addColorStop(.16, `rgba(255,255,255,${index === 2 ? .22 : .60})`);
    gradient.addColorStop(.31, 'rgba(255,255,255,.36)');
    gradient.addColorStop(.37, 'rgba(255,255,255,.05)');
    gradient.addColorStop(.44, 'rgba(255,255,255,.32)');
    gradient.addColorStop(.56, 'rgba(255,255,255,.20)');
    gradient.addColorStop(.76, 'rgba(255,255,255,.08)');
    gradient.addColorStop(1, 'rgba(255,255,255,0)');
    context.strokeStyle = gradient;
    context.lineWidth = index === 2 ? 3 : 7;
    context.beginPath();
    context.moveTo(x, y);
    context.bezierCurveTo(c1x, c1y, c2x, c2y, endX, endY);
    context.stroke();
  }
  context.restore();

  const atlas = Texture.from(canvas);
  const textures = {
    glint: new Texture({source: atlas.source, frame: new Rectangle(0, 8, 128, 16)}),
    wake: new Texture({source: atlas.source, frame: new Rectangle(144, 0, 160, 80)}),
    destroy() {
      textures.glint.destroy();
      textures.wake.destroy();
      atlas.destroy(true);
    },
  };
  return textures;
}
