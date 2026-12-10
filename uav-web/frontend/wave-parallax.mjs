import {
  AnimationClip, AnimationMixer, DataTexture, DoubleSide, Group, InstancedBufferAttribute, InstancedMesh,
  InterpolateSmooth, LinearFilter, MathUtils, MeshBasicNodeMaterial, Object3D,
  OrthographicCamera, PlaneGeometry, Scene, SRGBColorSpace, TextureLoader,
  Vector2, VectorKeyframeTrack, WebGPURenderer,
} from 'three/webgpu';
import { attribute, positionLocal, texture, uniform, uv, vec2, vec3 } from 'three/tsl';

let paused = false;

function createLayers(material) {
  const side = 12;
  const count = side * side;
  const tileSize = 2 / side;
  const geometry = new PlaneGeometry(tileSize, tileSize, 5, 5);
  const mesh = new InstancedMesh(geometry, material, count);
  mesh.frustumCulled = false;
  const origins = new Float32Array(count * 2);
  const pixels = new Uint8Array(count * 4);
  const motionTexture = new DataTexture(pixels, side, side);
  motionTexture.minFilter = motionTexture.magFilter = LinearFilter;

  const rig = new Group();
  const tracks = [];
  const times = [0, 0.65, 1.45, 2.2, 3, 3.85, 4.65, 5.4, 6.2];
  const duration = times.at(-1);
  const tile = new Object3D();
  for (let index = 0; index < count; index += 1) {
    const column = index % side;
    const row = Math.floor(index / side);
    origins.set([column / side, row / side], index * 2);
    tile.position.set(-1 + (column + 0.5) * tileSize, -1 + (row + 0.5) * tileSize, 0);
    tile.updateMatrix();
    mesh.setMatrixAt(index, tile.matrix);

    const pivot = new Object3D();
    pivot.name = `wave-layer-${index}`;
    rig.add(pivot);
    const values = times.flatMap(time => {
      const propagation = column * 0.32 - row * 0.43;
      const phase = (time / duration) * Math.PI * 2 + propagation;
      return [
        Math.sin(phase) * 0.62 + Math.sin(2 * phase + 0.3) * 0.18,
        Math.sin(phase + 1.05) * 0.72 + Math.cos(2 * phase) * 0.22,
        Math.cos(phase + 0.55) * 0.85,
      ];
    });
    tracks.push(new VectorKeyframeTrack(`${pivot.name}.position`, times, values, InterpolateSmooth));
  }
  geometry.setAttribute('waveOrigin', new InstancedBufferAttribute(origins, 2));
  const mixer = new AnimationMixer(rig);
  const clip = new AnimationClip('翻湧的海浪', duration, tracks);
  mixer.clipAction(clip).play();

  function update(delta) {
    mixer.update(delta);
    rig.children.forEach(({position}, index) => {
      const at = index * 4;
      pixels[at] = Math.round((position.x + 1) * 127.5);
      pixels[at + 1] = Math.round((position.y + 1) * 127.5);
      pixels[at + 2] = Math.round((position.z + 1) * 127.5);
      pixels[at + 3] = 255;
    });
    motionTexture.needsUpdate = true;
  }

  function dispose() {
    mixer.stopAllAction();
    mixer.uncacheRoot(rig);
    motionTexture.dispose();
    mesh.dispose();
    geometry.dispose();
  }

  const coordinates = uv().div(side).add(attribute('waveOrigin', 'vec2'));
  // 相鄰拼片共用平滑取樣的位移場，邊緣一起移動，避免浪花被切成方格。
  const motion = texture(motionTexture, coordinates).level(0).rgb.mul(2).sub(1);
  update(0);
  return {mesh, coordinates, motion, update, dispose};
}

