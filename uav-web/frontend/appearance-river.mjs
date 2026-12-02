export function paintRiverSurface({reflections, ripples, screen, sampleRiver, shoreline, project, trees}) {
  reflections.clear();
  ripples.clear();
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
      reflections.poly([point(start, -1, .76), point(top, 1, 1.04),
        point(end, 1, .82), point(end, -1, 1.11)])
        .fill({color: tree.color, alpha: .25 - .12 * start});
    }
  }

  const count = mobile ? 14 : 27;
  for (let i = 0; i < count; i++) {
    const z = -1.7 + (i * 7.13 % 12.5);
    const bank = sampleRiver(z);
    const offset = Math.sin(i * 12.7) * .65;
    const x = bank.x + bank.half * offset;
    const center = project(screen, x, 0, z);
    const edge = project(screen, x + bank.half * (.08 + .068 * (i % 3)), 0, z);
    const width = Math.abs(edge.x - center.x);
    const rise = Math.max(.5, width * .09);
    ripples.moveTo(center.x - width, center.y)
      .quadraticCurveTo(center.x - width * .15, center.y - rise, center.x + width, center.y + rise * .2)
      .stroke({width: Math.max(.65, width * .029), color: 0x8baeb0, alpha: .19, cap: 'round'});
    if (i % 7 === 0) {
      ripples.moveTo(center.x - width * .55, center.y + rise * 1.4)
        .quadraticCurveTo(center.x, center.y + rise * 2.3, center.x + width * .45, center.y + rise * 1.5)
        .stroke({width: .7, color: 0x8baeb0, alpha: .14, cap: 'round'});
    }
  }
  const rings = mobile ? [[-.42, -.22]] : [[-1.46, .18], [-.42, -.22], [1.35, .28], [5.2, -.19]];
  for (const [z, offset] of rings) {
    const bank = sampleRiver(z);
    const {x, y} = project(screen, bank.x + bank.half * offset, 0, z);
    const width = (project(screen, bank.x + bank.half * .16, 0, z).x - project(screen, bank.x, 0, z).x);
    for (const [scale, alpha] of [[.62, .28], [1, .19], [1.42, .12]]) {
      const radius = width * scale;
      const rise = radius * .145;
      ripples.moveTo(x - radius, y).quadraticCurveTo(x - radius * .08, y - rise * 1.9, x + radius * .73, y - rise * .44)
        .moveTo(x - radius * .59, y + rise * .72).quadraticCurveTo(x + radius * .42, y + rise * 1.6, x + radius, y + rise * .12)
        .stroke({width: Math.max(.8, width * .035), color: 0x9bbeba, alpha, cap: 'round'});
    }
  }

}
