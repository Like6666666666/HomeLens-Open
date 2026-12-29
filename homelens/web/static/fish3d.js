/* DeepSeek 大肥鱼 · 1:1 三视图还原角色
 * 使用内置三视图立绘（正面 / 侧面 / 背面）的透明 PNG 做三向立牌式 3D 角色，
 * 睡衣睡眠状态使用三视图同角色生成的睡衣限定立绘；保留纯 Three.js 道具（扫帚/手机/手柄/月亮/Zzz/被子）。
 * 所有贴图随包离线可用，无外部 GLB 依赖。
 */
import * as THREE from 'three';

const CHAR_H = 0.95;

export const FISH_BUBBLE_TEXT = {
  idle: '🐋 摸鱼待命中',
  sweeping: '🧹 在扫地',
  phone: '📱 刷手机中',
  steam: '🎮 Steam 开黑中',
  sleep_tip: '🌙 夜深了，该睡啦',
  watch_sleep: '💤 Zzz…',
};

function roundedRect(ctx, x, y, w, h, r) {
  const rr = Math.min(r, w / 2, h / 2);
  ctx.beginPath();
  ctx.moveTo(x + rr, y);
  ctx.arcTo(x + w, y, x + w, y + h, rr);
  ctx.arcTo(x + w, y + h, x, y + h, rr);
  ctx.arcTo(x, y + h, x, y, rr);
  ctx.arcTo(x, y, x + w, y, rr);
  ctx.closePath();
}

function ellipsoid(rx, ry, rz, mat, seg = 20) {
  const geo = new THREE.SphereGeometry(1, seg, Math.max(10, Math.round(seg * 0.7)));
  geo.scale(rx, ry, rz);
  const mesh = new THREE.Mesh(geo, mat);
  mesh.castShadow = true;
  mesh.receiveShadow = true;
  return mesh;
}

function makeNameTexture(text = 'DeepSeek 大肥鱼', accent = '#5eead4') {
  const cv = document.createElement('canvas'); cv.width = 720; cv.height = 128;
  const ctx = cv.getContext('2d');
  ctx.clearRect(0, 0, cv.width, cv.height);
  roundedRect(ctx, 12, 16, 696, 96, 46);
  ctx.fillStyle = 'rgba(7, 16, 31, 0.86)'; ctx.fill();
  ctx.lineWidth = 4; ctx.strokeStyle = 'rgba(94, 234, 212, 0.7)'; ctx.stroke();
  ctx.beginPath(); ctx.arc(64, 64, 13, 0, Math.PI * 2); ctx.fillStyle = accent; ctx.fill();
  ctx.font = '600 44px "PingFang SC","Noto Sans CJK SC","Microsoft YaHei",sans-serif';
  ctx.textAlign = 'left'; ctx.textBaseline = 'middle'; ctx.fillStyle = '#f2f8ff';
  ctx.fillText(text, 94, 67);
  const tex = new THREE.CanvasTexture(cv); tex.colorSpace = THREE.SRGBColorSpace; tex.anisotropy = 4;
  return tex;
}

function makeSpeechTexture(text, accent = '#5eead4') {
  const cv = document.createElement('canvas'); cv.width = 768; cv.height = 192;
  const ctx = cv.getContext('2d');
  ctx.clearRect(0, 0, cv.width, cv.height);
  ctx.font = '600 46px "PingFang SC","Noto Sans CJK SC","Microsoft YaHei",sans-serif';
  const tw = Math.min(680, Math.max(180, ctx.measureText(text).width));
  const bw = Math.min(736, tw + 76), bh = 108;
  const bx = (cv.width - bw) / 2, by = 18;
  roundedRect(ctx, bx, by, bw, bh, 38);
  ctx.fillStyle = 'rgba(10, 23, 44, 0.92)'; ctx.fill();
  ctx.lineWidth = 5; ctx.strokeStyle = accent; ctx.stroke();
  ctx.beginPath();
  ctx.moveTo(cv.width / 2 - 18, by + bh - 2);
  ctx.lineTo(cv.width / 2, by + bh + 28);
  ctx.lineTo(cv.width / 2 + 18, by + bh - 2);
  ctx.closePath(); ctx.fillStyle = 'rgba(10, 23, 44, 0.92)'; ctx.fill();
  ctx.strokeStyle = accent; ctx.lineWidth = 4; ctx.stroke();
  ctx.fillStyle = '#f4f9ff'; ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
  ctx.fillText(text, cv.width / 2, by + bh / 2 + 3);
  const tex = new THREE.CanvasTexture(cv); tex.colorSpace = THREE.SRGBColorSpace; tex.anisotropy = 4;
  return { tex, aspect: tw / bh };
}

