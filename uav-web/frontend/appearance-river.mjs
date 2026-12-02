export function paintRiverSurface({reflections, ripples, screen, sampleRiver, shoreline, project, trees}) {
  reflections.clear();
  ripples.clear();
  const mobile = screen.width < 640;

  for (const [index, tree] of trees.entries()) {
    const bank = sampleRiver(tree.z);
    const edge = shoreline(bank, tree.side);
    if (Math.abs(tree.x - edge) > .15 || (mobile && index % 2)) continue;
    const base = project(screen, tree.x, 0, tree.z);
    const tip = project(screen, tree.x, tree.size, tree.z);
    const height = (base.y - tip.y) * .75;
    if (height <= 0 || base.y < screen.height * .38 || base.y > screen.height * 1.05) continue;
    const width = height * (tree.broadleaf ? .32 : .24);
    for (let band = 0; band < 5; band++) {
      const t = (band + .5) / 5;
      const spread = width * (tree.broadleaf ? Math.sin(t * Math.PI) : t);
      const drift = Math.sin(index * 7 + band * 2.3) * width * .16;
      const y = base.y + height * t;
      const thickness = Math.max(.7, height * .11);
      reflections.ellipse(base.x + drift, y, Math.max(.5, spread), thickness)
        .fill({color: tree.color, alpha: .07});
    }
  }

  const count = mobile ? 14 : 27;
  for (let i = 0; i < count; i++) {
    const z = .1 + (i * 7.13 % 11);
    const bank = sampleRiver(z);
    const offset = Math.sin(i * 12.7) * .65;
    const x = bank.x + bank.half * offset;
    const center = project(screen, x, 0, z);
    const edge = project(screen, x + bank.half * (.12 + .08 * (i % 3)), 0, z);
    const width = Math.abs(edge.x - center.x);
    const rise = Math.max(.5, width * .09);
    ripples.moveTo(center.x - width, center.y)
      .quadraticCurveTo(center.x - width * .15, center.y - rise, center.x + width, center.y + rise * .2)
      .stroke({width: Math.max(.65, width * .04), color: 0x8baeb0, alpha: .18, cap: 'round'});
    if (i % 7 === 0) {
      ripples.moveTo(center.x - width * .55, center.y + rise * 1.4)
        .quadraticCurveTo(center.x, center.y + rise * 2.3, center.x + width * .45, center.y + rise * 1.5)
        .stroke({width: .7, color: 0x8baeb0, alpha: .14, cap: 'round'});
    }
  }
}