export async function mountWave(frame, toggle, signal) {
  const adapter = await navigator.gpu?.requestAdapter({ featureLevel: 'compatibility' }).catch(() => null);
  signal.throwIfAborted();
  // Chromium 的軟體 WebGPU 可能只畫出白色，改用能執行同一組取樣的 WebGL2。
  const renderer = new WebGPURenderer({ forceWebGL: !adapter || adapter.info?.isFallbackAdapter });
  const canvas = renderer.domElement;
  canvas.setAttribute('aria-hidden', 'true');
  const scene = new Scene();
  const camera = new OrthographicCamera(-1, 1, 1, -1, 0.1, 4);
  camera.position.z = 1;
  const material = new MeshBasicNodeMaterial({ toneMapped: false, depthTest: false, side: DoubleSide });
  const layers = createLayers(material);
  scene.add(layers.mesh);
  const offset = uniform(new Vector2());
  const events = new AbortController();
  const textures = [];
  let animation, lastFrame;
  let artAspect;
  const resize = new ResizeObserver(render);

  function dispose() {
    if (events.signal.aborted) return;
    events.abort();
    signal.removeEventListener('abort', dispose);
    resize.disconnect();
    cancelAnimationFrame(animation);
    if (canvas.isConnected) toggle.hidden = true;
    canvas.remove();
    layers.dispose();
    material.dispose();
    for (const item of textures) item.dispose();
    void renderer.dispose().catch(() => {});
  }

  function render() {
    const { clientWidth: width, clientHeight: height } = frame;
    if (!width || !height) return;
    const ratio = Math.min(devicePixelRatio, 1.25, 1920 / width, 1080 / height);
    if (canvas.width !== Math.floor(width * ratio) || canvas.height !== Math.floor(height * ratio)) {
      renderer.setDrawingBufferSize(width, height, ratio);
    }
    const aspect = width / height;
    const visibleX = Math.min(1, aspect / artAspect);
    const visibleY = Math.min(1, artAspect / aspect);
    const centerX = (0.46 * 2 - 1) * (1 - visibleX);
    camera.left = centerX - visibleX;
    camera.right = centerX + visibleX;
    camera.top = visibleY;
    camera.bottom = -visibleY;
    camera.updateProjectionMatrix();
    try { renderer.render(scene, camera); } catch { dispose(); }
  }

  function animate(now) {
    if (lastFrame !== undefined) layers.update(Math.min((now - lastFrame) / 1000, 0.05));
    lastFrame = now;
    render();
    if (!events.signal.aborted) animation = requestAnimationFrame(animate);
  }

  function toggleMotion() {
    paused = !paused;
    toggle.textContent = paused ? '恢復背景' : '暫停背景';
    if (paused) {
      cancelAnimationFrame(animation);
    } else {
      lastFrame = undefined;
      animation = requestAnimationFrame(animate);
    }
  }

  function move(event) {
    if (paused || !event.isPrimary) return;
    const rect = frame.getBoundingClientRect();
    const x = MathUtils.clamp((event.clientX - rect.left) / rect.width, 0, 1);
    const y = MathUtils.clamp((event.clientY - rect.top) / rect.height, 0, 1);
    offset.value.set(
      (x - 0.5) * 0.056,
      (0.5 - y) * 0.036,
    );
  }

  function reset() {
    if (!paused) offset.value.set(0, 0);
  }

  try {
    await renderer.init();
    signal.throwIfAborted();
    const loader = new TextureLoader();
    const art = await loader.loadAsync(frame.querySelector('img').src);
    textures.push(art);
    artAspect = art.image.width / art.image.height;
    signal.throwIfAborted();
    const depth = await loader.loadAsync('/great-wave-depth.webp');
    textures.push(depth);
    signal.throwIfAborted();
    art.colorSpace = SRGBColorSpace;
    const {coordinates, motion} = layers;
    const elevation = texture(depth, coordinates).level(0).r;
    const edge = coordinates.min(coordinates.oneMinus());
    const border = edge.x.min(edge.y).smoothstep(0.015, 0.105);
    // 幾何位移用較柔和的深度，避免深度輪廓太陡而把浪邊折疊。
    const water = texture(depth, coordinates).level(4).r.smoothstep(0.15, 0.76).mul(border);
    material.positionNode = positionLocal.add(motion.mul(vec3(0.045, 0.058, 0.12)).mul(water));
    const displacement = offset.mul(elevation).add(motion.xy.mul(vec2(0.012, 0.021)).mul(water));
    material.colorNode = texture(art, coordinates.sub(displacement));
    renderer.onDeviceLost = dispose;
    render();
    if (events.signal.aborted) return;
    frame.append(canvas);
    signal.addEventListener('abort', dispose, { once: true });
    const options = { signal: events.signal, passive: true };
    window.addEventListener('pointermove', move, options);
    document.documentElement.addEventListener('pointerleave', reset, options);
    window.addEventListener('pointercancel', reset, options);
    window.addEventListener('pointerup', event => { if (event.pointerType !== 'mouse') reset(); }, options);
    toggle.addEventListener('click', toggleMotion, options);
    toggle.textContent = paused ? '恢復背景' : '暫停背景';
    toggle.hidden = false;
    resize.observe(frame);
    if (!paused) animation = requestAnimationFrame(animate);
  } catch {
    dispose();
  }
}