function makeEmojiSprite(char, size = 128) {
  const cv = document.createElement('canvas'); cv.width = cv.height = size;
  const ctx = cv.getContext('2d');
  ctx.font = `${Math.round(size * 0.74)}px "Noto Color Emoji","Apple Color Emoji","Segoe UI Emoji",sans-serif`;
  ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
  ctx.fillStyle = '#ffffff';
  ctx.fillText(char, size / 2, size / 2 + 4);
  const tex = new THREE.CanvasTexture(cv); tex.colorSpace = THREE.SRGBColorSpace;
  const mat = new THREE.SpriteMaterial({ map: tex, transparent: true, depthTest: true, depthWrite: false });
  const sp = new THREE.Sprite(mat); sp.renderOrder = 26;
  return sp;
}

function makeMoonSprite() {
  const cv = document.createElement('canvas'); cv.width = cv.height = 128;
  const ctx = cv.getContext('2d');
  ctx.clearRect(0, 0, 128, 128);
  ctx.fillStyle = '#ffe08a';
  ctx.beginPath(); ctx.arc(64, 64, 42, 0, Math.PI * 2); ctx.fill();
  ctx.globalCompositeOperation = 'destination-out';
  ctx.beginPath(); ctx.arc(82, 50, 36, 0, Math.PI * 2); ctx.fill();
  ctx.globalCompositeOperation = 'source-over';
  ctx.fillStyle = '#fff3b0';
  [[30, 26, 4], [102, 96, 5], [28, 98, 3]].forEach(([x, y, r]) => { ctx.beginPath(); ctx.arc(x, y, r, 0, Math.PI * 2); ctx.fill(); });
  const tex = new THREE.CanvasTexture(cv); tex.colorSpace = THREE.SRGBColorSpace;
  const sp = new THREE.Sprite(new THREE.SpriteMaterial({ map: tex, transparent: true, depthTest: true, depthWrite: false }));
  sp.renderOrder = 26;
  return sp;
}

function createBroom() {
  const g = new THREE.Group();
  const wood = new THREE.MeshStandardMaterial({ color: 0xe0ad6a, roughness: 0.65 });
  const straw = new THREE.MeshStandardMaterial({ color: 0xf4cf8a, roughness: 0.9 });
  const darkStraw = new THREE.MeshStandardMaterial({ color: 0xd7a957, roughness: 0.95 });
  const handle = new THREE.Mesh(new THREE.CylinderGeometry(0.013, 0.014, 0.58, 10), wood);
  handle.position.y = 0.10; handle.castShadow = true; g.add(handle);
  const ferrule = new THREE.Mesh(new THREE.BoxGeometry(0.14, 0.05, 0.065), darkStraw);
  ferrule.position.y = -0.18; ferrule.castShadow = true; g.add(ferrule);
  const head = new THREE.Mesh(new THREE.BoxGeometry(0.165, 0.115, 0.055), straw);
  head.position.y = -0.255; head.castShadow = true; g.add(head);
  for (let i = -2; i <= 2; i++) {
    const bristle = new THREE.Mesh(new THREE.BoxGeometry(0.016, 0.055, 0.06), darkStraw);
    bristle.position.set(i * 0.033, -0.32, 0); g.add(bristle);
  }
  g.visible = false;
  return g;
}

