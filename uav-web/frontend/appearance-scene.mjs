import { Application, Assets, Container, FillGradient, Graphics, Particle, ParticleContainer, Rectangle, Sprite, Texture } from './vendor/pixi.min.mjs';
import { createRiverTextures, paintRiverSurface } from './appearance-river.mjs';

const seasons = {
  spring: {mountain: 0x415a55, bank: 0x365446, trees: [0x6a9a64, 0xb78688, 0x789b69], pine: 0x315c49, leaf: 0xd7a3a6},
  summer: {mountain: 0x344f49, bank: 0x244839, trees: [0x386b46, 0x477750, 0x315c42], pine: 0x214b38, leaf: 0x739565},
  autumn: {mountain: 0x514b43, bank: 0x514638, trees: [0xb6683f, 0x9c4939, 0xc08a4a], pine: 0x3a5040, leaf: 0xc27a49},
  winter: {mountain: 0x46545b, bank: 0x3c4b4c, trees: [0x697b77, 0x85908a, 0x5c6f6b], pine: 0x405955, leaf: 0xb2c1bb},
};

const ridges = [
  {z: 19, rock: 0x283c4a, lit: 0x344c59,
    peaks: [[-1.65, .71, .48], [-1.0, .77, .91], [-.24, .71, .69], [.49, .85, 1.07], [1.3, .86, .77], [1.97, .67, .59]]},
  {z: 13, rock: 0x203641, lit: 0x2a444d,
    peaks: [[-1.32, .64, .64], [-.79, .66, .82], [-.16, .60, .43], [.47, .58, .77], [1.02, .70, .91], [1.59, .64, .54]]},
  {z: 9, rock: 0x192f35, lit: 0x233b41,
    peaks: [[-.85, .51, .52], [-.47, .48, .37], [.67, .54, .34], [1.02, .53, .58]]},
];

const river = [
  {z: 20, x: .20, half: .04},
  {z: 15, x: .30, half: .09},
  {z: 11, x: .27, half: .125},
  {z:  7, x: .065, half: .19},
  {z:  4, x: -.19, half: .22},
  {z:   1.0, x: -.11, half: .29},
  {z:  -.15, x: -.10, half: .385},
  {z:   -.9, x: -.04, half: .355},
  {z: -1.48, x: -.025, half: .36},
  {z:  -2.0, x: .02, half: .36},
];

function project({width, height}, x, y, z) {
  const depth = 8 / (8 + z);
  return {
    x: width * (.5 + x * depth),
    y: height * (.35 + (.51 - y) * depth),
  };
}

function triangle(graphic, a, b, c, color) {
  graphic.poly([a, b, c]).fill(color);
}

function shade(color, light) {
  const channel = shift => Math.min(255, Math.round(((color >> shift) & 255) * light));
  return (channel(16) << 16) | (channel(8) << 8) | channel(0);
}

function mixMountainColor(depthColor, seasonColor) {
  return [16, 8, 0].reduce((rgb, shift) => {
    const depth = (depthColor >> shift) & 255;
    const season = (seasonColor >> shift) & 255;
    return rgb * 256 + Math.round((depth + season) / 2);
  }, 0);
}

function paintSlope(graphic, screen, crest, low, high, rock) {
  const divisions = screen.width < 640 ? 8 : 12;
  const vertices = [];
  const seed = crest.x * 17 + crest.z;
  for (let row = 0; row <= divisions; row++) {
    const downhill = row / divisions;
    const points = [];
    for (let col = 0; col <= row; col++) {
      const across = col / divisions;
      const inside = col * (row - col) * (divisions - row) / divisions ** 3;
      const x = crest.x + (low.x - crest.x) * downhill + (high.x - low.x) * across;
      const y = crest.y * (1 - downhill) + Math.sin(row * 1.8 + col * 1.4 + seed) * inside * .9;
      const z = crest.z + (low.z - crest.z) * downhill + (high.z - low.z) * across;
      const point = project(screen, x, y, z);
      if (screen.width < 640) point.y += screen.height * .18;
      points.push(point);
    }
    vertices.push(points);
  }
  for (let row = 1; row <= divisions; row++) {
    for (let col = 0; col < row; col++) {
      const light = 1.03 + .13 * Math.sin(row * .83 + col * 1.12 + seed)
        + .08 * Math.cos(row * 2.3 - col * 2.8);
      const left = vertices[row][col];
      const right = vertices[row][col + 1];
      const tip = vertices[row - 1][col];
      triangle(graphic, left, right, tip, shade(rock, light));
      if (col < row - 1) {
        triangle(graphic, tip, right, vertices[row - 1][col + 1], shade(rock, light * .89));
      }
    }
  }
}

