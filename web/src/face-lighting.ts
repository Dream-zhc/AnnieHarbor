// 3D 数字人演播台的影棚打光、程序化柔光箱环境贴图（PMREM）、画质档位与真人写实材质安全调校。
// 纯数据配置与 Three.js 灯光工厂分层，既支持单元测试，也支持在演播台零重载实时切换打光与画质。
import * as THREE from 'three';

export type LightingPreset='studio'|'daylight'|'cinematic'|'inspect';
export type RenderQuality='high'|'balanced'|'smooth';
export type ModelVisualProfile='sora'|'photoreal'|'stylized'|'white';

export type LightingPresetMeta={
  id:LightingPreset;
  label:string;
  shortLabel:string;
  title:string;
};

export const LIGHTING_PRESETS:readonly LightingPresetMeta[]=[
  {id:'studio',label:'影棚柔光',shortLabel:'影棚',title:'45° 暖白八角柔光主灯 + 冷平衡补光 + 发丝轮廓 + 下颌反光板，最适合真人仿生人像'},
  {id:'daylight',label:'自然窗光',shortLabel:'窗光',title:'侧向柔和日光 + 清透天光漫反射，皮肤自然通透'},
  {id:'cinematic',label:'质感轮廓',shortLabel:'轮廓',title:'强立体雕塑主光 + 冷色发丝轮廓分离，突出仿生皮肤与五官体积'},
  {id:'inspect',label:'均匀检视',shortLabel:'检视',title:'低反差高显色中性布光，便于检查口型咬字、贴图细节与 3D 表面舵机锚点'},
];

export type RenderQualityMeta={
  id:RenderQuality;
  label:string;
  maxDpr:number;
  shadows:boolean;
  envScale:number;
  title:string;
};

export const RENDER_QUALITIES:readonly RenderQualityMeta[]=[
  {id:'balanced',label:'均衡',maxDpr:1.5,shadows:false,envScale:1,title:'默认推荐：DPR 上限 1.5，关闭阴影 Pass，兼顾 Retina 清晰度与 60fps 流畅度'},
  {id:'high',label:'高画质',maxDpr:2,shadows:true,envScale:1.05,title:'DPR 上限 2.0，真人写实模型启用主光柔和阴影（对 GPU 要求更高）'},
  {id:'smooth',label:'流畅',maxDpr:1,shadows:false,envScale:0.9,title:'DPR 锁定 1.0，适合局域网平板或轻薄本稳定高帧率'},
];

export function qualityMeta(quality:RenderQuality):RenderQualityMeta{
  return RENDER_QUALITIES.find(item=>item.id===quality)??RENDER_QUALITIES[0];
}

export type LightRigValues={
  hemiSky:number;
  hemiGround:number;
  hemiIntensity:number;
  keyColor:number;
  keyIntensity:number;
  keyPos:readonly [number,number,number];
  fillColor:number;
  fillIntensity:number;
  fillPos:readonly [number,number,number];
  rimColor:number;
  rimIntensity:number;
  rimPos:readonly [number,number,number];
  bounceColor:number;
  bounceIntensity:number;
  bouncePos:readonly [number,number,number];
  envIntensity:number;
  exposure:number;
};

