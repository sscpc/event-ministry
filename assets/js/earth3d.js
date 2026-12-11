/* ==========================================================================
   EVENT MINISTRY — REAL 3D EARTH  (assets/js/earth3d.js)
   Loads the NASA Earth model (GLB) with Three.js GLTFLoader and renders it on
   the transparent #earth canvas, directly above the star / planet canvas that
   scene.js draws. scene.js owns the scroll choreography; every frame it hands
   this module the current pose (screen position, size, spin, sun direction),
   so the Earth follows the existing scroll animation exactly.

   Layers (all real geometry, nothing is a flat image):
     · Earth    NASA GLB mesh + its own colour map and normal map (relief),
                sun lighting with a soft day/night terminator, ocean glint
                (mask derived from the colour map), faint earthshine.
     · Clouds   separate sphere, own rotation speed. NASA model has no cloud map:
                CLOUD_MAP = null  → coverage is generated once on the GPU (placeholder)
                CLOUD_MAP = 'assets/textures/earth-clouds-2k.jpg' → real map is used.
     · Air      back-faced shell, analytic limb scattering (blue, orange at dusk).

   Not available in the supplied model, so NOT faked: night city lights,
   specular map, real cloud map.

   If anything fails (old browser, no import-map support, CDN blocked, GLB error,
   lost context) this module stays inactive and scene.js keeps drawing its
   built-in procedural planet, so the page always has a planet.
   ========================================================================== */
