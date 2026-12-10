import {
  BoxGeometry, BufferGeometry, CatmullRomCurve3, Color, ConeGeometry, CylinderGeometry,
  DoubleSide, Float32BufferAttribute, Group, Mesh, MeshStandardMaterial, SphereGeometry,
  TubeGeometry, Vector3,
} from 'three/webgpu';

export const BOAT_LENGTH = 3.6;
export const BOAT_WIDTH = 1.14;

function hullPoint(u, angle) {
  const taper = Math.pow(Math.max(0.001, 1 - u * u), 0.7);
  const rim = 0.26 + 0.43 * Math.pow(Math.abs(u), 3);
  return new Vector3(
    u * BOAT_LENGTH * 0.5,
    rim - Math.sin(angle) * 0.56 * taper,
    Math.cos(angle) * BOAT_WIDTH * 0.5 * taper,
  );
}

function hullGeometry() {
  const positions = [];
  const colors = [];
  const indices = [];
  const colorsByPlank = ['#9d5630', '#864223', '#a35a30', '#6a351d', '#764121', '#5e361f',
    '#75431f', '#88502a', '#9d5630', '#a86332', '#874321', '#a15b2f'].map(hex => new Color(hex));
  const lengthSteps = 32;
  for (let plank = 0; plank < colorsByPlank.length; plank++) {
    const first = positions.length / 3;
    for (let i = 0; i <= lengthSteps; i++) {
      for (let edge = 0; edge <= 1; edge++) {
        const u = 2 * i / lengthSteps - 1;
        const angle = Math.PI * (plank + edge) / colorsByPlank.length;
        positions.push(...hullPoint(u, angle));
        const shade = 0.92 + 0.1 * Math.cos(i * 0.58 + plank * 1.7);
        const { r, g, b } = colorsByPlank[plank];
        colors.push(r * shade, g * shade, b * shade);
      }
      if (i < lengthSteps) {
        const a = first + 2 * i;
        indices.push(a, a + 1, a + 2, a + 1, a + 3, a + 2);
      }
    }
  }
  const geometry = new BufferGeometry();
  geometry.setAttribute('position', new Float32BufferAttribute(positions, 3));
  geometry.setAttribute('color', new Float32BufferAttribute(colors, 3));
  geometry.setIndex(indices);
  geometry.computeVertexNormals();
  return geometry;
}