function paintMountain(graphic, screen, z, [x, half, height], rock, lit, snow) {
  const crest = {x, y: height, z};
  const ridge = {x: x + half * .25, z: z - 2};
  paintSlope(graphic, screen, crest, {x: x - half, z: z + 1}, ridge, lit);
  paintSlope(graphic, screen, crest, ridge, {x: x + half, z}, rock);
  if (snow) {
    const top = project(screen, x, height, z);
    const left = project(screen, x - half * .14, height * .86, z + .14);
    const right = project(screen, x + half * .14, height * .86, z);
    if (screen.width < 640) for (const point of [top, left, right]) point.y += screen.height * .18;
    triangle(graphic, top, left, right, 0x8c9c9d);
  }
}

function paintPine(land, crown, screen, x, z, size, light, dark) {
  const base = project(screen, x, 0, z);
  const tip = project(screen, x, size, z);
  const height = base.y - tip.y;
  const half = height * .24;
  land.rect(base.x - half * .12, base.y - height * .22, half * .24, height * .24).fill(dark);
  for (let tier = 4; tier >= 0; tier--) {
    const top = tip.y + tier * height * .15;
    const bottom = top + height * .36;
    const spread = half * (.45 + tier * .14);
    const crest = {x: base.x, y: top};
    const center = {x: base.x, y: bottom - height * .05};
    triangle(crown, crest, {x: base.x - spread, y: bottom}, center, light);
    triangle(crown, crest, center, {x: base.x + spread, y: bottom}, dark);
  }
}

function paintBroadleaf(land, crown, screen, x, z, size, color) {
  const base = project(screen, x, 0, z);
  const height = base.y - project(screen, x, size, z).y;
  const spread = height * .33;
  land.poly([
    {x: base.x - spread * .14, y: base.y},
    {x: base.x - spread * .05, y: base.y - height * .74},
    {x: base.x + spread * .13, y: base.y - height * .68},
    {x: base.x + spread * .11, y: base.y},
  ]).fill(0x3a3b32);
  for (const [dx, dy, radius, tone] of [[.41, .50, .78, .83], [-.51, .56, .72, .95], [-.05, .74, .90, 1.09]]) {
    const cx = base.x + dx * spread;
    const cy = base.y - dy * height;
    const r = spread * radius;
    const edge = [
      {x: cx - r, y: cy + r * .19},
      {x: cx - r * .69, y: cy - r * .71},
      {x: cx + r * .13, y: cy - r},
      {x: cx + r * .78, y: cy - r * .62},
      {x: cx + r, y: cy + r * .23},
      {x: cx + r * .45, y: cy + r * .81},
      {x: cx - r * .45, y: cy + r * .73},
    ];
    const core = {x: cx - r * .22, y: cy - r * .11};
    for (let side = 0; side < edge.length; side++) {
      triangle(crown, core, edge[side], edge[(side + 1) % edge.length],
        shade(color, tone * (1.12 - side * .065)));
    }
  }
}

