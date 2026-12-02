import { Application, Assets, FillGradient, Graphics, Rectangle, Sprite, Texture } from './vendor/pixi.min.mjs';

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
  {z: 11, x: .26, half: .15},
  {z:  7, x: .07, half: .20},
  {z:  4, x: -.12, half: .22},
  {z:  1, x: -.08, half: .27},
  {z: -2, x: .10, half: .34},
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
      points.push(project(screen, x, y, z));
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

function paintMountain(graphic, screen, z, [x, half, height], rock, lit) {
  const crest = {x, y: height, z};
  const ridge = {x: x + half * .25, z: z - 2};
  paintSlope(graphic, screen, crest, {x: x - half, z: z + 1}, ridge, lit);
  paintSlope(graphic, screen, crest, ridge, {x: x + half, z}, rock);
}

function paintPine(graphic, screen, x, z, size, light, dark) {
  const base = project(screen, x, 0, z);
  const tip = project(screen, x, size, z);
  const height = base.y - tip.y;
  const half = height * .24;
  graphic.rect(base.x - half * .12, base.y - height * .22, half * .24, height * .24).fill(dark);
  for (let tier = 4; tier >= 0; tier--) {
    const top = tip.y + tier * height * .15;
    const bottom = top + height * .36;
    const spread = half * (.45 + tier * .14);
    const crest = {x: base.x, y: top};
    const center = {x: base.x, y: bottom - height * .05};
    triangle(graphic, crest, {x: base.x - spread, y: bottom}, center, light);
    triangle(graphic, crest, center, {x: base.x + spread, y: bottom}, dark);
  }
}

function paintBroadleaf(land, screen, x, z, size, color) {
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
      triangle(land, core, edge[side], edge[(side + 1) % edge.length],
        shade(color, tone * (1.12 - side * .065)));
    }
  }
}

function paintBankCluster(land, screen, x, z, side, variation, bloom) {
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
    land.moveTo(foot.x, foot.y).quadraticCurveTo(curve.x, curve.y, tip.x, tip.y)
      .stroke({width: Math.max(.65, radius * .08), color: 0x59674e, alpha: .84});
    if (bloom && root >= .77 && root <= .92) {
      land.circle(tip.x, tip.y, radius * .085).fill(0x879479);
    }
  }
}

function trailCenter(bank) {
  return bank.x + bank.half + .085;
}