export function createSamuraiBoat() {
  const boat = new Group();
  const materials = new Set();
  const geometries = new Set();

  function material(color, extra) {
    const result = new MeshStandardMaterial({ color, roughness: 0.8, ...extra });
    materials.add(result);
    return result;
  }

  function mesh(parent, geometry, paint, x = 0, y = 0, z = 0) {
    const object = new Mesh(geometry, paint);
    object.position.set(x, y, z);
    geometries.add(geometry);
    parent.add(object);
    return object;
  }

  const wood = material('#754625');
  const rim = material('#dfa66a');
  const navy = material('#273746');
  const lacquer = material('#a62e25');
  const skin = material('#e5ad7a');
  const gold = material('#f2be54');
  const ink = material('#241d1c');
  const box = new BoxGeometry();
  const ball = new SphereGeometry(1, 12, 8);

  mesh(boat, hullGeometry(), material('#ffffff', { side: DoubleSide, vertexColors: true }));
  for (const angle of [0, Math.PI]) {
    const rail = Array.from({ length: 17 }, (_, i) => hullPoint(i / 8 - 1, angle));
    mesh(boat, new TubeGeometry(new CatmullRomCurve3(rail), 32, 0.027, 5), rim);
  }
  for (let i = -4; i <= 4; i++) {
    mesh(boat, box, i % 2 === 0 ? wood : rim, i * 0.29, 0.2, 0)
      .scale.set(0.275, 0.06, 0.88 - i * i * 0.029);
  }

  const rider = new Group();
  boat.add(rider);
  mesh(rider, ball, navy, 0, 0.42).scale.set(0.43, 0.18, 0.40);
  mesh(rider, new CylinderGeometry(0.346, 0.282, 0.56, 8), navy, 0, 0.78);
  for (let row = 0; row < 3; row++) {
    const y = 0.56 + row * 0.136;
    const width = 0.58 + row * 0.043;
    const front = 0.28 + row * 0.015;
    mesh(rider, box, lacquer, 0, y, front).scale.set(width, 0.111, 0.115);
    mesh(rider, box, gold, 0, y + 0.040, front + 0.059).scale.set(width * 0.9, 0.020, 0.018);
    for (const side of [-1, 1]) {
      mesh(rider, box, navy, side * 0.174, y - 0.013, front + 0.059).scale.set(0.022, 0.060, 0.016);
    }
  }
  mesh(rider, ball, gold, 0, 0.951, 0.352).scale.set(0.059, 0.059, 0.017);
  for (const side of [-1, 1]) {
    const shoulder = new Group();
    shoulder.position.set(side * 0.44, 0.95, 0.09);
    shoulder.rotation.z = side * 0.30;
    rider.add(shoulder);
    for (let row = 0; row < 3; row++) {
      const y = -row * 0.103;
      mesh(shoulder, box, navy, 0, y, 0).scale.set(0.24, 0.108, 0.37);
      mesh(shoulder, box, lacquer, 0, y - 0.021, 0.191).scale.set(0.225, 0.052, 0.032);
      mesh(shoulder, box, gold, 0, y + 0.027, 0.201).scale.set(0.207, 0.019, 0.015);
    }
    mesh(rider, ball, navy, side * 0.40, 0.56, 0.19).scale.set(0.115, 0.151, 0.20);
    const skirt = mesh(rider, box, lacquer, side * 0.225, 0.438, 0.288);
    skirt.scale.set(0.20, 0.13, 0.24);
    skirt.rotation.z = side * 0.22;
    mesh(rider, box, gold, side * 0.225, 0.455, 0.413).scale.set(0.18, 0.027, 0.018);
  }
  mesh(rider, ball, skin, 0, 1.191, 0.09).scale.set(0.193, 0.211, 0.174);
  for (const side of [-1, 1]) {
    mesh(rider, ball, ink, side * 0.061, 1.204, 0.246).scale.set(0.016, 0.018, 0.012);
  }

  const kabuto = new Group();
  kabuto.position.y = 0.226;
  rider.add(kabuto);
  const helmet = new SphereGeometry(1, 16, 8, 0, 2 * Math.PI, 0, Math.PI * 0.54);
  mesh(kabuto, helmet, navy, 0, 1.063, 0.06).scale.set(0.224, 0.204, 0.23);
  for (let i = 0; i < 3; i++) {
    const neckGuard = new CylinderGeometry(0.218 + i * 0.028, 0.246 + i * 0.028,
      0.055, 14, 1, true, Math.PI * 0.34, Math.PI * 1.32);
    mesh(kabuto, neckGuard, i === 1 ? lacquer : navy, 0, 1.042 - 0.057 * i, 0.06);
  }
  mesh(kabuto, box, navy, 0, 1.063, 0.244).scale.set(0.38, 0.038, 0.15);
  mesh(kabuto, ball, gold, 0, 1.126, 0.273).scale.set(0.047, 0.051, 0.02);
  for (const side of [-1, 1]) {
    const crest = mesh(kabuto, new ConeGeometry(0.043, 0.21, 7), gold, side * 0.087, 1.197, 0.262);
    crest.rotation.z = side * -0.63;
  }

  const paddle = new Group();
  paddle.position.set(0, 0.43, 0.40);
  paddle.rotation.z = -0.28;
  rider.add(paddle);
  mesh(paddle, new CylinderGeometry(0.024, 0.024, 1.46, 8), rim).rotation.z = Math.PI / 2;
  mesh(paddle, ball, wood, 0.76).scale.set(0.32, 0.08, 0.13);
  for (const side of [-1, 1]) {
    mesh(paddle, ball, skin, side * 0.32).scale.set(0.060, 0.057, 0.055);
  }
  return {
    boat,
    rider,
    dispose() {
      for (const geometry of geometries) geometry.dispose();
      for (const paint of materials) paint.dispose();
    },
  };
}