const RIG_TABLE:Record<ModelVisualProfile,Record<LightingPreset,LightRigValues>>={
  sora:{
    studio:{
      hemiSky:0xfffaf6,hemiGround:0xdcc4c8,hemiIntensity:1.02,
      keyColor:0xfff6f0,keyIntensity:1.72,keyPos:[-1.25,1.08,1.65],
      fillColor:0xdfebff,fillIntensity:0.36,fillPos:[1.5,0.35,1.45],
      rimColor:0xc2d8ff,rimIntensity:1.18,rimPos:[1.05,1.15,-1.55],
      bounceColor:0xffe9dc,bounceIntensity:0.22,bouncePos:[0,-1.1,1.35],
      envIntensity:0.48,exposure:1.02,
    },
    daylight:{
      hemiSky:0xf4f8ff,hemiGround:0xd8cec9,hemiIntensity:1.18,
      keyColor:0xfffdf9,keyIntensity:1.86,keyPos:[-1.65,1.25,1.35],
      fillColor:0xcfe4ff,fillIntensity:0.54,fillPos:[1.55,0.55,1.35],
      rimColor:0xdbeafe,rimIntensity:0.86,rimPos:[1.1,1.2,-1.5],
      bounceColor:0xfff3eb,bounceIntensity:0.24,bouncePos:[0,-1.05,1.35],
      envIntensity:0.60,exposure:1.05,
    },
    cinematic:{
      hemiSky:0xdce8ff,hemiGround:0x66565c,hemiIntensity:0.64,
      keyColor:0xffead8,keyIntensity:2.15,keyPos:[-1.55,0.95,1.22],
      fillColor:0x9cc0ff,fillIntensity:0.20,fillPos:[1.6,0.25,1.2],
      rimColor:0x82c2ff,rimIntensity:2.05,rimPos:[1.25,1.15,-1.35],
      bounceColor:0xffd8c2,bounceIntensity:0.14,bouncePos:[0,-1.1,1.2],
      envIntensity:0.36,exposure:1.0,
    },
    inspect:{
      hemiSky:0xffffff,hemiGround:0xdbd6d4,hemiIntensity:1.22,
      keyColor:0xfffcfa,keyIntensity:1.45,keyPos:[-0.95,1.15,1.85],
      fillColor:0xf2f6ff,fillIntensity:0.82,fillPos:[1.25,0.55,1.65],
      rimColor:0xe2ecff,rimIntensity:0.72,rimPos:[0.95,1.1,-1.6],
      bounceColor:0xfff4ed,bounceIntensity:0.36,bouncePos:[0,-1.0,1.5],
      envIntensity:0.56,exposure:1.02,
    },
  },
  photoreal:{
    studio:{
      hemiSky:0xfffaf6,hemiGround:0xc9b5b8,hemiIntensity:0.96,
      keyColor:0xfff5ec,keyIntensity:1.88,keyPos:[-1.2,1.15,1.7],
      fillColor:0xdce9ff,fillIntensity:0.54,fillPos:[1.5,0.35,1.4],
      rimColor:0xc6dcff,rimIntensity:1.45,rimPos:[1.1,1.25,-1.5],
      bounceColor:0xffe8da,bounceIntensity:0.32,bouncePos:[0,-1.1,1.4],
      envIntensity:0.72,exposure:1.04,
    },
    daylight:{
      hemiSky:0xf0f6ff,hemiGround:0xc2b8b4,hemiIntensity:0.86,
      keyColor:0xfffcf6,keyIntensity:2.22,keyPos:[-1.65,1.32,1.28],
      fillColor:0xc4deff,fillIntensity:0.56,fillPos:[1.55,0.55,1.25],
      rimColor:0xdcebff,rimIntensity:1.38,rimPos:[1.12,1.28,-1.45],
      bounceColor:0xffeede,bounceIntensity:0.28,bouncePos:[0,-1.05,1.35],
      envIntensity:0.78,exposure:1.06,
    },
    cinematic:{
      hemiSky:0xd5e4ff,hemiGround:0x594c52,hemiIntensity:0.56,
      keyColor:0xffe8d4,keyIntensity:2.32,keyPos:[-1.55,1.0,1.2],
      fillColor:0x90b8ff,fillIntensity:0.26,fillPos:[1.6,0.2,1.15],
      rimColor:0x7ec2ff,rimIntensity:2.28,rimPos:[1.25,1.2,-1.35],
      bounceColor:0xffd4bc,bounceIntensity:0.16,bouncePos:[0,-1.1,1.2],
      envIntensity:0.48,exposure:1.02,
    },
    inspect:{
      hemiSky:0xffffff,hemiGround:0xd6d2d0,hemiIntensity:1.24,
      keyColor:0xfffdfb,keyIntensity:1.52,keyPos:[-0.9,1.15,1.85],
      fillColor:0xf2f6ff,fillIntensity:1.02,fillPos:[1.2,0.55,1.65],
      rimColor:0xe2ecff,rimIntensity:0.82,rimPos:[0.95,1.15,-1.6],
      bounceColor:0xfff4ed,bounceIntensity:0.44,bouncePos:[0,-1.0,1.5],
      envIntensity:0.78,exposure:1.04,
    },
  },
  stylized:{
    studio:{
      hemiSky:0xffffff,hemiGround:0xe1cbcf,hemiIntensity:2.1,
      keyColor:0xfff8f5,keyIntensity:1.05,keyPos:[-0.65,1.2,2.0],
      fillColor:0xe6efff,fillIntensity:0.26,fillPos:[1.35,0.4,1.6],
      rimColor:0xb8d4ff,rimIntensity:1.5,rimPos:[1.0,1.05,-1.5],
      bounceColor:0xfff0e8,bounceIntensity:0.14,bouncePos:[0,-1.0,1.4],
      envIntensity:0.75,exposure:1.0,
    },
    daylight:{
      hemiSky:0xf7fbff,hemiGround:0xe2dad6,hemiIntensity:2.25,
      keyColor:0xffffff,keyIntensity:1.15,keyPos:[-1.1,1.3,1.8],
      fillColor:0xdceaff,fillIntensity:0.36,fillPos:[1.4,0.6,1.5],
      rimColor:0xd4e6ff,rimIntensity:1.2,rimPos:[1.0,1.1,-1.5],
      bounceColor:0xfff6f0,bounceIntensity:0.16,bouncePos:[0,-1.0,1.4],
      envIntensity:0.82,exposure:1.02,
    },
    cinematic:{
      hemiSky:0xe0ecff,hemiGround:0xb49ea8,hemiIntensity:1.62,
      keyColor:0xffeedd,keyIntensity:1.38,keyPos:[-1.25,1.0,1.5],
      fillColor:0x9fc2ff,fillIntensity:0.22,fillPos:[1.5,0.2,1.2],
      rimColor:0x7ec4ff,rimIntensity:2.15,rimPos:[1.15,1.1,-1.4],
      bounceColor:0xffe2d2,bounceIntensity:0.10,bouncePos:[0,-1.0,1.3],
      envIntensity:0.55,exposure:1.0,
    },
    inspect:{
      hemiSky:0xffffff,hemiGround:0xe6e2e0,hemiIntensity:2.35,
      keyColor:0xffffff,keyIntensity:0.98,keyPos:[-0.6,1.1,2.0],
      fillColor:0xf4f7ff,fillIntensity:0.55,fillPos:[1.1,0.5,1.8],
      rimColor:0xdce8ff,rimIntensity:0.95,rimPos:[0.9,1.0,-1.5],
      bounceColor:0xfff6f2,bounceIntensity:0.24,bouncePos:[0,-1.0,1.5],
      envIntensity:0.8,exposure:1.0,
    },
  },
  white:{
    studio:{
      hemiSky:0xffffff,hemiGround:0x6b7480,hemiIntensity:1.08,
      keyColor:0xfff9f4,keyIntensity:2.45,keyPos:[-1.2,1.6,2.4],
      fillColor:0xfff2e8,fillIntensity:0.54,fillPos:[1.45,-0.3,1.8],
      rimColor:0xd6e5ff,rimIntensity:1.38,rimPos:[1.8,1.2,-1.6],
      bounceColor:0xe8eef6,bounceIntensity:0.22,bouncePos:[0,-1.3,1.6],
      envIntensity:0.5,exposure:1.02,
    },
    daylight:{
      hemiSky:0xf3f7ff,hemiGround:0x7c8594,hemiIntensity:1.25,
      keyColor:0xffffff,keyIntensity:2.55,keyPos:[-1.55,1.75,2.0],
      fillColor:0xdbeafe,fillIntensity:0.72,fillPos:[1.6,0.2,1.7],
      rimColor:0xe2ecff,rimIntensity:1.1,rimPos:[1.6,1.2,-1.6],
      bounceColor:0xf1f5f9,bounceIntensity:0.26,bouncePos:[0,-1.2,1.6],
      envIntensity:0.6,exposure:1.05,
    },
    cinematic:{
      hemiSky:0xdce8ff,hemiGround:0x363d4a,hemiIntensity:0.62,
      keyColor:0xffeedd,keyIntensity:2.85,keyPos:[-1.55,1.45,1.65],
      fillColor:0x93c5fd,fillIntensity:0.24,fillPos:[1.6,-0.2,1.5],
      rimColor:0x7dd3fc,rimIntensity:2.25,rimPos:[1.7,1.25,-1.45],
      bounceColor:0xcbd5e1,bounceIntensity:0.12,bouncePos:[0,-1.3,1.4],
      envIntensity:0.35,exposure:1.0,
    },
    inspect:{
      hemiSky:0xffffff,hemiGround:0x8a93a0,hemiIntensity:1.38,
      keyColor:0xffffff,keyIntensity:2.05,keyPos:[-0.95,1.4,2.4],
      fillColor:0xf8fafc,fillIntensity:0.95,fillPos:[1.35,0.2,2.0],
      rimColor:0xe2e8f0,rimIntensity:0.95,rimPos:[1.4,1.1,-1.6],
      bounceColor:0xf8fafc,bounceIntensity:0.38,bouncePos:[0,-1.2,1.8],
      envIntensity:0.55,exposure:1.02,
    },
  },
};