function createPhone() {
  const g = new THREE.Group();
  const bodyMat = new THREE.MeshStandardMaterial({ color: 0x172238, roughness: 0.35, metalness: 0.5 });
  const body = new THREE.Mesh(new THREE.BoxGeometry(0.15, 0.09, 0.014), bodyMat);
  body.castShadow = true; g.add(body);
  const screenMat = new THREE.MeshBasicMaterial({ color: 0xa9efff });
  const screen = new THREE.Mesh(new THREE.PlaneGeometry(0.13, 0.07), screenMat);
  screen.position.z = 0.0085; g.add(screen);
  const iconMat = new THREE.MeshBasicMaterial({ color: 0x2f7fe8 });
  const bar1 = new THREE.Mesh(new THREE.PlaneGeometry(0.075, 0.014), iconMat); bar1.position.set(-0.02, 0.016, 0.0095); g.add(bar1);
  const bar2 = new THREE.Mesh(new THREE.PlaneGeometry(0.052, 0.012), new THREE.MeshBasicMaterial({ color: 0x59c7c0 }));
  bar2.position.set(-0.031, -0.006, 0.0095); g.add(bar2);
  const heart = new THREE.Mesh(new THREE.CircleGeometry(0.016, 12), new THREE.MeshBasicMaterial({ color: 0xff7fa8 }));
  heart.position.set(0.042, -0.014, 0.0095); g.add(heart);
  const glow = new THREE.PointLight(0x86e6ff, 0.55, 0.9, 2); glow.position.set(0, 0, 0.12); g.add(glow);
  g.userData.glow = glow; g.userData.screenMat = screenMat;
  g.visible = false;
  return g;
}

function createGamepad() {
  const g = new THREE.Group();
  const shell = new THREE.MeshStandardMaterial({ color: 0x27344b, roughness: 0.5, metalness: 0.25 });
  const body = new THREE.Mesh(new THREE.BoxGeometry(0.20, 0.058, 0.10), shell);
  body.castShadow = true; g.add(body);
  const gripL = new THREE.Mesh(new THREE.CylinderGeometry(0.034, 0.04, 0.115, 12), shell);
  gripL.rotation.z = Math.PI / 2; gripL.rotation.y = 0.35; gripL.position.set(-0.105, -0.013, 0.01); g.add(gripL);
  const gripR = gripL.clone(); gripR.rotation.y = -0.35; gripR.position.x = 0.105; g.add(gripR);
  const dpad = new THREE.Mesh(new THREE.BoxGeometry(0.05, 0.016, 0.05), new THREE.MeshStandardMaterial({ color: 0x8da4c4 }));
  dpad.position.set(-0.06, 0.035, 0.0); g.add(dpad);
  const btnColors = [0x34d399, 0x60a5fa, 0xf87171, 0xfbbf24];
  const btnPos = [[0.054, 0.046], [0.076, 0.024], [0.054, 0.002], [0.032, 0.024]];
  const buttons = [];
  btnPos.forEach(([x, z], i) => {
    const b = new THREE.Mesh(new THREE.CylinderGeometry(0.012, 0.012, 0.016, 10), new THREE.MeshStandardMaterial({ color: btnColors[i], emissive: btnColors[i], emissiveIntensity: 0.45 }));
    b.position.set(x, 0.038, z - 0.013); buttons.push(b); g.add(b);
  });
  const stick = (x) => {
    const s = new THREE.Mesh(new THREE.CylinderGeometry(0.014, 0.016, 0.026, 10), new THREE.MeshStandardMaterial({ color: 0x0f172a }));
    s.position.set(x, 0.043, 0.016); return s;
  };
  g.add(stick(-0.018)); g.add(stick(0.0));
  g.userData.buttons = buttons;
  g.visible = false;
  return g;
}

function loadSpriteTexture(name) {
  const loader = new THREE.TextureLoader();
  const tex = loader.load(`/static/bigfish/${name}.png`);
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.anisotropy = 4;
  tex.minFilter = THREE.LinearMipmapLinearFilter;
  tex.magFilter = THREE.LinearFilter;
  tex.generateMipmaps = true;
  return tex;
}

function spriteMaterial(tex) {
  return new THREE.MeshBasicMaterial({
    map: tex, transparent: false, alphaTest: 0.32,
    side: THREE.DoubleSide, toneMapped: false,
  });
}

function makePlane(tex, width, height, centerY = height / 2, shiftX = 0) {
  const geo = new THREE.PlaneGeometry(width, height);
  if (shiftX) geo.translate(shiftX, 0, 0);
  const mesh = new THREE.Mesh(geo, spriteMaterial(tex));
  mesh.position.y = centerY;
  mesh.castShadow = false; mesh.receiveShadow = false;
  return mesh;
}