function paintBankCluster(land, screen, plants, x, z, side, variation, bloom) {
  const {x: px, y: py} = project(screen, x, 0, z);
  const radius = Math.min(screen.width * 1.55, screen.height) * (.010 + .010 * variation) * 8 / (8 + z);
  const point = (dx, dy) => ({x: px + side * radius * dx, y: py + radius * dy});
  land.poly([point(-1.48, .18), point(-.71, -.31), point(.7, -.28),
    point(1.72, .02), point(1.23, .31), point(-.58, .37)])
    .fill({color: 0x172b2d, alpha: .6});

  for (const [dx, dy, size] of [[-.69, -.08, .36], [0, .09, .92], [.79, .19, .51]]) {
    const left = point(dx - size, dy);
    const right = point(dx + size, dy - .05);
    const ridge = point(dx + size * .12, dy - size * (.28 + variation * .28));
    const base = point(dx + size * .23, dy + size * .15);
    triangle(land, left, ridge, base, shade(0x445351, .82 + variation * .23));
    triangle(land, ridge, right, base, 0x303f3e);
    triangle(land, left, base, right, 0x293e3d);
  }

  for (const [root, lean] of [[.53, -.51], [.77, .13], [.92, .56], [1.24, .33]]) {
    const height = (.62 + variation * .45) * (1 - Math.abs(lean) * .52);
    const foot = point(root, .13);
    const curve = point(root + lean * .29, -height * .34);
    const tip = point(root + lean * .76, -height);
    plants.moveTo(foot.x, foot.y).quadraticCurveTo(curve.x, curve.y, tip.x, tip.y)
      .stroke({width: Math.max(.65, radius * .08), color: 0x59674e, alpha: .84});
    if (bloom && root >= .77 && root <= .92) {
      plants.circle(tip.x, tip.y, radius * .085).fill(0x879479);
    }
  }
}

function sampleRiver(z) {
  z = Math.max(river.at(-1).z, Math.min(river[0].z, z));
  const index = Math.max(1, river.findIndex(bank => bank.z <= z));
  const far = river[index - 1];
  const near = river[index];
  const before = river[Math.max(0, index - 2)];
  const after = river[Math.min(river.length - 1, index + 1)];
  const length = near.z - far.z;
  const t = (z - far.z) / length;
  const curve = key => {
    const start = (near[key] - before[key]) * length / (near.z - before.z);
    const end = (after[key] - far[key]) * length / (after.z - far.z);
    return far[key] + t * (start + t * (3 * (near[key] - far[key]) - 2 * start - end
      + t * (2 * (far[key] - near[key]) + start + end)));
  };
  return {z, x: curve('x'), half: curve('half')};
}

function shoreline({x, half, z}, side) {
  const scallop = .016 * Math.sin(z * 1.73 + side * 1.8) + .009 * Math.sin(z * .92 - side);
  return x + side * half * (1 + scallop / .34);
}

function trailCenter(bank) {
  return shoreline(bank, 1) + .072 + .017 * Math.sin(bank.z * .81 + .4);
}

function rootedGraphic(layer, screen, x, z, y = 0) {
  const graphic = new Graphics();
  graphic.position.copyFrom(project(screen, x, y, z));
  graphic.pivot.copyFrom(graphic.position);
  layer.addChild(graphic);
  return graphic;
}