export function lightConfigFor(profile:ModelVisualProfile,preset:LightingPreset):LightRigValues{
  return RIG_TABLE[profile][preset];
}

/**
 * 程序化人像摄影棚柔光箱环境贴图（单次 PMREM 烘焙）。
 * 相比通用白盒 RoomEnvironment，能提供真实的眼球柔光箱高光（Catchlight）和柔和皮肤环境漫反射。
 */
export function createPortraitEnvironment(renderer:THREE.WebGLRenderer):THREE.Texture{
  const envScene=new THREE.Scene();
  const disposables:Array<{dispose():void}>=[];
  const addPanel=(w:number,h:number,color:number,intensity:number,pos:[number,number,number],look:[number,number,number]=[0,0,0])=>{
    const geo=new THREE.PlaneGeometry(w,h);
    const mat=new THREE.MeshBasicMaterial({color:new THREE.Color(color).multiplyScalar(intensity),side:THREE.DoubleSide});
    const mesh=new THREE.Mesh(geo,mat);
    mesh.position.set(pos[0],pos[1],pos[2]);
    mesh.lookAt(look[0],look[1],look[2]);
    envScene.add(mesh);
    disposables.push(geo,mat);
  };
  // 暗室影棚穹顶，保持柔和明暗对比不发灰
  const domeGeo=new THREE.SphereGeometry(18,16,12);
  const domeMat=new THREE.MeshBasicMaterial({color:0x1b202b,side:THREE.BackSide});
  envScene.add(new THREE.Mesh(domeGeo,domeMat));
  disposables.push(domeGeo,domeMat);
  // 45° 左前上八角主柔光箱（核心眼神光来源）
  addPanel(4.2,4.2,0xfff5ea,4.2,[-4.8,3.6,6.2]);
  // 顶前微条灯（额头与鼻梁柔光过渡）
  addPanel(5.5,1.2,0xfffaf5,2.2,[0,6.5,2.8]);
  // 右侧冷灰补光柔板
  addPanel(4.8,5.2,0xc8dcff,1.55,[6.2,1.2,3.4]);
  // 后右上发丝轮廓条灯
  addPanel(2.6,6.0,0xaed0ff,3.4,[4.4,3.8,-5.2]);
  // 正下前暖色反光板（消除眼袋与下颌暗死）
  addPanel(5.0,2.8,0xffe4d4,1.05,[0,-4.8,4.6]);

  const pmrem=new THREE.PMREMGenerator(renderer);
  const texture=pmrem.fromScene(envScene,0.032).texture;
  pmrem.dispose();
  for(const item of disposables)item.dispose();
  return texture;
}