export function createFishMascot() {
  const root = new THREE.Group();
  root.name = 'deepseek-big-fish';
  const bob = new THREE.Group();
  root.add(bob);

  // ---------- 1:1 三视图贴图角色 ----------
  const texFront = loadSpriteTexture('front'); // 504 x 995
  const texSide = loadSpriteTexture('side');   // 527 x 993
  const texBack = loadSpriteTexture('back');   // 497 x 991
  const texSleep = loadSpriteTexture('sleep'); // 630 x 1000

  const H = CHAR_H;
  const frontW = H * (504 / 995);
  const sideW = H * (527 / 993);
  const backW = H * (497 / 991);
  const sleepW = H * (630 / 1000);
  // 侧面图身体中轴（脚/腿）约在裁切图 x=34% 处，对齐到角色根节点
  const sideShift = -(0.34 - 0.5) * sideW;

  const frontMesh = makePlane(texFront, frontW, H);
  frontMesh.position.z = 0.016;
  const backMesh = makePlane(texBack, backW, H);
  backMesh.rotation.y = Math.PI;
  backMesh.position.z = -0.024;
  const sideMesh = makePlane(texSide, sideW, H, H / 2, sideShift);
  sideMesh.rotation.y = Math.PI / 2;
  const sleepMesh = makePlane(texSleep, sleepW, H);
  sleepMesh.position.z = 0.018;
  sleepMesh.visible = false;
  bob.add(sideMesh, backMesh, frontMesh, sleepMesh);

  // 地面柔和椭圆影，增强立牌落地感
  const shadow = new THREE.Mesh(
    new THREE.CircleGeometry(0.24, 28),
    new THREE.MeshBasicMaterial({ color: 0x000000, transparent: true, opacity: 0.26, depthWrite: false })
  );
  shadow.rotation.x = -Math.PI / 2;
  shadow.scale.set(1.0, 0.55, 1.0);
  shadow.position.y = 0.008;
  shadow.renderOrder = 1;
  root.add(shadow);

  // ---------- 睡衣场景：3D 蓬松被子 + 枕头 ----------
  const blanket = new THREE.Group(); blanket.visible = false; bob.add(blanket);
  {
    const bMat = new THREE.MeshStandardMaterial({ color: 0x9db9ff, roughness: 0.9 });
    const bEdge = new THREE.MeshStandardMaterial({ color: 0xeef2ff, roughness: 0.85 });
    const quiltGeo = new THREE.CapsuleGeometry(0.125, 0.56, 8, 18);
    quiltGeo.rotateZ(Math.PI / 2);
    const duvet = new THREE.Mesh(quiltGeo, bMat);
    duvet.scale.set(1.0, 1.22, 1.45);
    duvet.position.set(0, 0.155, 0.19); duvet.castShadow = true; duvet.receiveShadow = true; blanket.add(duvet);
    const edge = new THREE.Mesh(new THREE.CylinderGeometry(0.05, 0.05, 0.84, 16), bEdge);
    edge.rotation.z = Math.PI / 2; edge.position.set(0, 0.285, 0.045); edge.castShadow = true; blanket.add(edge);
    const fold = new THREE.Mesh(new THREE.CylinderGeometry(0.034, 0.034, 0.84, 12), bEdge);
    fold.rotation.z = Math.PI / 2; fold.position.set(0, 0.245, 0.108); fold.castShadow = true; blanket.add(fold);
    const patch = ellipsoid(0.045, 0.03, 0.012, new THREE.MeshStandardMaterial({ color: 0x5277d8, roughness: 0.8 }), 12);
    patch.position.set(0.19, 0.15, 0.365); patch.rotation.x = 0.25; blanket.add(patch);
    const pillow = ellipsoid(0.25, 0.075, 0.085, new THREE.MeshStandardMaterial({ color: 0xf7f9ff, roughness: 0.75 }), 18);
    pillow.position.set(0, 0.54, -0.085); pillow.castShadow = true; blanket.add(pillow);
  }

  // ---------- 道具 ----------
  const broom = createBroom(); bob.add(broom);
  const phone = createPhone(); bob.add(phone);
  const gamepad = createGamepad(); bob.add(gamepad);
  const steamBadge = makeEmojiSprite('🎮', 128);
  steamBadge.scale.set(0.18, 0.18, 1); steamBadge.position.set(0.33, 0.86, 0.03); steamBadge.visible = false; bob.add(steamBadge);

  const dust = new THREE.Group(); dust.visible = false; bob.add(dust);
  const puffs = [];
  for (let i = 0; i < 3; i++) {
    const p = new THREE.Mesh(new THREE.SphereGeometry(0.035, 10, 8), new THREE.MeshBasicMaterial({ color: 0xf1f7ff, transparent: true, opacity: 0.62, depthWrite: false }));
    p.position.set(0.34 + i * 0.06, 0.06 + i * 0.03, 0.20); dust.add(p); puffs.push(p);
  }

  const moon = makeMoonSprite(); moon.scale.set(0.27, 0.27, 1); moon.position.set(0.36, 0.88, 0.02); moon.visible = false; bob.add(moon);
  const zzz = new THREE.Group(); zzz.visible = false; bob.add(zzz);
  const zzzSprites = [];
  for (let i = 0; i < 3; i++) {
    const sp = makeEmojiSprite('💤', 128);
    sp.material = sp.material.clone();
    sp.scale.set(0.15, 0.15, 1); sp.position.set(0.22 + i * 0.09, 0.92 + i * 0.10, 0.06);
    zzz.add(sp); zzzSprites.push(sp);
  }

  // 名称牌 + 状态气泡
  const nameTag = new THREE.Sprite(new THREE.SpriteMaterial({ map: makeNameTexture(), transparent: true, depthTest: true, depthWrite: false }));
  nameTag.scale.set(0.68, 0.121, 1); nameTag.position.set(0, 1.06, 0.02); nameTag.renderOrder = 28; bob.add(nameTag);
  let bubbleMat = null;
  const bubble = new THREE.Sprite(new THREE.SpriteMaterial({ transparent: true, depthTest: true, depthWrite: false }));
  bubble.position.set(0, 1.30, 0.02); bubble.renderOrder = 29; bubble.visible = false; bob.add(bubble);

  const state = { mode: 'idle', t0: performance.now() };

  function setBubble(text, accent) {
    if (!text) { bubble.visible = false; return; }
    const { tex, aspect } = makeSpeechTexture(text, accent);
    if (bubbleMat) { if (bubbleMat.map) bubbleMat.map.dispose(); bubbleMat.dispose(); }
    bubbleMat = new THREE.SpriteMaterial({ map: tex, transparent: true, depthTest: true, depthWrite: false });
    bubble.material = bubbleMat;
    const w = Math.min(1.32, Math.max(0.60, aspect * 0.245 + 0.16));
    bubble.scale.set(w, w * 0.25, 1);
    bubble.visible = true;
  }

  function setMode(mode) {
    const m = FISH_BUBBLE_TEXT[mode] ? mode : 'idle';
    state.mode = m;
    state.t0 = performance.now();
    const sleeping = m === 'watch_sleep';
    frontMesh.visible = !sleeping;
    sideMesh.visible = !sleeping;
    backMesh.visible = !sleeping;
    sleepMesh.visible = sleeping;
    blanket.visible = sleeping;
    shadow.visible = !sleeping;
    broom.visible = m === 'sweeping';
    dust.visible = m === 'sweeping';
    phone.visible = m === 'phone';
    gamepad.visible = m === 'steam';
    steamBadge.visible = m === 'steam';
    zzz.visible = sleeping;
    moon.visible = m === 'sleep_tip';
    bubble.position.set(0, m === 'sleep_tip' ? 1.15 : 1.30, 0.02);
    nameTag.position.set(0, m === 'sleep_tip' ? 1.00 : 1.06, 0.02);
    if (m === 'phone') {
      phone.position.set(0, 0.45, 0.235); phone.rotation.set(-0.28, 0.0, 0.0);
    } else if (m === 'steam') {
      gamepad.position.set(0, 0.43, 0.245); gamepad.rotation.set(-0.42, 0, 0);
    } else if (m === 'sweeping') {
      broom.position.set(0.275, 0.29, 0.165); broom.rotation.set(0.18, 0, -0.40);
    }
    bob.rotation.set(0, 0, 0);
    bob.position.set(0, 0, 0);
    bob.scale.setScalar(1);
    const accents = { idle: '#5eead4', sweeping: '#fbbf24', phone: '#60a5fa', steam: '#a78bfa', sleep_tip: '#fcd34d', watch_sleep: '#93c5fd' };
    setBubble(FISH_BUBBLE_TEXT[m], accents[m] || '#5eead4');
  }

  function update(time) {
    const t = time / 1000;
    const m = state.mode;
    const since = (time - state.t0) / 1000;
    const pop = since < 0.35 ? 1 + 0.10 * Math.sin((since / 0.35) * Math.PI) : 1;

    let bobY = 0.014 * Math.sin(t * 2.1);
    let rotZ = 0.018 * Math.sin(t * 1.6);
    let rotX = 0;
    let scaleY = 1 + 0.006 * Math.sin(t * 2.1);
    if (m === 'sweeping') { bobY = 0.012 * Math.abs(Math.sin(t * 4.5)); rotZ = 0.035 * Math.sin(t * 4.5); }
    else if (m === 'phone') { bobY = 0.008 * Math.sin(t * 2.0); rotX = 0.04; rotZ = 0.018 * Math.sin(t * 1.3); }
    else if (m === 'steam') { bobY = 0.024 * Math.abs(Math.sin(t * 5.0)); rotX = 0.04 + 0.015 * Math.sin(t * 5.0); rotZ = 0.02 * Math.sin(t * 2.5); }
    else if (m === 'sleep_tip') { bobY = 0.010 * Math.sin(t * 1.4); rotZ = 0.06 + 0.022 * Math.sin(t * 0.9); rotX = 0.05; }
    else if (m === 'watch_sleep') { bobY = 0.004 * Math.sin(t * 1.1); rotZ = 0; rotX = 0; scaleY = 1 + 0.004 * Math.sin(t * 1.1); }
    bob.position.y = bobY;
    bob.rotation.x = rotX;
    bob.rotation.z = rotZ;
    bob.scale.set(pop, pop * scaleY, pop);

    if (m === 'sweeping') {
      broom.rotation.z = -0.34 + 0.36 * Math.sin(t * 6.3);
      broom.rotation.x = 0.18 + 0.10 * Math.cos(t * 6.3);
      puffs.forEach((p, i) => {
        const ph = (t * 1.25 + i / 3) % 1;
        p.position.set(0.34 + ph * 0.22 + i * 0.03, 0.04 + ph * 0.11, 0.20 + i * 0.04);
        const sc = 0.55 + ph * 1.25; p.scale.setScalar(sc);
        p.material.opacity = 0.62 * (1 - ph);
      });
    } else if (m === 'phone') {
      phone.rotation.x = -0.28 + 0.04 * Math.sin(t * 3.1);
      phone.rotation.y = 0.06 * Math.sin(t * 2.0);
      phone.position.y = 0.45 + 0.007 * Math.sin(t * 2.6);
      if (phone.userData.glow) phone.userData.glow.intensity = 0.45 + 0.16 * Math.sin(t * 4.0);
    } else if (m === 'steam') {
      gamepad.rotation.z = 0.06 * Math.sin(t * 5.6);
      gamepad.position.y = 0.43 + 0.008 * Math.sin(t * 5.2);
      (gamepad.userData.buttons || []).forEach((b, i) => { b.position.y = 0.038 + (Math.sin(t * 9 + i * 1.7) > 0.7 ? 0.012 : 0); });
      steamBadge.position.y = 0.86 + 0.035 * Math.sin(t * 3.2);
    } else if (m === 'sleep_tip') {
      moon.position.y = 0.88 + 0.035 * Math.sin(t * 1.6);
      moon.material.rotation = 0.12 * Math.sin(t * 0.9);
    } else if (m === 'watch_sleep') {
      zzzSprites.forEach((sp, i) => {
        const ph = (t * 0.28 + i / 3) % 1;
        sp.position.set(0.40 + ph * 0.16 + i * 0.03, 0.90 + ph * 0.26, 0.10);
        const sc = 0.10 + ph * 0.12; sp.scale.set(sc, sc, 1);
        sp.material.opacity = 0.9 * Math.sin(Math.PI * Math.min(1, ph * 1.15));
      });
    }
  }

  setMode('idle');
  return {
    root, bob, state, setMode, update,
    parts: { body: frontMesh, side: sideMesh, back: backMesh, sleep: sleepMesh, blanket, zzz, moon, broom, phone, gamepad },
  };
}