function paintLandscape(land, foliage, screen, riverGradient, season) {
  const plants = [];
  land.clear();
  const farBank = project(screen, 0, 0, river[0].z).y;
  land.rect(0, farBank, screen.width, screen.height - farBank).fill(0x14262b);

  for (const {z, peaks, rock, lit} of ridges) {
    const seasonalRock = mixMountainColor(rock, season.mountain);
    const seasonalLight = mixMountainColor(lit, season.mountain);
    for (const peak of peaks) paintMountain(land, screen, z, peak, seasonalRock, seasonalLight, season === seasons.winter);
  }

  const depth = river[0].z - river.at(-1).z;
  const samples = Array.from({length: 89}, (_, i) => sampleRiver(river[0].z - depth * i / 88));
  const ribbon = (first, second, color) => {
    const edge = locate => samples.map(bank => project(screen, locate(bank), 0, bank.z));
    land.poly([...edge(first), ...edge(second).reverse()]).fill(color);
  };
  ribbon(bank => shoreline(bank, -1), bank => shoreline(bank, 1), riverGradient);
  for (const side of [-1, 1]) {
    const offset = (bank, distance) => shoreline(bank, side) + side * distance * Math.min(1, bank.half * 4);
    const shallows = bank => shoreline(bank, side) - side * bank.half * (.25 + .06 * Math.sin(bank.z * 1.2 + side));
    ribbon(shallows, bank => offset(bank, -.019), {color: 0x746b51, alpha: .20});
    ribbon(bank => offset(bank, -.030), bank => offset(bank, .045 + .022 * Math.sin(bank.z * 1.20 + side)),
      season.bank);
    ribbon(bank => offset(bank, -.024 - .012 * Math.sin(bank.z * 1.14 - side)),
      bank => offset(bank, .013 + .009 * Math.sin(bank.z * 2.06 + side)), shade(season.bank, 1.16));
  }
  for (const side of [-1, 1]) {
    for (const [index, z] of [-1.5, -.88, .21, 1.35, 3.0, 4.55].entries()) {
      const bank = sampleRiver(z + side * .17);
      const {x, y} = project(screen, shoreline(bank, side) - side * bank.half * (.15 + index % 3 * .045), 0, bank.z);
      const size = Math.min(screen.width * 1.4, screen.height) * (.003 + index % 3 * .001);
      land.poly([x - size, y, x - size * .32, y - size * .38, x + size * .53, y - size * .24,
        x + size, y + size * .20, x - size * .47, y + size * .37])
        .fill({color: 0x756b52, alpha: .15});
    }
  }
  const trailWidth = bank => .022 + .009 * Math.sin(bank.z * .99 + .8);
  ribbon(bank => trailCenter(bank) - trailWidth(bank), bank => trailCenter(bank) + trailWidth(bank), 0x2a3b36);

  const detailDepths = [20, 15, 11, 7, 4, 1, -2];
  for (let i = 2; i < detailDepths.length; i++) {
    const far = detailDepths[i - 1];
    const near = detailDepths[i];
    const count = screen.width < 640 ? 3 : 5;
    for (const side of [-1, 1]) {
      for (let detail = 1; detail <= count; detail++) {
        const variation = Math.sin(i * 22 + detail * 29 + side * 7) * .5 + .5;
        if (variation < .24) continue;
        const distance = (detail + variation * .64 - .32) / (count + 1);
        const z = far + (near - far) * distance;
        const x = shoreline(sampleRiver(z), side) + side * (.004 + .026 * variation);
        const reeds = z < 4 ? rootedGraphic(foliage, screen, x, z) : land;
        if (reeds !== land) plants.push({graphic: reeds, z, x, flex: .19, lag: .10});
        paintBankCluster(land, screen, reeds, x, z, side, variation, i >= 4 && variation > .67);
      }
    }
  }

  const trees = [];
  for (const z of detailDepths.slice(0, -1)) {
    const count = screen.width < 640 ? 8 : 14;
    const far = z > 11;
    for (const side of [-1, 1]) {
      for (let i = 0; i < count; i++) {
        const variation = Math.sin(i * 18 + z * 4 + side) * .5 + .5;
        const distance = (side > 0 ? .14 : .055) + (i + variation) * .054;
        const treeZ = z - variation * 1.4;
        const treeX = shoreline(sampleRiver(treeZ), side) + side * distance;
        const broadleaf = !far && (i + (side < 0 ? 0 : 2)) % 4 === 1;
        const size = broadleaf ? .14 + variation * .12 : .11 + variation * .11;
        const color = broadleaf ? season.trees[i % 3] : shade(season.pine, far ? .8 : 1);
        trees.push({x: treeX, z: treeZ, size, side, color, broadleaf});
        const joint = size * (broadleaf ? .39 : .19);
        const tree = z <= 7 && (broadleaf || i < 7) ? rootedGraphic(foliage, screen, treeX, treeZ, joint) : land;
        if (tree !== land) {
          const flex = (broadleaf ? .21 : .10) * (.72 + variation * .49);
          plants.push({graphic: tree, z: treeZ, x: treeX, flex, lag: .28 + variation * .24});
        }
        if (broadleaf) {
          paintBroadleaf(land, tree, screen, treeX, treeZ, size, color);
        } else {
          paintPine(land, tree, screen, treeX, treeZ, size, color, far ? 0x1d383a : 0x132c2c);
        }
      }
    }
  }
  return {samples, trees, plants};
}

function windAt(time, x, z) {
  const phase = time - x * 2.8 + z * .21;
  const gust = (.5 + .5 * Math.sin(phase * .57 + Math.sin(phase * .23) * 1.1)) ** 4;
  const swell = .5 + .5 * Math.sin(phase * .31 + 1.2);
  return .14 + gust * (.37 + swell * .61) + Math.sin(phase * 1.73) * .10 + Math.sin(phase * 3.05 + z) * .05;
}