export type CustomLightOverride={
  /** 水平方位角 [-1, 1] 映射 -78° ~ +78°（负值左前主光，正值右前主光）。 */
  azimuth:number;
  /** 俯仰高度 [-0.35, 1] 映射低角度轮廓光到高角度伦勃朗/蝴蝶光。 */
  elevation:number;
  /** 色温偏置 [-1, 1]（-1 偏冷清澈日光，0 预设原色，+1 偏暖琥珀人像光）。 */
  warmth:number;
  /** 发丝与下颌轮廓光倍率 [0.35, 2.2]。 */
  rimBoost:number;
};

export type StudioLightRig={
  readonly key:THREE.DirectionalLight;
  readonly catchlightDir:THREE.Vector3;
  apply(preset:LightingPreset,quality?:RenderQuality,immediate?:boolean):void;
  setCustom(override:CustomLightOverride|null,immediate?:boolean):void;
  step(dt:number,reducedMotion?:boolean):void;
  configureShadowTarget(center:THREE.Vector3,radius:number):void;
};

const clampNum=(v:number,lo:number,hi:number)=>Math.min(hi,Math.max(lo,v));

/** 根据色温偏移 [-1, 1] 微调灯色，保持写实肤色自然不偏绿。 */
function tintColorWarmth(baseHex:number,warmth:number,out:THREE.Color){
  out.setHex(baseHex);
  const w=clampNum(warmth,-1,1);
  if(Math.abs(w)<1e-3)return out;
  const target=w>0?new THREE.Color(0xffc996):new THREE.Color(0xc2dcff);
  out.lerp(target,Math.abs(w)*0.48);
  return out;
}