function paintLandscape(land, water, screen) {
  land.clear();
  water.clear();
  const farBank = project(screen, 0, 0, river[0].z).y;
  land.rect(0, farBank, screen.width, screen.height - farBank).fill(0x14262b);

  for (const {z, peaks, rock, lit} of ridges) {
    for (const peak of peaks) paintMountain(land, screen, z, peak, rock, lit);
  }

  for (let i = 1; i < river.length; i++) {
    const far = river[i - 1];
    const near = river[i];
    const leftFar = project(screen, far.x - far.half, 0, far.z);
    const rightFar = project(screen, far.x + far.half, 0, far.z);
    const leftNear = project(screen, near.x - near.half, 0, near.z);
    const rightNear = project(screen, near.x + near.half, 0, near.z);
    land.poly([leftFar, rightFar, rightNear, leftNear]).fill(i % 2 ? 0x213d47 : 0x223f48);
    for (const side of [-1, 1]) {
      const edge = (bank, offset) => project(screen, bank.x + side * (bank.half + offset), 0, bank.z);
      const bankWidth = bank => .037 + .019 * (1 + Math.sin(bank.z * .83 + side));
      // The wet strip straddles the waterline so the terrain and shallows share one edge.
      land.poly([edge(far, -.017), edge(near, -.023), edge(near, bankWidth(near)),
        edge(far, bankWidth(far))]).fill(0x213432);
      land.poly([edge(far, -.010), edge(near, -.014), edge(near, .018), edge(far, .014)])
        .fill(0x293f3d);
    }

    const trailFar = trailCenter(far);
    const trailNear = trailCenter(near);
    land.poly([
      project(screen, trailFar - .026, 0, far.z),
      project(screen, trailFar + .026, 0, far.z),
      project(screen, trailNear + .028, 0, near.z),
      project(screen, trailNear - .028, 0, near.z),
    ]).fill(i % 2 ? 0x283a36 : 0x2b3d37);

    for (let row = 1; row <= 6; row++) {
      const depth = row / 7;
      const z = far.z + (near.z - far.z) * depth;
      const center = far.x + (near.x - far.x) * depth;
      const half = far.half + (near.half - far.half) * depth;
      for (let col = -2; col <= 2; col++) {
        const variation = Math.sin(row * 19 + col * 17 + i * 11);
        const x = center + (col + variation * .25) * half * .30;
        const a = project(screen, x - half * .10, 0, z);
        const b = project(screen, x + half * (.08 + .08 * variation), 0, z);
        const end = project(screen, x, 0, z - .16);
        triangle(land, a, b, end, shade(0x2e4b55, .87 + variation * .13));
        if ((row + col) % 3 === 0) {
          water.moveTo(a.x, a.y).lineTo(b.x, b.y)
            .stroke({width: i > 3 ? 1.2 : 1, color: 0x80a8b0, alpha: .34});
        }
      }
    }
  }

  for (let i = 2; i < river.length; i++) {
    const far = river[i - 1];
    const near = river[i];
    const count = screen.width < 640 ? 3 : 5;
    for (const side of [-1, 1]) {
      for (let detail = 1; detail <= count; detail++) {
        const variation = Math.sin(i * 22 + detail * 29 + side * 7) * .5 + .5;
        if (variation < .24) continue;
        const distance = (detail + variation * .64 - .32) / (count + 1);
        const z = far.z + (near.z - far.z) * distance;
        const x = far.x + (near.x - far.x) * distance;
        const half = far.half + (near.half - far.half) * distance;
        paintBankCluster(land, screen, x + side * (half + .015 + .017 * variation), z,
          side, variation, i >= 4 && variation > .67);
      }
    }
  }

  for (const {z, x, half} of river.slice(0, -1)) {
    const count = screen.width < 640 ? 8 : 14;
    const far = z > 11;
    for (const side of [-1, 1]) {
      for (let i = 0; i < count; i++) {
        const variation = Math.sin(i * 18 + z * 4 + side) * .5 + .5;
        const distance = half + (side > 0 ? .14 : .055) + (i + variation) * .054;
        const treeX = x + side * distance;
        const treeZ = z - variation * 1.4;
        if (!far && (i + (side < 0 ? 0 : 2)) % 4 === 1) {
          const canopy = i % 3 === 1 ? 0x78634a : i % 3 === 2 ? 0x6e5149 : 0x4a6449;
          paintBroadleaf(land, screen, treeX, treeZ, .14 + variation * .12, canopy);
        } else {
          paintPine(land, screen, treeX, treeZ, .11 + variation * .11,
            far ? 0x244244 : 0x1a3836, far ? 0x1d383a : 0x132c2c);
        }
      }
    }
  }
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
  try {
    await app.init({ resizeTo: window, backgroundAlpha: 0, antialias: true, preference: 'webgl', resolution: Math.min(devicePixelRatio || 1, 1.5), autoDensity: true });
    host.append(app.canvas);
    const land = new Graphics();
    const mist = new Graphics();
    const water = new Graphics();
    const leftPine = new Graphics();
    const rightPine = new Graphics();
    app.stage.addChild(land, mist, water, leftPine, rightPine);
    const mistGradient = new FillGradient({
      type: 'radial',
      colorStops: [
        {offset: 0, color: '#88acb52c'},
        {offset: 1, color: '#88acb500'},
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
    app.stage.addChildAt(contactShadow, 3);
    app.stage.addChildAt(courier, 4);

    let time = 0;
    let walkTime = 0;

    function positionCourier() {
      const route = walkTime / 24 % 1;
      const z = 1.15 - route * 2.05;
      const index = river.findIndex(bank => bank.z <= z);
      const far = river[index - 1];
      const near = river[index];
      const blend = (far.z - z) / (far.z - near.z);
      const x = trailCenter(far) + (trailCenter(near) - trailCenter(far)) * blend;
      const screen = app.screen;
      const feet = project(screen, x, 0, z);
      courier.position.copyFrom(feet);
      contactShadow.position.copyFrom(feet);
      const scale = Math.min(screen.width * 1.6, screen.height) * .00082 * 8 / (8 + z);
      const direction = Math.sign(project(screen, trailCenter(near), 0, near.z).x
        - project(screen, trailCenter(far), 0, far.z).x);
      courier.scale.set(scale * (direction || 1), scale);
      contactShadow.scale.set(scale * 1.4);
      courier.texture = frames[Math.floor(walkTime * carrierFrames / 1.2) % carrierFrames];
      contactShadow.alpha = courier.alpha = Math.min(1, .25 + route * 12, .25 + (1 - route) * 12);
    }
    function animate() {
      const width = app.screen.width;
      mist.x = width * .017 * Math.sin(time * .14);
      water.x = width * .003 * Math.sin(time * .63);
      water.alpha = .65 + .30 * Math.sin(time * .84);
      leftPine.rotation = Math.sin(time * .62) * .012;
      rightPine.rotation = Math.sin(time * .51 + 1.4) * .010;
      if (courier.visible) positionCourier();
    }

    function resize() {
      const screen = app.screen;
      const {width, height} = screen;
      paintLandscape(land, water, screen);
      mist.clear().ellipse(width * .58, height * .49, width * .61, height * .095).fill(mistGradient);
      for (const [pine, x, z, size] of [[leftPine, -.36, .5, .34], [rightPine, .38, -.5, .46]]) {
        const base = project(screen, x, 0, z);
        pine.clear();
        paintPine(pine, screen, x, z, size, 0x1c3937, 0x102626);
        pine.pivot.copyFrom(base);
        pine.position.copyFrom(base);
      }
      animate();
      app.render();
    }

    app.ticker.maxFPS = 24;
    app.ticker.add(ticker => {
      const elapsed = ticker.deltaMS / 1000;
      time += elapsed;
      if (courier.visible) walkTime += elapsed;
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
      mount: () => document.body.prepend(host),
      start: () => app.start(),
      stop: () => app.stop(),
      setDownloading(active) {
        const show = active && frames.length > 0;
        if (courier.visible === show) return;
        contactShadow.visible = courier.visible = show;
        walkTime = 4;
        if (show) positionCourier();
        app.render();
      },
      destroy() {
        app.renderer.off('resize', resize);
        app.canvas.removeEventListener('webglcontextlost', lost);
        app.destroy({ removeView: true }, { children: true });
        mistGradient.destroy();
        for (const frame of frames) frame.destroy();
        host.remove();
      },
    };
  } catch (error) {
    if (app.renderer) app.destroy({ removeView: true }, { children: true });
    throw error;
  }
}