(() => {
  'use strict';

  const CFG = {
    models: { high: 'assets/models/earth-high.glb', mobile: 'assets/models/earth-mobile.glb' },
    CLOUD_MAP: null,            /* path to a real equirectangular cloud map, or null */
    SPIN: 0.026,                /* rad/s idle spin of the surface  (~240 s per turn): slow, majestic */
    CLOUD_SPIN: 0.034,          /* clouds drift slightly faster than the surface        */
    LON_OFFSET: -3.56,          /* which longitude faces the viewer in the hero (~80°E, Sri Lanka) */
    TILT_Z: -0.34,              /* axis lean (23.4° is real; a little more reads well)  */
    TILT_X: 0.30,               /* pitch toward camera: shows the northern hemisphere   */
    CLOUD_R: 1.012, ATMO_R: 1.14
  };

  const root = document.documentElement;
  const canvas = document.getElementById('earth');
  if (!canvas) return;

  const narrow = innerWidth <= 900;
  /* Phones are fast enough for the full-detail Earth (the globe only fills a small part of the screen). Only genuinely weak
     devices (2 GB or less, or 4 or fewer cores AND 4 GB or less) get the light model. */
  const mem = navigator.deviceMemory, cores = navigator.hardwareConcurrency;
  const lowPower = (mem && mem <= 2) || (cores && cores <= 2) || (mem && mem <= 4 && cores && cores <= 4);

  /* Save-Data / very slow connections: skip the Three.js + GLB download entirely (the built-in procedural planet is used) */
  const conn = navigator.connection || {};
  if (conn.saveData || /(^|-)2g$/.test(conn.effectiveType || '')) { root.classList.add('earth-skipped'); return; }

  const idle = (fn) => ('requestIdleCallback' in window ? requestIdleCallback(fn, { timeout: 1200 }) : setTimeout(fn, 250));
  const start = () => idle(boot);
  if (document.readyState === 'complete') start(); else addEventListener('load', start, { once: true });

  /* ---------- GLSL --------------------------------------------------- */
  const EARTH_VS = `
varying vec2 vUv; varying vec3 vWPos; varying vec3 vWNor;
void main(){
  vUv = uv;
  vec4 wp = modelMatrix * vec4(position, 1.0);
  vWPos = wp.xyz;
  vWNor = normalize(mat3(modelMatrix) * normal);
  gl_Position = projectionMatrix * viewMatrix * wp;
}`;

  /* Lighting runs in display space on the sRGB colour map (no colour-space
     round-trip). pow(x, 1/2.2) on the light term equals linear-light shading. */
  const EARTH_FS = `
uniform sampler2D uMap; uniform sampler2D uNormalMap;
uniform vec3 uSun; uniform float uBump;
varying vec2 vUv; varying vec3 vWPos; varying vec3 vWNor;

vec3 perturb(vec3 N, vec3 p, vec2 uv, vec3 mapN){
  vec3 q0 = dFdx(p), q1 = dFdy(p);
  vec2 st0 = dFdx(uv), st1 = dFdy(uv);
  vec3 q1perp = cross(q1, N), q0perp = cross(N, q0);
  vec3 T = q1perp * st0.x + q0perp * st1.x;
  vec3 B = q1perp * st0.y + q0perp * st1.y;
  float det = max(dot(T, T), dot(B, B));
  float sc = (det == 0.0) ? 0.0 : inversesqrt(det);
  return normalize(T * (mapN.x * sc) + B * (mapN.y * sc) + N * mapN.z);
}

void main(){
  vec3 N = normalize(vWNor);
  vec3 V = normalize(cameraPosition - vWPos);
  vec3 L = normalize(uSun);

  vec3 albedo = texture2D(uMap, vUv).rgb;
  vec3 mapN = texture2D(uNormalMap, vUv).xyz * 2.0 - 1.0;
  mapN.xy *= uBump;
  vec3 Nb = perturb(N, vWPos, vUv, mapN);

  float ndl  = dot(N, L);
  float term = smoothstep(-0.05, 0.22, ndl);                 /* soft terminator on the true sphere normal */
  float lam  = clamp(dot(Nb, L), 0.0, 1.0) * term;           /* relief catches the light                  */
  vec3 col = albedo * pow(lam, 0.4545) * 1.06;

  col += albedo * vec3(0.78, 0.90, 1.0) * 0.050;             /* earthshine: night side never pure black   */

  /* dusk band: warm light grazing the terminator */
  float tw = exp(-pow((ndl - 0.05) * 7.0, 2.0));
  col += albedo * vec3(1.0, 0.52, 0.26) * tw * 0.45;

  /* ocean glint. Mask comes from the NASA colour map itself: oceans are blue-dominant, ice and land are not */
  float mx = max(albedo.r, albedo.g);
  float ocean = smoothstep(1.15, 1.9, albedo.b / (mx + 0.004));
  vec3 H = normalize(L + V);
  float nh = max(dot(Nb, H), 0.0);
  float spec = pow(nh, 170.0) * 0.55 + pow(nh, 38.0) * 0.05;   /* tight sun glint + soft tail */
  float mu = max(dot(N, V), 0.0);
  float F = 0.02 + 0.98 * pow(1.0 - mu, 5.0);
  col += vec3(1.0, 0.96, 0.90) * spec * ocean * term;
  col += vec3(0.30, 0.52, 0.95) * F * ocean * term * 0.45;   /* sky reflection at grazing angles */

  /* atmosphere seen through the limb: Rayleigh blue, stronger toward the sun */
  float fres = pow(1.0 - mu, 3.0);
  float sunSide = smoothstep(-0.30, 0.65, ndl);
  col += mix(vec3(0.16, 0.40, 0.95), vec3(0.50, 0.76, 1.0), fres) * fres * (0.10 + 0.95 * sunSide);
  col += vec3(0.60, 0.82, 1.0) * pow(1.0 - mu, 7.0) * 0.55 * sunSide;

  gl_FragColor = vec4(min(col, vec3(1.0)), 1.0);
}`;

  const CLOUD_VS = `
varying vec2 vUv; varying vec3 vWPos; varying vec3 vWNor;
void main(){
  vUv = uv;
  vec4 wp = modelMatrix * vec4(position, 1.0);
  vWPos = wp.xyz;
  vWNor = normalize(mat3(modelMatrix) * normal);
  gl_Position = projectionMatrix * viewMatrix * wp;
}`;

  const CLOUD_FS = `
uniform sampler2D uCloud; uniform vec3 uSun;
varying vec2 vUv; varying vec3 vWPos; varying vec3 vWNor;
void main(){
  float c = texture2D(uCloud, vUv).r;
  vec3 N = normalize(vWNor);
  vec3 V = normalize(cameraPosition - vWPos);
  float ndl = dot(N, normalize(uSun));
  float day = smoothstep(-0.10, 0.45, ndl);
  float shade = 0.03 + 1.02 * pow(clamp(ndl * 1.15, 0.0, 1.0), 0.55);
  vec3 col = vec3(0.98, 0.985, 1.0) * shade * day + vec3(0.03, 0.04, 0.07) * (1.0 - day) * 0.5;
  float mu = max(dot(N, V), 0.0);
  float edge = smoothstep(0.05, 0.30, mu);                   /* no hard cloud outline beyond the limb */
  gl_FragColor = vec4(col, c * 0.74 * edge);
}`;

  /* One-off GPU bake of cloud coverage into an equirect texture (3D noise → no seams, no CPU cost). */
  const BAKE_VS = 'varying vec2 vUv; void main(){ vUv = uv; gl_Position = vec4(position.xy, 0.0, 1.0); }';
  const BAKE_FS = `
varying vec2 vUv;
float hash(vec3 p){ p = fract(p * 0.3183099 + 0.1); p *= 17.0; return fract(p.x * p.y * p.z * (p.x + p.y + p.z)); }
float vnoise(vec3 x){
  vec3 i = floor(x), f = fract(x); f = f * f * (3.0 - 2.0 * f);
  return mix(mix(mix(hash(i), hash(i + vec3(1,0,0)), f.x), mix(hash(i + vec3(0,1,0)), hash(i + vec3(1,1,0)), f.x), f.y),
             mix(mix(hash(i + vec3(0,0,1)), hash(i + vec3(1,0,1)), f.x), mix(hash(i + vec3(0,1,1)), hash(i + vec3(1,1,1)), f.x), f.y), f.z);
}
float fbm(vec3 p){ float a = 0.5, s = 0.0; for (int i = 0; i < 6; i++){ s += a * vnoise(p); p = p * 2.02 + vec3(5.2, 1.3, 3.7); a *= 0.5; } return s; }
void main(){
  /* same parametrisation as THREE.SphereGeometry */
  float phi = vUv.x * 6.2831853, th = (1.0 - vUv.y) * 3.14159265;
  vec3 p = vec3(-cos(phi) * sin(th), cos(th), sin(phi) * sin(th));
  vec3 w = vec3(fbm(p * 1.6 + 1.3), fbm(p * 1.6 + 7.1), fbm(p * 1.6 + 3.3)) - 0.5;   /* domain warp → swirl */
  float base = fbm(p * 3.4 + w * 1.9);
  float detail = fbm(p * 13.0 + w * 1.1);
  float fine = fbm(p * 34.0 + w * 0.6);
  float lat = asin(clamp(p.y, -1.0, 1.0));
  float zonal = cos(lat * 6.0);                                   /* wet tropics + storm tracks, dry subtropics */
  float c = base * 0.66 + detail * 0.36 + fine * 0.18 + 0.12 * zonal;
  float cover = smoothstep(0.60, 0.86, c);
  gl_FragColor = vec4(vec3(cover), 1.0);
}`;

  const ATMO_VS = 'varying vec3 vLocal; void main(){ vLocal = position; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }';

  /* Analytic limb scattering. Works in planet radii; (b - 1) is the altitude of the ray's closest approach. */
  const ATMO_FS = `
uniform vec3 uCamLocal; uniform vec3 uSunLocal; uniform float uStrength;
varying vec3 vLocal;
void main(){
  vec3 ro = uCamLocal;
  vec3 rd = normalize(vLocal - ro);
  float tca = -dot(ro, rd);
  vec3 pc = ro + rd * tca;
  float b = length(pc);
  float h = b - 1.0;
  h = max(h, 0.0);                                               /* rays that hit the planet are hidden by its depth; this also fills limb pixels */
  vec3 sun = normalize(uSunLocal);
  float g = exp(-h / 0.020) * 0.90 + exp(-h / 0.060) * 0.30 + exp(-h / 0.130) * 0.03;
  g *= 1.0 - smoothstep(0.045, 0.135, h);                        /* fade out before the shell edge: no visible disc */
  float mu = dot(normalize(pc), sun);                            /* how sunlit the tangent point is */
  float lit = smoothstep(-0.30, 0.45, mu);
  vec3 blue = mix(vec3(0.17, 0.42, 0.96), vec3(0.58, 0.82, 1.0), exp(-h / 0.016));
  float dusk = exp(-pow((mu - 0.03) * 5.5, 2.0));
  vec3 col = blue * lit + vec3(1.0, 0.46, 0.18) * dusk * 0.30 * exp(-h / 0.030);
  col *= g * uStrength;
  float a = clamp(max(col.r, max(col.g, col.b)), 0.0, 1.0);
  col = min(col, vec3(a));                                       /* premultiplied: rgb <= alpha */
  gl_FragColor = vec4(col, a);
}`;

  /* ---------- Boot --------------------------------------------------- */
  async function boot() {
    let THREE, GLTFLoader;
    try {
      [THREE, { GLTFLoader }] = await Promise.all([
        import('three'),
        import('three/addons/loaders/GLTFLoader.js')
      ]);
    } catch (err) {
      console.warn('[earth3d] Three.js could not be loaded; keeping the built-in planet.', err);
      return;
    }

    let renderer;
    try {
      renderer = new THREE.WebGLRenderer({
        canvas, alpha: true, premultipliedAlpha: true,
        antialias: !lowPower, powerPreference: 'high-performance'
      });
    } catch (err) {
      console.warn('[earth3d] WebGL unavailable; keeping the built-in planet.', err);
      return;
    }
    renderer.setClearColor(0x000000, 0);
    renderer.toneMapping = THREE.NoToneMapping;
    const maxAniso = Math.min(renderer.capabilities.getMaxAnisotropy(), lowPower ? 4 : 8);

    /* load the NASA GLB */
    let gltf;
    try {
      gltf = await new GLTFLoader().loadAsync(lowPower ? CFG.models.mobile : CFG.models.high);
    } catch (err) {
      console.warn('[earth3d] Earth model failed to load; keeping the built-in planet.', err);
      renderer.dispose();
      return;
    }
    let src = null;
    gltf.scene.traverse((o) => { if (!src && o.isMesh) src = o; });
    if (!src || !src.material.map || !src.material.normalMap) {
      console.warn('[earth3d] GLB has no colour/normal map; keeping the built-in planet.');
      renderer.dispose();
      return;
    }
    const geometry = src.geometry;
    const colorMap = src.material.map;
    const normalMap = src.material.normalMap;
    colorMap.colorSpace = THREE.NoColorSpace;          /* shaded in display space, see EARTH_FS */
    normalMap.colorSpace = THREE.NoColorSpace;
    colorMap.anisotropy = normalMap.anisotropy = maxAniso;
    colorMap.generateMipmaps = normalMap.generateMipmaps = true;
    colorMap.minFilter = normalMap.minFilter = THREE.LinearMipmapLinearFilter;
    colorMap.needsUpdate = normalMap.needsUpdate = true;
    src.material.dispose();

    /* scene graph:  rig (position + scale in px)
                       ├─ tilt ─ earth, clouds   (axis lean; each spins on its own)
                       └─ atmosphere             (not tilted)                       */
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(10, 1, 10, 200000);
    const rig = new THREE.Group(), tilt = new THREE.Group();
    scene.add(rig); rig.add(tilt);

    const sun = new THREE.Vector3(0, 0.5, 0.8).normalize();

    const earthMat = new THREE.ShaderMaterial({
      uniforms: { uMap: { value: colorMap }, uNormalMap: { value: normalMap }, uSun: { value: sun }, uBump: { value: 1.0 } },
      vertexShader: EARTH_VS, fragmentShader: EARTH_FS
    });
    const earth = new THREE.Mesh(geometry, earthMat);
    tilt.add(earth);

    /* clouds */
    let cloudTex, bakeTarget = null;
    if (CFG.CLOUD_MAP) {
      try {
        cloudTex = await new THREE.TextureLoader().loadAsync(CFG.CLOUD_MAP);
        cloudTex.colorSpace = THREE.NoColorSpace; cloudTex.anisotropy = maxAniso; cloudTex.wrapS = THREE.RepeatWrapping;
      } catch (e) { console.warn('[earth3d] cloud map missing, using generated clouds', e); }
    }
    if (!cloudTex) {
      const w = lowPower ? 1024 : 2048;
      bakeTarget = new THREE.WebGLRenderTarget(w, w / 2, {
        depthBuffer: false, generateMipmaps: true,
        minFilter: THREE.LinearMipmapLinearFilter, magFilter: THREE.LinearFilter, wrapS: THREE.RepeatWrapping
      });
      bakeTarget.texture.anisotropy = maxAniso;
      const quad = new THREE.Mesh(new THREE.PlaneGeometry(2, 2), new THREE.ShaderMaterial({ vertexShader: BAKE_VS, fragmentShader: BAKE_FS, side: THREE.DoubleSide }));
      const bakeScene = new THREE.Scene(); bakeScene.add(quad);
      renderer.setRenderTarget(bakeTarget);
      renderer.render(bakeScene, new THREE.Camera());
      renderer.setRenderTarget(null);
      quad.geometry.dispose(); quad.material.dispose();
      cloudTex = bakeTarget.texture;
    }
    const cloudMat = new THREE.ShaderMaterial({
      uniforms: { uCloud: { value: cloudTex }, uSun: { value: sun } },
      vertexShader: CLOUD_VS, fragmentShader: CLOUD_FS,
      transparent: true, depthWrite: false
    });
    const clouds = new THREE.Mesh(new THREE.SphereGeometry(CFG.CLOUD_R, lowPower ? 96 : 160, lowPower ? 48 : 80), cloudMat);
    clouds.renderOrder = 1;
    tilt.add(clouds);

    /* atmosphere shell */
    const atmoMat = new THREE.ShaderMaterial({
      uniforms: { uCamLocal: { value: new THREE.Vector3() }, uSunLocal: { value: sun }, uStrength: { value: 1.0 } },
      vertexShader: ATMO_VS, fragmentShader: ATMO_FS,
      side: THREE.BackSide, transparent: true, depthWrite: false, premultipliedAlpha: true
    });
    const atmo = new THREE.Mesh(new THREE.SphereGeometry(CFG.ATMO_R, 96, 48), atmoMat);
    atmo.renderOrder = 2;
    rig.add(atmo);

    /* ---------- per-frame, called by scene.js with the current pose ---------- */
    let cw = 0, ch = 0, cdpr = 0;
    const D_FACTOR = 7;                                  /* camera distance = 7 × viewport height: near-orthographic */

    function render(f) {
      const { W, H, dpr } = f;
      if (W !== cw || H !== ch || dpr !== cdpr) {
        cw = W; ch = H; cdpr = dpr;
        renderer.setPixelRatio(dpr);
        renderer.setSize(W, H, false);                   /* CSS keeps the canvas full-viewport */
        camera.aspect = W / H;
      }
      const D = H * D_FACTOR;
      const scrollU = f.scroll / Math.max(1, H);
      /* cinematic camera: a slow push-in/pull-out with scroll, a long breathing dolly, and a few tenths of a degree of
         roll and yaw that follow the scroll and the pointer, like a handheld-free crane shot */
      const dolly = 1 - 0.028 * Math.sin(scrollU * 0.7) - 0.010 * Math.sin(f.time * 0.07);
      camera.fov = 2 * Math.atan(H / 2 / D) * 180 / Math.PI;
      camera.position.set(0, 0, D * dolly);
      camera.rotation.set(0, 0, 0.010 * Math.sin(scrollU * 0.45) + 0.004 * Math.sin(f.time * 0.05) - (f.ptrX || 0) * 0.004);
      camera.far = D * 2 + f.R * 4;
      camera.updateProjectionMatrix();

      /* pose from scene.js: centre in CSS px from top-left, radius in CSS px. Convert to world (px, origin = screen centre). */
      const Rw = f.R / Math.sqrt(1 + (f.R / D) * (f.R / D));  /* compensate the tiny perspective growth */
      rig.position.set(f.cx - W / 2, H / 2 - f.cy, 0);
      rig.scale.setScalar(Rw);

      tilt.rotation.set(CFG.TILT_X + f.tilt, 0, CFG.TILT_Z);
      earth.rotation.y = f.rot + CFG.LON_OFFSET + f.time * CFG.SPIN;               /* continuous 360° eastward spin */
      clouds.rotation.y = f.rot * 0.92 + 1.1 + f.time * CFG.CLOUD_SPIN;            /* independent, slightly faster */

      sun.set(f.light[0], f.light[1], f.light[2]).normalize();
      atmoMat.uniforms.uCamLocal.value.copy(camera.position).sub(rig.position).divideScalar(Rw);

      renderer.render(scene, camera);

      /* on-screen outline of the solid globe (CSS px), including the camera dolly and roll: scene.js uses it to hide text behind it */
      camera.updateMatrixWorld();
      const c = rig.position.clone().project(camera);
      const dist = camera.position.distanceTo(rig.position);
      api.disc = { x: (c.x + 1) / 2 * W, y: (1 - c.y) / 2 * H, r: Math.tan(Math.asin(Math.min(.99, Rw / dist))) * D };
      return true;
    }

    canvas.addEventListener('webglcontextlost', (e) => {
      e.preventDefault();
      api.ready = false; api.opaque = false; root.classList.remove('earth-ok');
      window.dispatchEvent(new Event('em:earth'));
    });

    const api = { ready: true, opaque: false, render, quality: lowPower ? 'mobile' : 'high' };
    window.EMEarth = api;
    root.classList.add('earth-ok');
    window.dispatchEvent(new Event('em:earth'));
    /* scene.js hides its built-in planet only once this canvas has finished fading in */
    setTimeout(() => { if (api.ready) { api.opaque = true; window.dispatchEvent(new Event('em:earth')); } }, 700);
  }
})();