/** 根据 2D 柔光箱轨道控制参数计算 3D 主光、对侧补光与发丝轮廓光坐标。 */
export function computeOrbitLightVectors(azimuth:number,elevation:number){
  const az=clampNum(azimuth,-1,1)*((78*Math.PI)/180);
  const el=clampNum(elevation,-0.35,1)*((56*Math.PI)/180);
  const dist=2.35;
  const cosEl=Math.cos(el);
  const kx=Math.sin(az)*cosEl*dist;
  const ky=Math.sin(el)*dist+0.22;
  const kz=Math.cos(az)*cosEl*dist;
  // 补光与发丝轮廓光自动与主光形成立体三角夹角
  const fillX=-Math.sign(az||-1)*1.55;
  const rimX=-Math.sin(az)*1.35+(Math.abs(az)<0.18?1.05:0);
  return {
    key:[kx,ky,kz] as const,
    fill:[fillX,0.35,1.38] as const,
    rim:[rimX,1.18,-1.48] as const,
  };
}

/** 挂载四点人像影棚布光系统到 Three.js 场景，支持 350ms 平滑调光、实时柔光箱轨道交互与画质切换。 */
export function attachStudioLightRig(
  scene:THREE.Scene,
  renderer:THREE.WebGLRenderer,
  profile:ModelVisualProfile,
  initialPreset:LightingPreset='studio',
  initialQuality:RenderQuality='balanced',
):StudioLightRig{
  const hemi=new THREE.HemisphereLight(0xffffff,0x888888,1);
  const key=new THREE.DirectionalLight(0xffffff,1);
  const fill=new THREE.DirectionalLight(0xffffff,0.5);
  const rim=new THREE.DirectionalLight(0xffffff,1);
  const bounce=new THREE.DirectionalLight(0xffffff,0.2);
  key.shadow.mapSize.set(1024,1024);
  key.shadow.bias=-0.0004;
  key.shadow.normalBias=0.012;
  key.shadow.radius=2.5;
  scene.add(hemi,key,key.target,fill,rim,bounce);

  let currentPreset=initialPreset;
  let currentQuality=initialQuality;
  let customOverride:CustomLightOverride|null=null;
  let shadowCenter=new THREE.Vector3(0,0,0);
  let shadowRadius=1;

  // 平滑插值目标（零每帧对象分配）
  const goalHemiSky=new THREE.Color(),goalHemiGround=new THREE.Color();
  const goalKeyColor=new THREE.Color(),goalFillColor=new THREE.Color();
  const goalRimColor=new THREE.Color(),goalBounceColor=new THREE.Color();
  const goalKeyPos=new THREE.Vector3(),goalFillPos=new THREE.Vector3();
  const goalRimPos=new THREE.Vector3(),goalBouncePos=new THREE.Vector3();
  const catchlightDir=new THREE.Vector3(-0.36,0.22,1.0).normalize();
  const goalCatchDir=new THREE.Vector3(-0.36,0.22,1.0).normalize();
  const tmpDir=new THREE.Vector3();
  let goalHemiI=1,goalKeyI=1,goalFillI=0.5,goalRimI=1,goalBounceI=0.2;
  let goalEnvI=0.6,goalExposure=1;
  let settling=false;

  const updateTargets=(immediate:boolean)=>{
    const cfg=lightConfigFor(profile,currentPreset);
    const q=qualityMeta(currentQuality);
    const warmth=customOverride?.warmth??0;
    const rimBoost=clampNum(customOverride?.rimBoost??1,0.35,2.2);
    const orbit=customOverride?computeOrbitLightVectors(customOverride.azimuth,customOverride.elevation):null;
    const keyVec=orbit?orbit.key:cfg.keyPos;
    const fillVec=orbit?orbit.fill:cfg.fillPos;
    const rimVec=orbit?orbit.rim:cfg.rimPos;

    tintColorWarmth(cfg.hemiSky,warmth*0.45,goalHemiSky);
    goalHemiGround.setHex(cfg.hemiGround);
    goalHemiI=cfg.hemiIntensity;
    tintColorWarmth(cfg.keyColor,warmth,goalKeyColor);
    goalKeyI=cfg.keyIntensity;
    goalKeyPos.set(
      shadowCenter.x+keyVec[0]*shadowRadius,
      shadowCenter.y+keyVec[1]*shadowRadius,
      shadowCenter.z+keyVec[2]*shadowRadius,
    );
    key.target.position.copy(shadowCenter);
    tintColorWarmth(cfg.fillColor,-warmth*0.35,goalFillColor);
    goalFillI=cfg.fillIntensity;
    goalFillPos.set(fillVec[0],fillVec[1],fillVec[2]);
    goalRimColor.setHex(cfg.rimColor);
    goalRimI=cfg.rimIntensity*rimBoost;
    goalRimPos.set(rimVec[0],rimVec[1],rimVec[2]);
    goalBounceColor.setHex(cfg.bounceColor);
    goalBounceI=cfg.bounceIntensity;
    goalBouncePos.set(cfg.bouncePos[0],cfg.bouncePos[1],cfg.bouncePos[2]);
    goalEnvI=cfg.envIntensity*q.envScale;
    goalExposure=cfg.exposure;

    // 眼神光方向同步跟随柔光箱方位，保留正面反射权重防止极端侧光导致眼球无高光
    if(customOverride){
      tmpDir.set(keyVec[0]*0.34,clampNum(keyVec[1]*0.26,-0.08,0.44),1.0).normalize();
      goalCatchDir.copy(tmpDir);
    }else{
      goalCatchDir.set(-0.36,0.22,1.0).normalize();
    }

    const enableShadows=q.shadows&&(profile==='photoreal'||profile==='sora'||profile==='white');
    key.castShadow=enableShadows;
    renderer.shadowMap.enabled=enableShadows;
    if(enableShadows)renderer.shadowMap.type=THREE.PCFSoftShadowMap;

    if(immediate){
      hemi.color.copy(goalHemiSky);hemi.groundColor.copy(goalHemiGround);hemi.intensity=goalHemiI;
      key.color.copy(goalKeyColor);key.intensity=goalKeyI;key.position.copy(goalKeyPos);
      fill.color.copy(goalFillColor);fill.intensity=goalFillI;fill.position.copy(goalFillPos);
      rim.color.copy(goalRimColor);rim.intensity=goalRimI;rim.position.copy(goalRimPos);
      bounce.color.copy(goalBounceColor);bounce.intensity=goalBounceI;bounce.position.copy(goalBouncePos);
      catchlightDir.copy(goalCatchDir);
      scene.environmentIntensity=goalEnvI;
      renderer.toneMappingExposure=goalExposure;
      settling=false;
    }else{
      settling=true;
    }
  };

  updateTargets(true);

  return {
    key,
    catchlightDir,
    apply(preset,quality,immediate=false){
      currentPreset=preset;
      if(quality)currentQuality=quality;
      updateTargets(immediate);
    },
    setCustom(override,immediate=false){
      customOverride=override;
      updateTargets(immediate);
    },
    step(dt,reducedMotion=false){
      if(!settling)return;
      const tau=customOverride?0.065:0.13;
      const a=reducedMotion?1:1-Math.exp(-Math.min(0.1,Math.max(0.001,dt))/tau);
      hemi.color.lerp(goalHemiSky,a);
      hemi.groundColor.lerp(goalHemiGround,a);
      hemi.intensity+=(goalHemiI-hemi.intensity)*a;
      key.color.lerp(goalKeyColor,a);
      key.intensity+=(goalKeyI-key.intensity)*a;
      key.position.lerp(goalKeyPos,a);
      fill.color.lerp(goalFillColor,a);
      fill.intensity+=(goalFillI-fill.intensity)*a;
      fill.position.lerp(goalFillPos,a);
      rim.color.lerp(goalRimColor,a);
      rim.intensity+=(goalRimI-rim.intensity)*a;
      rim.position.lerp(goalRimPos,a);
      bounce.color.lerp(goalBounceColor,a);
      bounce.intensity+=(goalBounceI-bounce.intensity)*a;
      bounce.position.lerp(goalBouncePos,a);
      catchlightDir.lerp(goalCatchDir,a).normalize();
      scene.environmentIntensity+=(goalEnvI-scene.environmentIntensity)*a;
      renderer.toneMappingExposure+=(goalExposure-renderer.toneMappingExposure)*a;
      const diff=Math.abs(goalKeyI-key.intensity)+Math.abs(goalRimI-rim.intensity)+Math.abs(goalEnvI-scene.environmentIntensity)+key.position.distanceTo(goalKeyPos);
      if(a>=0.99||diff<0.003){
        updateTargets(true);
      }
    },
    configureShadowTarget(center,radius){
      shadowCenter=center.clone();
      shadowRadius=Math.max(0.25,radius);
      const span=shadowRadius*1.45;
      key.shadow.camera.left=-span;
      key.shadow.camera.right=span;
      key.shadow.camera.top=span;
      key.shadow.camera.bottom=-span;
      key.shadow.camera.near=Math.max(0.05,shadowRadius*0.3);
      key.shadow.camera.far=shadowRadius*8;
      key.shadow.camera.updateProjectionMatrix();
      updateTargets(true);
    },
  };
}