function createLeaves(layer, texture) {
  return Array.from({length: 16}, (_, i) => {
    const particle = new Particle({texture, anchorX: .5, anchorY: .5,
      tint: i % 3 === 0 ? 0xb79b5f : 0x829469});
    layer.addParticle(particle);
    return {particle, phase: i * .618 % 1, z: -1.35 + (i * 3.71 % 9),
      start: i % 4 === 0 ? .24 : -.49 + (i * .137 % .22), height: .16 + (i * .137 % .23)};
  });
}

const carrierUrl = new URL('./elf-courier.webp', import.meta.url).href;
const carrierWidth = 104;
const carrierHeight = 152;
const carrierFrames = 8;

export async function createScene(onLost) {
  const host = document.createElement('div');
  host.id = 'uav-scene';
  host.setAttribute('aria-hidden', 'true');
  const app = new Application();
  let mistTexture, leafTexture, riverTextures, skyGlow;
  try {
    await app.init({ resizeTo: window, backgroundAlpha: 0, antialias: true, preference: 'webgl', resolution: Math.min(devicePixelRatio || 1, 1.5), autoDensity: true });
    host.append(app.canvas);
    const land = new Graphics();
    skyGlow = [
      new FillGradient({type: 'radial', colorStops: [{offset: 0, color: '#ffbc6688'}, {offset: 1, color: '#ffbc6600'}]}),
      new FillGradient({type: 'radial', colorStops: [{offset: 0, color: '#b5d5ff55'}, {offset: 1, color: '#b5d5ff00'}]}),
    ];
    const sun = new Graphics().circle(0, 0, 55).fill(skyGlow[0]).circle(0, 0, 18).fill(0xffd59b);
    const moon = new Graphics().circle(0, 0, 38).fill(skyGlow[1]).circle(0, 0, 13).fill(0xe5eced);
    const shadows = new Container();
    let daylight;
    let seasonName = 'summer';
    const mistGradient = new FillGradient({
      type: 'radial',
      colorStops: [
        {offset: 0, color: '#88acb52c'},
        {offset: 1, color: '#88acb500'},
      ],
    });
    const mistShape = new Graphics().ellipse(64, 64, 64, 64).fill(mistGradient);
    mistTexture = app.renderer.generateTexture(mistShape);
    mistShape.destroy();
    mistGradient.destroy();
    const leafShape = new Graphics().poly([0, 2, 3, 0, 8, 1.2, 5, 3.8]).fill(0xffffff);
    leafTexture = app.renderer.generateTexture(leafShape);
    leafShape.destroy();
    const mist = new ParticleContainer({texture: mistTexture, dynamicProperties: {vertex: true}});
    const mistLayers = Array.from({length: 3}, () => new Particle({texture: mistTexture, anchorX: .5, anchorY: .5}));
    mist.addParticle(...mistLayers);
    riverTextures = createRiverTextures();
    const water = new Container();
    const waterMask = new Graphics();
    const foliage = new Container();
    const airborne = new ParticleContainer({texture: leafTexture, dynamicProperties: {vertex: true, rotation: true, color: true}});
    const leaves = createLeaves(airborne, leafTexture);
    water.mask = waterMask;
    const leftPine = new Graphics();
    const rightPine = new Graphics();
    app.stage.addChild(sun, moon, land, shadows, waterMask, water, mist, foliage);
    const riverGradient = new FillGradient({
      colorStops: [
        {offset: 0, color: 0x415558},
        {offset: .44, color: 0x2a4449},
        {offset: 1, color: 0x1b3037},
      ],
    });
    const icon = new Graphics();
    const frameSize = 16;
    const frameCount = 12;
    for (let frame = 0; frame < frameCount; frame++) {
      const x = frame * frameSize + 8;
      const angle = frame * Math.PI * 2 / frameCount;
      icon.circle(x, 8, 5.5).stroke({ width: 1.4, color: 0x7dd3fc, alpha: 0.35 });
      icon.circle(x + 5.5 * Math.cos(angle), 8 + 5.5 * Math.sin(angle), 1.5).fill(0x7dd3fc);
    }
    const iconUrl = app.renderer.extract.canvas({
      target: icon, frame: new Rectangle(0, 0, frameSize * frameCount, frameSize), resolution: 1,
    }).toDataURL();
    icon.destroy();

    const strip = await Assets.load(carrierUrl).catch(() => null);
    const frames = strip ? Array.from({length: carrierFrames}, (_, index) => new Texture({
      source: strip.source, frame: new Rectangle(index * carrierWidth, 0, carrierWidth, carrierHeight),
    })) : [];
    const contactShadow = new Graphics().ellipse(0, 0, 16, 3.5).fill({color: 0x0d1917, alpha: .52});
    const courier = new Sprite(frames[0] || Texture.EMPTY);
    courier.anchor.set(.48, .95);
    contactShadow.visible = courier.visible = false;
    const parcelShape = new Graphics()
      .roundRect(1, 6, 30, 22, 3).fill(0xc89b6c)
      .rect(1, 6, 30, 6).fill(0xa87f52)
      .rect(13, 6, 5, 22).fill(0xe4d6b8)
      .rect(1, 14, 30, 3).fill(0xe4d6b8);
    const parcelTexture = app.renderer.generateTexture(parcelShape);
    parcelShape.destroy();
    const parcel = new Sprite(parcelTexture);
    parcel.anchor.set(.5, 1);
    parcel.visible = false;
    app.stage.addChild(leftPine, rightPine, airborne);

    // 原生 overlay 让角色与包裹停在前景面板之上，但层级低于可操作控件。
    const courierOverlay = document.createElement('div');
    courierOverlay.id = 'uav-courier-overlay';
    courierOverlay.setAttribute('aria-hidden', 'true');
    courierOverlay.hidden = true;
    const courierSprite = document.createElement('div');
    courierSprite.className = 'uav-courier-sprite';
    courierSprite.style.backgroundImage = `url("${carrierUrl}")`;
    const courierParcel = document.createElement('div');
    courierParcel.className = 'uav-courier-parcel';
    courierParcel.hidden = true;
    courierOverlay.append(courierSprite, courierParcel);

    let time = 0;
    let walkTime = 0;
    let courierActive = false;
    let delivering = false;
    let deliverStart = 0;
    let plants;
    let animateWater;

    function positionCourier() {
      const route = walkTime / 24 % 1;
      const z = 1.15 - route * 2.05;
      const screen = app.screen;
      const feet = project(screen, trailCenter(sampleRiver(z)), 0, z);
      courier.position.copyFrom(feet);
      contactShadow.position.copyFrom(feet);
      const scale = Math.min(screen.width * 1.6, screen.height) * .00082 * 8 / (8 + z);
      const ahead = z - .02;
      const direction = Math.sign(project(screen, trailCenter(sampleRiver(ahead)), 0, ahead).x - feet.x);
      courier.scale.set(scale * (direction || 1), scale);
      contactShadow.scale.set(scale * 1.4);
      const frame = Math.floor(walkTime * carrierFrames / 1.2) % carrierFrames;
      courier.texture = frames[frame];
      contactShadow.alpha = courier.alpha = Math.min(1, .25 + route * 12, .25 + (1 - route) * 12);
      const overlayOffset = screen.width < 640 ? -3 : Math.max(28, Math.min(92, screen.width * .064));
      const halfWidth = carrierWidth * scale * .48;
      const rightBound = screen.width - overlayOffset - halfWidth;
      const x = Math.min(feet.x, rightBound);
      courierSprite.style.backgroundPosition = `${-frame * carrierWidth}px 0`;
      courierSprite.style.opacity = courier.alpha;
      courierSprite.style.transform = `translate3d(${x}px, ${feet.y}px, 0) scale(${scale * (direction || 1)}, ${scale})`;
      courierOverlay.hidden = !courier.visible;
    }
    function animate() {
      const screen = app.screen;
      for (const {graphic, x, z, flex, lag} of plants) {
        graphic.skew.x = windAt(time - lag, x, z) * flex;
      }
      for (const [i, layer] of mistLayers.entries()) {
        layer.x = screen.width * ([.48, .67, .37][i]) + screen.width * (.012 + i * .006) * Math.sin(time * (.10 + i * .025) + i)
          + screen.width * .004 * windAt(time, i * .3, 15 - i * 4);
      }
      animateWater(time, windAt);
      for (const [i, {particle, phase, z, start, height}] of leaves.entries()) {
        if (screen.width < 640 && i >= 9) {
          particle.alpha = 0;
          continue;
        }
        const age = (time / (8 + i % 4) + phase) % 1;
        const wind = windAt(time, start, z);
        const x = start + .34 * age + .026 * wind * Math.sin(age * Math.PI);
        const y = height * (1 - age) + .015 * Math.sin(time * 2.1 + i);
        const point = project(screen, x, y, z - age * .45);
        particle.x = point.x;
        particle.y = point.y;
        const size = Math.min(screen.width * 1.5, screen.height) / 760 * 8 / (8 + z);
        particle.scaleX = size;
        particle.scaleY = size * (.33 + .67 * Math.abs(Math.sin(time * 3.2 + i)));
        particle.rotation = .3 + Math.sin(time * 2.5 + i) * .72 + wind * .28;
        particle.alpha = .70 * Math.min(1, age * 10, (1 - age) * 7);
      }
      if (courier.visible) positionCourier();
    }

    function applyDaylight() {
      if (!daylight) return;
      const {width, height} = app.screen;
      for (const [graphic, body] of [[sun, daylight.sun], [moon, daylight.moon]]) {
        const y = width < 640 ? .43 - (.43 - body.y) * .58 : body.y;
        graphic.position.set(width * body.x, height * y);
        graphic.alpha = body.alpha;
      }
      land.tint = foliage.tint = leftPine.tint = rightPine.tint = daylight.tint;
      for (const shadow of shadows.children) {
        shadow.skew.x = daylight.shadow.direction * .8;
        shadow.scale.y = daylight.shadow.length;
      }
      shadows.alpha = daylight.shadow.alpha;
    }

    function resize() {
      const screen = app.screen;
      const {width, height} = screen;
      for (const child of foliage.removeChildren()) child.destroy();
      for (const child of water.removeChildren()) child.destroy({children: true, context: true});
      const {samples, trees, plants: nextPlants} = paintLandscape(land, foliage, screen, riverGradient, seasons[seasonName]);
      plants = nextPlants;
      const edge = side => samples.map(bank => project(screen, shoreline(bank, side) - side * bank.half * .08, 0, bank.z));
      waterMask.clear().poly([...edge(-1), ...edge(1).reverse()]).fill(0xffffff);
      for (const [i, layer] of mistLayers.entries()) {
        layer.y = height * ([.445, .49, .53][i]);
        layer.scaleX = width * ([.56, .48, .44][i]) * 2 / mistTexture.width;
        layer.scaleY = height * ([.033, .038, .03][i]) * 2 / mistTexture.height;
      }
      for (const [pine, side, z, size, setback] of [[leftPine, -1, .5, .34, .024], [rightPine, 1, -.5, .46, .124]]) {
        const x = shoreline(sampleRiver(z), side) + side * setback;
        const joint = project(screen, x, size * .19, z);
        const color = seasons[seasonName].pine;
        trees.push({x, z, size, side, color, broadleaf: false});
        pine.clear();
        paintPine(land, pine, screen, x, z, size, color, 0x102626);
        pine.pivot.copyFrom(joint);
        pine.position.copyFrom(joint);
        plants.push({graphic: pine, x, z, flex: side < 0 ? .087 : .069, lag: .38 + side * .08});
      }
      for (const child of shadows.removeChildren()) child.destroy();
      for (const tree of trees) {
        const base = project(screen, tree.x, 0, tree.z);
        const tip = project(screen, tree.x, tree.size, tree.z);
        const length = base.y - tip.y;
        const shadow = new Graphics().poly([-length * .08, 0, length * .08, 0,
          length * .13, length * .65, -length * .13, length * .65]).fill(0x080f19);
        shadow.position.copyFrom(base);
        shadows.addChild(shadow);
      }
      animateWater = paintRiverSurface({water, screen, sampleRiver, shoreline, project, trees, textures: riverTextures});
      for (const {particle} of leaves) particle.tint = seasons[seasonName].leaf;
      animate();
      if (delivering) placeParcel(Math.min(1, (performance.now() - deliverStart) / DELIVERY_LAND_MS));
      applyDaylight();
      app.render();
    }

    // Descent lands within the first 700ms; the grounded parcel holds for about 200ms.
    const DELIVERY_LAND_MS = 700;
    const DELIVERY_MS = 900;
    function deliver() {
      if (delivering || !frames.length) return;
      delivering = true;
      deliverStart = performance.now();
      if (!courier.visible) {
        contactShadow.visible = courier.visible = true;
        positionCourier();
      }
      parcel.visible = true;
      updateDelivery();
    }
    function stopDelivery() {
      delivering = false;
      parcel.visible = false;
      courierParcel.hidden = true;
      app.render();
    }
    function placeParcel(t) {
      const ease = t * t * (3 - 2 * t);
      const scale = courier.scale.y;
      const dir = Math.sign(courier.scale.x) || 1;
      parcel.position.set(
        courier.position.x + dir * (10 + 14 * ease) * scale,
        courier.position.y - (1 - ease) * 104 * scale,
      );
      parcel.scale.set(scale * 1.15 * (1 + .12 * Math.sin(t * Math.PI)));
      courierParcel.hidden = !parcel.visible || !courier.visible;
      courierParcel.style.transform = `translate3d(${parcel.position.x}px, ${parcel.position.y}px, 0) scale(${parcel.scale.x})`;
    }
    function updateDelivery() {
      const elapsed = performance.now() - deliverStart;
      placeParcel(Math.min(1, elapsed / DELIVERY_LAND_MS));
      if (elapsed < DELIVERY_MS) return;
      stopDelivery();
      // Keep the walked-to spot: resume the route while transferring, otherwise exit.
      if (courierActive) positionCourier();
      else {
        contactShadow.visible = courier.visible = false;
        courierOverlay.hidden = true;
      }
      app.render();
    }

    app.ticker.maxFPS = 24;
    app.ticker.add(ticker => {
      const elapsed = Math.min(ticker.deltaMS, 100) / 1000;
      time += elapsed;
      if (courier.visible && !delivering) walkTime += elapsed;
      if (delivering) updateDelivery();
      animate();
    });
    app.renderer.on('resize', resize);
    resize();
    const lost = event => {
      event.preventDefault();
      onLost();
    };
    app.canvas.addEventListener('webglcontextlost', lost);
    return {
      icon: iconUrl,
      carrier: strip ? carrierUrl : null,
      mount: () => {document.body.prepend(host);document.body.append(courierOverlay);},
      start: () => app.start(),
      stop: () => app.stop(),
      setSeason(value) {
        if (!seasons[value] || seasonName === value) return;
        seasonName = value;
        resize();
      },
      setDaylight(value) {
        daylight = value;
        applyDaylight();
        app.render();
      },
      setDownloading(active) {
        courierActive = active && frames.length > 0;
        const show = courierActive;
        if (courier.visible === show) return;
        // 演出中不藏角色也不停止:結束時依 courierActive 續走或退場。
        if (!show && delivering) return;
        contactShadow.visible = courier.visible = show;
        // 河岸預設腳點靠後且露出，避免被書本或星印蓋住；送達用同一段。
        walkTime = 19;
        if (show) positionCourier();
        else courierOverlay.hidden = true;
        app.render();
      },
      deliver,
      stopDelivery,
      destroy() {
        app.renderer.off('resize', resize);
        app.canvas.removeEventListener('webglcontextlost', lost);
        app.destroy({ removeView: true }, {children: true, context: true});
        mistTexture.destroy(true);
        leafTexture.destroy(true);
        parcelTexture.destroy(true);
        riverTextures.destroy();
        riverGradient.destroy();
        for (const glow of skyGlow) glow.destroy();
        for (const frame of frames) frame.destroy();
        host.remove();
        courierOverlay.remove();
      },
    };
  } catch (error) {
    if (app.renderer) app.destroy({ removeView: true }, {children: true, context: true});
    mistTexture?.destroy(true);
    leafTexture?.destroy(true);
    riverTextures?.destroy();
    for (const glow of skyGlow || []) glow.destroy();
    throw error;
  }
}