/**
 * 针对非 Sora 的真人写实 PBR 模型（Lily / MPFB / Avaturn / AvatarStudio / RPM）做安全拟真调校：
 * 修正金属度、压制皮肤塑料感、增加暖色暗面漫反射包裹（轻量次表面散射近似），并提亮眼球湿润光泽。
 */
export function polishRealisticMaterials(materials:Iterable<THREE.Material>){
  for(const raw of materials){
    const mat=raw as THREE.MeshStandardMaterial;
    if(!mat.isMeshStandardMaterial)continue;
    const name=mat.name||'';
    if(/teeth|tongue|skin|head|face|body|eye|cornea|iris|mouth|lip|ear|neck|arm|hand|hair|lash|brow/i.test(name)){
      mat.metalness=0;
    }
    if(/cornea|eye_?wet|eye_?outer|tear|lens|sclera|iris|eye/i.test(name)&&!/lash|brow|lid|socket/i.test(name)){
      mat.envMapIntensity=Math.max(mat.envMapIntensity??1,1.25);
      if(mat instanceof THREE.MeshPhysicalMaterial){
        mat.clearcoat=Math.max(mat.clearcoat,0.88);
        mat.clearcoatRoughness=Math.min(mat.clearcoatRoughness||0.16,0.12);
      }else if(!mat.roughnessMap){
        mat.roughness=Math.min(mat.roughness,0.18);
      }
      continue;
    }
    if(/hair|lash|brow|beard|fuzz/i.test(name)){
      if(!mat.roughnessMap)mat.roughness=Math.max(mat.roughness,0.68);
      mat.envMapIntensity=Math.min(mat.envMapIntensity??1,0.58);
      continue;
    }
    if(/skin|head|face|body|neck|arm|hand/i.test(name)&&!/cloth|shirt|pant|shoe|glass/i.test(name)){
      if(!mat.roughnessMap&&mat.roughness<0.42)mat.roughness=0.52;
      if(mat.normalMap&&mat.normalScale.x>0.85)mat.normalScale.multiplyScalar(0.75);
      // 轻量化次表面散射暖色暗面补光，让阴影边缘呈现人皮肤的微红血色而非灰暗塑料感
      const prevCompile=mat.onBeforeCompile;
      mat.onBeforeCompile=(shader,renderer)=>{
        prevCompile?.(shader,renderer);
        shader.fragmentShader=shader.fragmentShader.replace('#include <lights_fragment_end>',`
          #include <lights_fragment_end>
          float sssWrap = 1.0 - smoothstep(-0.25, 0.58, dot(normal, vec3(-0.5, 0.45, 0.74)));
          reflectedLight.indirectDiffuse += diffuseColor.rgb * vec3(0.11, 0.048, 0.036) * sssWrap;
        `);
      };
      mat.customProgramCacheKey=()=>'annie-photoreal-skin-v1';
    }
  }
}
