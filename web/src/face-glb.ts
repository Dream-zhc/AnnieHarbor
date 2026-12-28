// 本地 GLB / VRM 角色（如大肥鱼 BlueMaid 6.2）3D 视图：
// 复用 Three.js 内置 GLTFLoader、同一套相机预设、21 表面发力锚点、实时口型/生理眨眼/视线驱动，
// 并平滑播放内置全身骨骼动画（待机呼吸、挥手、甩鲸鱼尾、说话手势等），头颈与表情层无缝叠加。
import * as THREE from 'three';
import {GLTFLoader} from 'three/examples/jsm/loaders/GLTFLoader.js';
import {MeshoptDecoder} from 'three/examples/jsm/libs/meshopt_decoder.module.js';
import {RoomEnvironment} from 'three/examples/jsm/environments/RoomEnvironment.js';
import {bindCanvasCamera,type CameraPreset,FaceCamera} from './face-camera.ts';
import type {FaceView,ProjectedAnchor} from './face-scene';
import type {AnchorSite} from './actuator-protocol';
import {ARKIT_COUNT,ARKIT_INDEX} from './face-frames.ts';
import {envelope} from './face-curves.ts';
import {
  attachStudioLightRig,
  createPortraitEnvironment,
  polishRealisticMaterials,
  qualityMeta,
  type CustomLightOverride,
  type LightingPreset,
  type ModelVisualProfile,
  type RenderQuality,
} from './face-lighting.ts';
import {
  arkitMorphIndex,
  arkitMouthGains,
  projectLilyFace,
  projectSoraFace,
  BLUEMAID_ANCHORS_LOCAL,
  buildGlbModelActions,
  isArkitRig,
  GLB_BODY_CLIPS,
  GLB_FACE_MORPH_NODES,
  GLB_MORPH_ACTIONS,
  projectGlbFaceMorphs,
} from './face-glb-rig.ts';
import {createVrmMotion,type VrmRig} from './face-vrm-motion.ts';
import {isRealisticModel,readGlbBuffer} from './local-avatar';

const BODY_CLIP_BY_ID=new Map(GLB_BODY_CLIPS.map(item=>[item.id,item]));
const MORPH_ACTION_BY_ID=new Map(GLB_MORPH_ACTIONS.map(item=>[item.id,item]));
const TIMED_ATTACK=0.16,TIMED_HOLD=1.8,TIMED_RELEASE=0.44;
const TIMED_DURATION=TIMED_ATTACK+TIMED_HOLD+TIMED_RELEASE;

// 仅用于已标记的 Sora 05。色调映射保留额头高光，眼睛、发片和牙齿分别处理；眼神光支持随 2D 影棚柔光箱轨道平滑联动。
function shadeSora(
  mat:THREE.MeshStandardMaterial,
  oralLight:THREE.IUniform<number>,
  catchlightDir:THREE.IUniform<THREE.Vector3>,
){
  switch(mat.name){
    case 'Character surface':
      mat.normalScale.multiplyScalar(0.6);
      // 给阴影侧补少量暖色漫反射，保留贴图的毛孔与法线。
      mat.onBeforeCompile=shader=>{
        // 按绑定位置选中下睑边缘，让窄带反光随眨眼形变。
        shader.vertexShader='varying float vWetRim;\n'+shader.vertexShader.replace('#include <begin_vertex>',`
          #include <begin_vertex>
          float u = (abs(position.x) - 0.031) / 0.013;
          float margin = 1.5494 + 0.0027 * u*u + 0.0012 * u;
          vWetRim = (1.0 - smoothstep(0.0002, 0.0011, abs(position.y - margin)))
                  * (1.0 - smoothstep(0.5, 1.0, abs(u))) * step(0.09, position.z);
        `);
        shader.fragmentShader='varying float vWetRim;\n'+shader.fragmentShader.replace('#include <lights_fragment_end>',`
          #include <lights_fragment_end>
          reflectedLight.directSpecular += vec3(0.15, 0.13, 0.12) * vWetRim * max(normal.y, 0.0);
          float wrap = 1.0 - smoothstep(-0.2, 0.6, dot(normal, vec3(-0.54, 0.46, 0.7)));
          reflectedLight.indirectDiffuse += diffuseColor.rgb * vec3(0.16, 0.078, 0.059) * wrap;
        `);
      };
      mat.color.setRGB(1,0.955,0.93);
      break;
    case 'Cornea and iris':
      if(mat instanceof THREE.MeshPhysicalMaterial){
        mat.transmission=0;
        mat.clearcoat=0.96;
        mat.clearcoatRoughness=0.12;
        mat.envMapIntensity=1.25;
        // 角膜高光跟随反射方向与实时主光柔光箱方向，转头或拖拽灯位时高光真实在虹膜上滑动。
        mat.onBeforeCompile=shader=>{
          shader.uniforms.uCatchlightDir=catchlightDir;
          shader.fragmentShader='uniform vec3 uCatchlightDir;\n'+shader.fragmentShader.replace('#include <opaque_fragment>',`
            vec3 r = reflect(-normalize(vViewPosition), normal);
            float light = distance(r, normalize(uCatchlightDir));
            outgoingLight += vec3(1.0, 0.96, 0.89) * (1.4 - 1.4 * smoothstep(0.079, 0.19, light));
            #include <opaque_fragment>
          `);
        };
      }
      break;
    case 'Fitted cards':
      mat.alphaTest=0.025;
      mat.depthWrite=false;
      mat.color.setRGB(0.39,0.32,0.29);
      mat.envMapIntensity=0.5;
      mat.roughness=0.78;
      break;
    case 'Fitted brow fibers':
    case 'Articulated lashes':
      mat.alphaTest=0.025;
      mat.roughness=0.82;
      break;
    case 'Peach fuzz':
      mat.opacity*=0.4;
      break;
    case 'Enamel and gums':
      mat.color.setRGB(0.79,0.75,0.7);
      mat.envMapIntensity=0.17;
      // 口腔深处不应直接反射轮廓光。
      mat.onBeforeCompile=shader=>{
        shader.uniforms.oralLight=oralLight;
        shader.fragmentShader='uniform float oralLight;\n'+shader.fragmentShader.replace('#include <opaque_fragment>',`
          outgoingLight = mix(totalDiffuse, outgoingLight, 0.08) * oralLight;
          #include <opaque_fragment>
        `);
      };
      break;
  }
}

function stripFaceMorphTracks(clip:THREE.AnimationClip,faceNodes:ReadonlySet<string>):THREE.AnimationClip{
  const tracks=clip.tracks.filter(track=>{
    if(!track.name.endsWith('.morphTargetInfluences'))return true;
    const nodeName=track.name.slice(0,track.name.indexOf('.'));
    return !faceNodes.has(nodeName);
  });
  return new THREE.AnimationClip(clip.name,clip.duration,tracks);
}

/** 某个 ARKit 通道的形态在世界坐标下的最大顶点位移。 */
function morphAmplitude(meshes:readonly THREE.Mesh[],channel:number):number{
  let most=0;
  const scale=new THREE.Vector3();
  for(const mesh of meshes){
    const targets=mesh.geometry.morphAttributes.position;
    const slot=Object.entries(mesh.morphTargetDictionary??{}).find(([key])=>arkitMorphIndex(key)===channel)?.[1];
    const target=slot===undefined?undefined:targets?.[slot];
    if(!target)continue;
    const position=mesh.geometry.getAttribute('position');
    const relative=mesh.geometry.morphTargetsRelative;
    let local=0;
    for(let i=0;i<target.count;i++){
      local=Math.max(local,Math.hypot(target.getX(i)-(relative?0:position.getX(i)),
        target.getY(i)-(relative?0:position.getY(i)),target.getZ(i)-(relative?0:position.getZ(i))));
    }
    scale.setFromMatrixScale(mesh.matrixWorld);
    most=Math.max(most,local*Math.max(scale.x,scale.y,scale.z));
  }
  return most;
}

/** 顶点在静止姿态下渲染出来的世界坐标；蒙皮网格按骨骼算，网格节点自身的偏移不作数。 */
function worldVertex(mesh:THREE.Mesh,index:number,out:THREE.Vector3):THREE.Vector3{
  out.fromBufferAttribute(mesh.geometry.getAttribute('position'),index);
  if((mesh as THREE.SkinnedMesh).isSkinnedMesh)(mesh as THREE.SkinnedMesh).applyBoneTransform(index,out);
  return out.applyMatrix4(mesh.matrixWorld);
}

/** 表情形态推动的顶点（脸）在静止姿态下的世界坐标包围盒，以及带脸网格的最高点（头顶）。 */
function faceBounds(meshes:readonly THREE.Mesh[]):{face:THREE.Box3;top:number}|null{
  const box=new THREE.Box3(),point=new THREE.Vector3();
  let top=-Infinity;
  for(const mesh of meshes){
    const dict=mesh.morphTargetDictionary!,targets=mesh.geometry.morphAttributes.position;
    if(!targets)continue;
    const position=mesh.geometry.getAttribute('position');
    const relative=mesh.geometry.morphTargetsRelative;
    let measured=false;
    for(const name of ['jawOpen','eyeBlinkLeft','eyeBlinkRight','browInnerUp','mouthSmileLeft','mouthSmileRight']){
      const slot=Object.entries(dict).find(([key])=>arkitMorphIndex(key)===ARKIT_INDEX[name as 'jawOpen'])?.[1];
      const target=slot===undefined?undefined:targets[slot];
      if(!target)continue;
      // 只取位移超过本形态最大位移 15% 的顶点，导出时留在身体上的微小噪声不算脸。
      const moved=new Float32Array(target.count);
      let most=0;
      for(let i=0;i<target.count;i++){
        const dx=target.getX(i)-(relative?0:position.getX(i)),dy=target.getY(i)-(relative?0:position.getY(i));
        const dz=target.getZ(i)-(relative?0:position.getZ(i));
        moved[i]=dx*dx+dy*dy+dz*dz;
        if(moved[i]>most)most=moved[i];
      }
      let found=false;
      for(let i=0;i<target.count;i++){
        if(most>0&&moved[i]>most*0.0225){box.expandByPoint(worldVertex(mesh,i,point));found=true;}
      }
      if(found&&!measured){
        measured=true;
        for(let i=0;i<position.count;i++)top=Math.max(top,worldVertex(mesh,i,point).y);
      }
    }
  }
  return box.isEmpty()?null:{face:box,top};
}

type LocalAnchor={bone:'head'|'neck';pos:readonly [number,number,number]};

/** 从 ARKit 52 形态位移质心自动生成 27 个解剖锚点，转换到 head/neck 局部坐标系（天然兼容 VRM 0.x 旋转）。 */
function buildArkitAnchors(
  meshes:readonly THREE.Mesh[],
  face:THREE.Box3,
  headBone:THREE.Object3D|null,
  neckBone:THREE.Object3D|null,
):Partial<Record<AnchorSite,LocalAnchor>>{
  const anchors:Partial<Record<AnchorSite,LocalAnchor>>={};
  const center=face.getCenter(new THREE.Vector3());
  const size=face.getSize(new THREE.Vector3());
  const setWorld=(site:AnchorSite,world:THREE.Vector3,boneName:'head'|'neck'='head')=>{
    const bone=boneName==='neck'?(neckBone??headBone):headBone;
    if(!bone)return;
    const local=bone.worldToLocal(world.clone());
    anchors[site]={bone:boneName==='neck'&&neckBone?'neck':'head',pos:[local.x,local.y,local.z]};
  };
  const morphCentroid=(names:readonly string[],filter?:(wx:number,wy:number,wz:number)=>boolean)=>{
    let sx=0,sy=0,sz=0,sw=0;
    const pt=new THREE.Vector3();
    for(const mesh of meshes){
      const dict=mesh.morphTargetDictionary!,targets=mesh.geometry.morphAttributes.position;
      if(!targets)continue;
      const position=mesh.geometry.getAttribute('position');
      const relative=mesh.geometry.morphTargetsRelative;
      for(const name of names){
        const channel=ARKIT_INDEX[name as 'jawOpen'];
        const slot=Object.entries(dict).find(([key])=>arkitMorphIndex(key)===channel)?.[1];
        const target=slot===undefined?undefined:targets[slot];
        if(!target)continue;
        let most=0;
        const mag=new Float32Array(target.count);
        for(let i=0;i<target.count;i++){
          const dx=target.getX(i)-(relative?0:position.getX(i));
          const dy=target.getY(i)-(relative?0:position.getY(i));
          const dz=target.getZ(i)-(relative?0:position.getZ(i));
          const d=Math.hypot(dx,dy,dz);
          mag[i]=d;
          if(d>most)most=d;
        }
        if(most<=1e-6)continue;
        const cutoff=most*0.42;
        for(let i=0;i<target.count;i++){
          if(mag[i]<cutoff)continue;
          worldVertex(mesh,i,pt);
          if(filter&&!filter(pt.x,pt.y,pt.z))continue;
          const w=mag[i]*mag[i];
          sx+=pt.x*w;sy+=pt.y*w;sz+=pt.z*w;sw+=w;
        }
      }
    }
    return sw>0?new THREE.Vector3(sx/sw,sy/sw,sz/sw):null;
  };
  const pick=(site:AnchorSite,names:readonly string[],filter?:(wx:number,wy:number,wz:number)=>boolean)=>{
    const pt=morphCentroid(names,filter);
    if(pt)setWorld(site,pt);
    return pt;
  };
  const sideL=(wx:number)=>wx>center.x+size.x*0.02;
  const sideR=(wx:number)=>wx<center.x-size.x*0.02;
  const lidLU=pick('eyelid_lu',['eyeBlinkLeft','eyeWideLeft'],sideL);
  const lidRU=pick('eyelid_ru',['eyeBlinkRight','eyeWideRight'],sideR);
  const eyeLY=lidLU?lidLU.y-size.y*0.04:center.y+size.y*0.18;
  const eyeRY=lidRU?lidRU.y-size.y*0.04:center.y+size.y*0.18;
  const lidLD=pick('eyelid_ld',['eyeSquintLeft'],(wx,wy)=>sideL(wx)&&wy<eyeLY+size.y*0.02);
  const lidRD=pick('eyelid_rd',['eyeSquintRight'],(wx,wy)=>sideR(wx)&&wy<eyeRY+size.y*0.02);
  const eyeL=lidLU&&lidLD?lidLU.clone().add(lidLD).multiplyScalar(0.5):
    lidLU?new THREE.Vector3(lidLU.x,eyeLY,lidLU.z):new THREE.Vector3(center.x+size.x*0.20,eyeLY,face.max.z);
  const eyeR=lidRU&&lidRD?lidRU.clone().add(lidRD).multiplyScalar(0.5):
    lidRU?new THREE.Vector3(lidRU.x,eyeRY,lidRU.z):new THREE.Vector3(center.x-size.x*0.20,eyeRY,face.max.z);
  setWorld('eye_l',eyeL);
  setWorld('eye_r',eyeR);
  if(!lidLD)setWorld('eyelid_ld',new THREE.Vector3(eyeL.x,eyeL.y-size.y*0.05,eyeL.z));
  if(!lidRD)setWorld('eyelid_rd',new THREE.Vector3(eyeR.x,eyeR.y-size.y*0.05,eyeR.z));

  const browIL=pick('brow_inner_l',['browInnerUp','browDownLeft'],(wx,wy)=>wx>center.x+size.x*0.02&&wx<eyeL.x&&wy>eyeL.y);
  const browIR=pick('brow_inner_r',['browInnerUp','browDownRight'],(wx,wy)=>wx<center.x-size.x*0.02&&wx>eyeR.x&&wy>eyeR.y);
  if(!browIL)setWorld('brow_inner_l',new THREE.Vector3(center.x+size.x*0.10,eyeL.y+size.y*0.16,eyeL.z));
  if(!browIR)setWorld('brow_inner_r',new THREE.Vector3(center.x-size.x*0.10,eyeR.y+size.y*0.16,eyeR.z));
  const browOL=pick('brow_outer_l',['browOuterUpLeft'],(wx,wy)=>sideL(wx)&&wy>eyeL.y);
  const browOR=pick('brow_outer_r',['browOuterUpRight'],(wx,wy)=>sideR(wx)&&wy>eyeR.y);
  if(!browOL)setWorld('brow_outer_l',new THREE.Vector3(eyeL.x+size.x*0.10,eyeL.y+size.y*0.17,eyeL.z-size.z*0.08));
  if(!browOR)setWorld('brow_outer_r',new THREE.Vector3(eyeR.x-size.x*0.10,eyeR.y+size.y*0.17,eyeR.z-size.z*0.08));

  const cheekL=pick('cheek_l',['cheekSquintLeft','cheekPuff'],sideL);
  const cheekR=pick('cheek_r',['cheekSquintRight','cheekPuff'],sideR);
  if(!cheekL)setWorld('cheek_l',new THREE.Vector3(eyeL.x+size.x*0.08,center.y-size.y*0.04,eyeL.z-size.z*0.04));
  if(!cheekR)setWorld('cheek_r',new THREE.Vector3(eyeR.x-size.x*0.08,center.y-size.y*0.04,eyeR.z-size.z*0.04));

  const ulL=pick('lip_ul',['mouthUpperUpLeft'],sideL);
  const ulR=pick('lip_ur',['mouthUpperUpRight'],sideR);
  const cornerL=pick('mouth_corner_l',['mouthSmileLeft','mouthStretchLeft'],sideL);
  const cornerR=pick('mouth_corner_r',['mouthSmileRight','mouthStretchRight'],sideR);
  const llL=pick('lip_ll',['mouthLowerDownLeft'],sideL);
  const llR=pick('lip_lr',['mouthLowerDownRight'],sideR);
  const pucker=pick('lip_pucker',['mouthPucker','mouthFunnel']);
  const mouthCenter=pucker??(cornerL&&cornerR?cornerL.clone().add(cornerR).multiplyScalar(0.5):
    new THREE.Vector3(center.x,face.min.y+size.y*0.26,face.max.z));
  if(!pucker)setWorld('lip_pucker',mouthCenter);
  if(!ulL)setWorld('lip_ul',new THREE.Vector3(mouthCenter.x+size.x*0.07,mouthCenter.y+size.y*0.035,mouthCenter.z));
  if(!ulR)setWorld('lip_ur',new THREE.Vector3(mouthCenter.x-size.x*0.07,mouthCenter.y+size.y*0.035,mouthCenter.z));
  setWorld('lip_um',ulL&&ulR?ulL.clone().add(ulR).multiplyScalar(0.5):new THREE.Vector3(mouthCenter.x,mouthCenter.y+size.y*0.04,mouthCenter.z+size.z*0.02));
  if(!cornerL)setWorld('mouth_corner_l',new THREE.Vector3(mouthCenter.x+size.x*0.14,mouthCenter.y,mouthCenter.z-size.z*0.03));
  if(!cornerR)setWorld('mouth_corner_r',new THREE.Vector3(mouthCenter.x-size.x*0.14,mouthCenter.y,mouthCenter.z-size.z*0.03));
  if(!llL)setWorld('lip_ll',new THREE.Vector3(mouthCenter.x+size.x*0.07,mouthCenter.y-size.y*0.035,mouthCenter.z));
  if(!llR)setWorld('lip_lr',new THREE.Vector3(mouthCenter.x-size.x*0.07,mouthCenter.y-size.y*0.035,mouthCenter.z));
  setWorld('lip_lm',llL&&llR?llL.clone().add(llR).multiplyScalar(0.5):new THREE.Vector3(mouthCenter.x,mouthCenter.y-size.y*0.04,mouthCenter.z+size.z*0.02));
  const tongue=pick('tongue',['tongueOut']);
  if(!tongue)setWorld('tongue',new THREE.Vector3(mouthCenter.x,mouthCenter.y-size.y*0.01,mouthCenter.z-size.z*0.06));

  const jawOpen=new THREE.Vector3(mouthCenter.x,face.min.y+size.y*0.04,mouthCenter.z-size.z*0.04);
  setWorld('jaw_open',jawOpen);
  setWorld('jaw_shift',new THREE.Vector3(center.x-size.x*0.18,face.min.y+size.y*0.12,mouthCenter.z-size.z*0.08));

  const neckBase=neckBone?neckBone.getWorldPosition(new THREE.Vector3()):
    new THREE.Vector3(center.x,face.min.y-size.y*0.18,center.z);
  const neckY=Math.min(face.min.y-size.y*0.10,neckBase.y+size.y*0.10);
  const neckZ=mouthCenter.z-size.z*0.18;
  setWorld('neck_yaw',new THREE.Vector3(center.x,neckY-size.y*0.04,neckZ),'neck');
  setWorld('neck_pitch',new THREE.Vector3(center.x-size.x*0.18,neckY,neckZ-size.z*0.05),'neck');
  setWorld('neck_roll',new THREE.Vector3(center.x+size.x*0.18,neckY,neckZ-size.z*0.05),'neck');
  return anchors;
}

export type GlbViewOptions={
  lighting?:LightingPreset;
  quality?:RenderQuality;
  realistic?:boolean;
  /** 可选预下载好的 GLB/VRM 二进制缓冲，用于在保持旧 3D 画面存活期间静默拉取后零卡顿切换。 */
  prefetchedBuffer?:ArrayBuffer;
  onProgress?:(loaded:number,total:number|null)=>void;
};

export async function createGlbView(
  canvas:HTMLCanvasElement,
  model:File|string,
  signal:AbortSignal=new AbortController().signal,
  initialPreset:CameraPreset='closeup',
  onPreset?:(preset:CameraPreset)=>void,
  monitor=false,
  options?:GlbViewOptions,
):Promise<FaceView>{
  const buffer=options?.prefetchedBuffer??await readGlbBuffer(model,signal,options?.onProgress);

  const loader=new GLTFLoader().setMeshoptDecoder(MeshoptDecoder);
  const gltf=await loader.parseAsync(buffer,'');
  signal.throwIfAborted();

  let renderer:THREE.WebGLRenderer|undefined,unbind:(()=>void)|undefined;
  const geometries=new Set<THREE.BufferGeometry>();
  const materials=new Set<THREE.Material>();
  const textures=new Set<THREE.Texture>();
  const root=gltf.scene;

  const dispose=()=>{
    unbind?.();
    mixer.stopAllAction();
    for(const t of textures)t.dispose();
    for(const m of materials)m.dispose();
    for(const g of geometries)g.dispose();
    renderer?.dispose();
  };

  const mixer=new THREE.AnimationMixer(root);
  try{
    let neckBone:THREE.Object3D|null=null;
    let headBone:THREE.Object3D|null=null;
    const eyeBones:{bone:THREE.Object3D;left:boolean;rest:THREE.Quaternion}[]=[];
    const morphMeshes:THREE.Mesh[]=[];
    // UniVRM 把形态名写在 primitive 的 extras 里，GLTFLoader 只认 mesh 的 extras，这里补上。
    const json=gltf.parser.json as {
      asset?:{extras?:{annieRig?:string}};
      meshes?:{extras?:{targetNames?:string[]};primitives:{extras?:{targetNames?:string[]}}[]}[];
      materials?:{name?:string;extensions?:{VRMC_materials_mtoon?:{transparentWithZWrite?:boolean}}}[];
      extensions?:{VRM?:{materialProperties?:{name?:string;floatProperties?:Record<string,number>}[]}};
    };
    // MToon 的“半透明但写深度”（脸、头发常用）：GLTFLoader 把半透明材质一律关掉深度写入，
    // 同一网格里的口腔会透过闭着的嘴唇露出来，这里按 VRM 的设置把深度写入补回来。
    const zWrite=(mat:THREE.Material)=>{
      const index=(gltf.parser.associations.get(mat) as {materials?:number}|undefined)?.materials;
      const def=index===undefined?undefined:json.materials?.[index];
      if(def?.extensions?.VRMC_materials_mtoon?.transparentWithZWrite)return true;
      const legacy=json.extensions?.VRM?.materialProperties?.find(prop=>prop.name===def?.name);
      return legacy?.floatProperties?._ZWrite===1;
    };
    const morphNames=new Set<string>();

    // VRM 0.x 朝向 -Z，转过来面对相机；头颈局部俯仰与歪头轴随之反向。
    const vrm=(gltf.parser.json as {extensions?:{VRM?:VrmRig}}).extensions?.VRM;
    const vrm0=String(vrm?.specVersion??'').startsWith('0');
    const bones=new Map<number,THREE.Object3D>();
    if(vrm0)root.rotation.y=Math.PI;
    root.traverse(obj=>{
      // 头颈骨骼：BlueMaid 的 neck/head、Mixamo 的 Neck/Head（可带 mixamorig 前缀）、VRoid 的 J_Bip_C_Neck/Head。
      if((obj as THREE.Bone).isBone){
        const node=gltf.parser.associations.get(obj)?.nodes;
        if(node!==undefined)bones.set(node,obj);
        if(!neckBone&&/(^|[_:])neck$/i.test(obj.name))neckBone=obj;
        if(!headBone&&/(^|[_:])head$/i.test(obj.name))headBone=obj;
        const eye=/^(?:J_Adj_([LR])_FaceEye|(?:mixamorig:)?(Left|Right)Eye|eye[_.]?([LR]))$/i.exec(obj.name);
        if(eye)eyeBones.push({bone:obj,left:/^l/i.test(eye[1]??eye[2]??eye[3]),rest:obj.quaternion.clone()});
      }
      if((obj as THREE.Mesh).isMesh){
        const mesh=obj as THREE.Mesh;
        const link=gltf.parser.associations.get(mesh) as {meshes?:number;primitives?:number}|undefined;
        const def=link?.meshes===undefined?undefined:json.meshes?.[link.meshes];
        const names=def?.extras?.targetNames??def?.primitives[link?.primitives??0]?.extras?.targetNames;
        if(names&&mesh.morphTargetInfluences?.length===names.length&&
          Object.keys(mesh.morphTargetDictionary??{}).every(key=>/^\d+$/.test(key))){
          mesh.morphTargetDictionary=Object.fromEntries(names.map((name,slot)=>[name,slot]));
        }
        mesh.frustumCulled=false;
        if(mesh.geometry)geometries.add(mesh.geometry);
        const mats=Array.isArray(mesh.material)?mesh.material:[mesh.material];
        for(const mat of mats){
          if(!mat)continue;
          materials.add(mat);
          if(mat.transparent&&zWrite(mat))mat.depthWrite=true;
          const anyMat=mat as THREE.MeshStandardMaterial&{map?:THREE.Texture|null};
          if(anyMat.map)textures.add(anyMat.map);
        }
        if(mesh.morphTargetDictionary&&mesh.morphTargetInfluences){
          morphMeshes.push(mesh);
          for(const name of Object.keys(mesh.morphTargetDictionary))morphNames.add(name);
        }
      }
    });

    const arkit=isArkitRig(morphNames);
    const lily=arkit&&json.asset?.extras?.annieRig==='lily-v2'?new Float32Array(ARKIT_COUNT):null;
    const sora=arkit&&json.asset?.extras?.annieRig==='sora05-v1'?new Float32Array(ARKIT_COUNT):null;
    const realistic=options?.realistic??(Boolean(sora||lily)||isRealisticModel(model));
    const visualProfile:ModelVisualProfile=sora?'sora':realistic?'photoreal':'stylized';
    const oralLight={value:1};
    const arkitTargets=arkit?morphMeshes.map(mesh=>Object.entries(mesh.morphTargetDictionary!)
      .map(([name,slot])=>[slot,arkitMorphIndex(name)] as const)
      .filter((pair):pair is readonly [number,number]=>pair[1]!==undefined)):[];
    // 没有 eyeLook 形态（VRoid 常见）时转眼球骨骼看向目标。
    const turnEyes=arkit&&eyeBones.length>0&&![...morphNames].some(name=>arkitMorphIndex(name)===ARKIT_INDEX.eyeLookOutLeft);
    const qTurn=new THREE.Quaternion(),qParent=new THREE.Quaternion(),qParentInv=new THREE.Quaternion();
    const posed={neck:new THREE.Quaternion(),head:new THREE.Quaternion(),saved:false};
    // 头颈和眼球都按世界坐标转（模型面朝 +Z、上为 +Y）：低头绕 +X、向她自己的左边转绕 +Y、
    // 向她左肩歪绕 -Z。VRM 0.x、Mixamo 等导出的骨骼局部轴向各不相同，这样方向不会反。
    const turnInWorld=(bone:THREE.Object3D,pitch:number,yaw:number,roll:number)=>{
      qTurn.setFromEuler(euler.set(pitch,yaw,-roll,'YXZ'));
      if(bone.parent)bone.parent.getWorldQuaternion(qParent);else qParent.identity();
      qParentInv.copy(qParent).invert();
      bone.quaternion.premultiply(qParentInv.multiply(qTurn).multiply(qParent));
    };
    const restNeck=neckBone?(neckBone as THREE.Object3D).quaternion.clone():null;
    const restHead=headBone?(headBone as THREE.Object3D).quaternion.clone():null;

    const scene=new THREE.Scene();
    scene.add(root);
    scene.updateMatrixWorld(true);

    // 有成套骨骼动画的模型仍由自身的动作控制胸肩，避免和 mixer 叠加。
    let motionRig=vrm0?vrm:undefined;
    if(lily||sora){
      // Lily 是 Epic 骨架，Sora 是 Godot Humanoid。只让胸肩随呼吸起伏。
      const names=new Map([['spine_05','upperChest'],['neck','neck'],['clavicle_l','leftShoulder'],['clavicle_r','rightShoulder']]);
      const humanBones=[...bones].flatMap(([node,obj])=>{
        const bone=sora?obj.name.charAt(0).toLowerCase()+obj.name.slice(1):names.get(obj.name);
        return bone?[{bone,node}]:[];
      });
      motionRig={humanoid:{humanBones}};
    }
    const secondary=motionRig&&!gltf.animations.length?createVrmMotion(motionRig,bones,!!sora):null;

    // Prepare stripped skeletal animations (all body bones + hands/hair; face morphs stay live-driven).
    const faceMorphNodeSet=new Set<string>(GLB_FACE_MORPH_NODES);
    if(arkit){for(const mesh of morphMeshes)faceMorphNodeSet.add(mesh.name);}
    const actions=new Map<string,THREE.AnimationAction>();
    const clipNames:string[]=[];
    for(const rawClip of gltf.animations){
      const clean=stripFaceMorphTracks(rawClip,faceMorphNodeSet);
      const act=mixer.clipAction(clean);
      actions.set(rawClip.name,act);
      clipNames.push(rawClip.name);
    }

    let currentClipName:string|null=null;
    let manualClipId:string|null=null;
    let oneShotEndAt=-Infinity;
    const playClip=(clipName:string,loop:boolean,fadeS=0.3)=>{
      const next=actions.get(clipName);
      if(!next)return false;
      if(currentClipName===clipName&&loop)return true;
      const prev=currentClipName?actions.get(currentClipName):undefined;
      next.reset();
      next.setLoop(loop?THREE.LoopRepeat:THREE.LoopOnce,loop?Infinity:1);
      next.clampWhenFinished=!loop;
      next.enabled=true;
      next.setEffectiveWeight(1);
      next.play();
      if(prev&&prev!==next)prev.crossFadeTo(next,fadeS,false);
      currentClipName=clipName;
      return true;
    };
    if(actions.has('Idle')){
      playClip('Idle',true,0);
      mixer.update(0);
    }

    // Frame camera from rest-pose mesh geometry bounds (immune to SkinnedMesh pose shift) & head/neck geometry.
    scene.updateMatrixWorld(true);
    const box=new THREE.Box3();
    for(const geo of geometries){
      if(!geo.boundingBox)geo.computeBoundingBox();
      if(geo.boundingBox)box.union(geo.boundingBox);
    }
    if(box.isEmpty())box.setFromObject(root);
    const neckWorld=new THREE.Vector3(0,box.min.y+(box.max.y-box.min.y)*0.8,0);
    const headWorld=new THREE.Vector3(0,box.min.y+(box.max.y-box.min.y)*0.85,0);
    if(neckBone)(neckBone as THREE.Object3D).getWorldPosition(neckWorld);
    if(headBone)(headBone as THREE.Object3D).getWorldPosition(headWorld);
    // ARKit 模型的头骨骼位置因模型而异；特写改按会被表情形态推动的顶点（即脸）取景。
    const bounds=arkit?faceBounds(morphMeshes):null;
    const face=bounds?.face??null;
    const faceSpan=face?face.max.y-face.min.y:0;
    const mouthGains=!lily&&!sora&&face&&faceSpan>0?arkitMouthGains(
      morphAmplitude(morphMeshes,ARKIT_INDEX.jawOpen)/faceSpan,
      Math.max(morphAmplitude(morphMeshes,ARKIT_INDEX.mouthFunnel),morphAmplitude(morphMeshes,ARKIT_INDEX.mouthPucker))/faceSpan,
    ):null;

    const unit=Math.max(0.04,Math.abs(headWorld.y-neckWorld.y)||((box.max.y-box.min.y)*0.05));
    const top=Math.max(box.max.y,headWorld.y+2.6*unit);
    const bottom=box.min.y;
    const totalHeight=Math.max(unit*4,top-bottom);
    const hasBody=totalHeight>unit*6;
    const faceHeight=face?face.max.y-face.min.y:0;
    // 动漫脸的表情形态只覆盖眼到下巴，特写再按带脸网格的头顶放宽，额头和头发不被切掉。
    const headTop=bounds&&bounds.top>face!.max.y?Math.min(bounds.top,face!.max.y+faceHeight*1.2):face?.max.y??0;
    const closeupHalf=face?Math.max(faceHeight*0.95,(headTop-face.min.y)*0.6)*(monitor?1.2:secondary?.jointCount?1.16:1):unit*(monitor?2.55:2.15);
    const closeupY=face?Math.max((face.min.y+face.max.y)/2+faceHeight*0.12,(face.min.y+headTop)/2):headWorld.y+0.55*unit;
    if(face)headWorld.set((face.min.x+face.max.x)/2,headWorld.y,(face.min.z+face.max.z)/2);
    const halfBottom=top-totalHeight*0.52;
    const halfHalf=(top-halfBottom)*0.55,halfY=(top+halfBottom)*0.5;
    const fullHalf=totalHeight*0.57,fullY=(top+bottom)*0.5;

    const camera=new THREE.PerspectiveCamera(26,1,Math.max(0.01,unit*0.3),Math.max(20,totalHeight*30));
    const rigCam=new FaceCamera({
      closeupHalf:sora?closeupHalf*0.81:closeupHalf,closeupY:sora?closeupY-faceHeight*0.18:closeupY,
      halfHalf,halfY,fullHalf,fullY,
      minHalf:unit*0.85,maxHalf:fullHalf*1.35,
      centerX:headWorld.x,centerZ:headWorld.z,hasBody,
    },initialPreset);
    const reduced=window.matchMedia?.('(prefers-reduced-motion: reduce)');
    unbind=bindCanvasCamera(canvas,rigCam,onPreset);

    let currentLighting:LightingPreset=options?.lighting??'studio';
    let currentQuality:RenderQuality=options?.quality??'balanced';
    const view=new THREE.WebGLRenderer({canvas,antialias:true,alpha:true});
    renderer=view;
    view.outputColorSpace=THREE.SRGBColorSpace;
    // 真人写实模型统一使用 Khronos NeutralToneMapping 保留肤色质感；二次元/MToon 保持原色。
    view.toneMapping=visualProfile==='sora'||visualProfile==='photoreal'
      ?THREE.NeutralToneMapping:THREE.NoToneMapping;
    view.setPixelRatio(Math.min(window.devicePixelRatio||1,qualityMeta(currentQuality).maxDpr));

    const lightRig=attachStudioLightRig(scene,view,visualProfile,currentLighting,currentQuality);
    lightRig.configureShadowTarget(headWorld,Math.max(unit*4.2,faceHeight*2.4||0.45));

    if(arkit||realistic){
      // 真人写实使用程序化人像影棚柔光箱 PMREM（自然眼神光与柔和脸颊过渡）；Sora 保留已验证的专属调校。
      const environment=visualProfile==='photoreal'||visualProfile==='sora'
        ?createPortraitEnvironment(view)
        :(()=>{
          const pmrem=new THREE.PMREMGenerator(view);
          const tex=pmrem.fromScene(new RoomEnvironment(),0.04).texture;
          pmrem.dispose();
          return tex;
        })();
      textures.add(environment);
      scene.environment=environment;
      if(sora){
        const catchlightUniform={value:lightRig.catchlightDir};
        for(const mat of materials){
          const standard=mat as THREE.MeshStandardMaterial;
          if(standard.isMeshStandardMaterial)shadeSora(standard,oralLight,catchlightUniform);
          if(standard.isMeshStandardMaterial&&/teeth|tongue|skin|head|body|eye|mouth/i.test(mat.name))standard.metalness=0;
        }
      }else if(visualProfile==='photoreal'){
        polishRealisticMaterials(materials);
      }else{
        for(const mat of materials){
          const standard=mat as THREE.MeshStandardMaterial;
          if(standard.isMeshStandardMaterial&&/teeth|tongue|skin|head|body|eye|mouth/i.test(mat.name))standard.metalness=0;
        }
      }
      if(visualProfile==='photoreal'||visualProfile==='sora'){
        root.traverse(obj=>{
          const mesh=obj as THREE.Mesh;
          if(!mesh.isMesh)return;
          const mats=Array.isArray(mesh.material)?mesh.material:[mesh.material];
          const fragile=mats.some(m=>m&&(m.transparent||/hair|lash|brow|fuzz|cornea|eye|card/i.test(m.name||'')));
          mesh.castShadow=!fragile;
          mesh.receiveShadow=!fragile;
        });
      }
      lightRig.apply(currentLighting,currentQuality);
    }

    const modelActions=buildGlbModelActions(clipNames,morphNames);
    const timedMorphs=new Map<string,number>();
    const toggledMorphs=new Set<string>();
    const toggleLevels=new Map<string,number>();
    let semanticMood:string|null=null;
    let semanticSounds:readonly string[]=[];
    let lastSpeakAt=-Infinity;

    const euler=new THREE.Euler(0,0,0,'YXZ');
    const anchorPoint=new THREE.Vector3();
    let lastUpdate=performance.now(),lastRender=performance.now();
    let width=0,height=0;
    let appliedShiftPx=Number.NaN;

    const applyCamera=(dt:number)=>{
      rigCam.step(dt,!!reduced?.matches);
      const eye=rigCam.eye(camera.fov,camera.aspect||1);
      camera.position.set(eye.x,eye.y,eye.z);
      camera.lookAt(rigCam.current.targetX,rigCam.current.targetY,rigCam.current.targetZ);
      if(width>0&&height>0){
        const shiftPx=rigCam.stageShift*width;
        if(Math.abs(shiftPx-appliedShiftPx)>=0.25||Number.isNaN(appliedShiftPx)){
          appliedShiftPx=shiftPx;
          if(Math.abs(shiftPx)<0.35)camera.clearViewOffset();
          else camera.setViewOffset(width,height,shiftPx,0,width,height);
        }
      }
    };
    applyCamera(0);

    let cachedAnchorMap:Partial<Record<AnchorSite,LocalAnchor>>|null=
      monitor&&arkit&&face?buildArkitAnchors(morphMeshes,face,headBone,neckBone):null;
    const resolveAnchorMap=():Partial<Record<AnchorSite,LocalAnchor>>=>{
      if(!cachedAnchorMap){
        cachedAnchorMap=arkit&&face?buildArkitAnchors(morphMeshes,face,headBone,neckBone):BLUEMAID_ANCHORS_LOCAL;
      }
      return cachedAnchorMap;
    };

    return {
      mapped:morphNames.size,
      hasBody,
      modelActions,
      setPreset(preset){rigCam.setPreset(preset);},
      setMacro(){rigCam.setMacro();},
      resetView(){rigCam.reset();},
      setLighting(preset){currentLighting=preset;lightRig.apply(preset,currentQuality);},
      setCustomLight(override:CustomLightOverride|null){lightRig.setCustom(override);},
      setStageShift(ratio:number,immediate?:boolean){rigCam.setStageShift(ratio,immediate);},
      setQuality(quality){
        currentQuality=quality;
        view.setPixelRatio(Math.min(window.devicePixelRatio||1,qualityMeta(quality).maxDpr));
        lightRig.apply(currentLighting,quality);
        if(width&&height)view.setSize(width,height,false);
      },
      projectAnchors(sites){
        const result:Partial<Record<AnchorSite,ProjectedAnchor>>={};
        if(!width||!height)return result;
        const anchorMap=resolveAnchorMap();
        scene.updateMatrixWorld(true);
        for(const site of sites){
          const def=anchorMap[site];
          if(!def)continue;
          const bone=def.bone==='neck'?neckBone:headBone;
          if(!bone)continue;
          anchorPoint.set(def.pos[0],def.pos[1],def.pos[2]).applyMatrix4((bone as THREE.Object3D).matrixWorld).project(camera);
          result[site]={
            x:(anchorPoint.x+1)*width/2,
            y:(1-anchorPoint.y)*height/2,
            depth:anchorPoint.z,
            visible:Math.abs(anchorPoint.z)<=1&&Math.abs(anchorPoint.x)<=1.15&&Math.abs(anchorPoint.y)<=1.15,
          };
        }
        return result;
      },
      triggerModelAction(id){
        const body=BODY_CLIP_BY_ID.get(id);
        if(body&&actions.has(body.clipName)){
          if(body.loop){
            if(manualClipId===id){
              manualClipId=null;
              if(actions.has('Idle'))playClip('Idle',true,0.35);
            }else{
              manualClipId=id;
              oneShotEndAt=-Infinity;
              playClip(body.clipName,true,0.28);
            }
          }else{
            manualClipId=id;
            const dur=actions.get(body.clipName)!.getClip().duration;
            oneShotEndAt=performance.now()/1000+dur;
            playClip(body.clipName,false,0.22);
          }
          return true;
        }
        const morphAct=MORPH_ACTION_BY_ID.get(id);
        if(morphAct){
          if(morphAct.toggle){
            if(toggledMorphs.has(id))toggledMorphs.delete(id);
            else toggledMorphs.add(id);
            if(!toggleLevels.has(id))toggleLevels.set(id,0);
          }else{
            timedMorphs.set(id,performance.now()/1000);
          }
          return true;
        }
        return false;
      },
      clearModelActions(){
        manualClipId=null;
        oneShotEndAt=-Infinity;
        timedMorphs.clear();
        toggledMorphs.clear();
        if(actions.has('Idle'))playClip('Idle',true,0.35);
      },
      activeModelActions(){
        const nowSec=performance.now()/1000;
        const active:string[]=[];
        if(manualClipId)active.push(manualClipId);
        for(const id of toggledMorphs)active.push(id);
        for(const [id,start] of timedMorphs){
          if(nowSec-start<=TIMED_DURATION)active.push(id);
        }
        return active;
      },
      setSemanticMood(emotion,sounds){
        semanticMood=emotion;
        semanticSounds=sounds??[];
      },
      update(weights,pose,expressionGain,breath=0,speaking=false,lipCue){
        const nowMs=performance.now();
        const elapsed=Math.max(0,(nowMs-lastUpdate)/1000);
        const dt=Math.min(0.1,elapsed);
        lastUpdate=nowMs;
        const nowSec=nowMs/1000;

        // Manage one-shot body completion & gentle Idle <-> Talk auto switching when no manual body clip is pinned.
        if(manualClipId&&oneShotEndAt>-Infinity&&nowSec>=oneShotEndAt){
          manualClipId=null;
          oneShotEndAt=-Infinity;
          if(actions.has('Idle'))playClip('Idle',true,0.38);
        }
        const jawOpen=weights[ARKIT_INDEX.jawOpen]??0;
        if(jawOpen>0.09)lastSpeakAt=nowSec;
        if(!manualClipId&&!monitor){
          if(nowSec-lastSpeakAt<0.55&&actions.has('Talk'))playClip('Talk',true,0.35);
          else if(nowSec-lastSpeakAt>=0.65&&actions.has('Idle'))playClip('Idle',true,0.45);
        }
        // 动画里不变的轨道（如待机时的脖子）mixer 不会每帧重写，先放回上一帧叠加头动之前的姿态，否则会越转越多。
        if(posed.saved){
          (neckBone as THREE.Object3D|null)?.quaternion.copy(posed.neck);
          (headBone as THREE.Object3D|null)?.quaternion.copy(posed.head);
        }
        mixer.update(reduced?.matches?dt*0.35:dt);

        // Additively compose live head/neck tracking over the skeletal animation (30% neck, 70% head).
        // 没有骨骼动画在播时先回到原姿态，否则每帧乘上去会越转越多。
        if(!currentClipName){
          if(restNeck)(neckBone as THREE.Object3D|null)?.quaternion.copy(restNeck);
          if(restHead)(headBone as THREE.Object3D|null)?.quaternion.copy(restHead);
        }
        const pitch=THREE.MathUtils.clamp(pose.pitch,-0.33,0.33);
        const yaw=THREE.MathUtils.clamp(pose.yaw,-0.55,0.55);
        const roll=THREE.MathUtils.clamp(pose.roll,-0.3,0.3);
        posed.neck.copy((neckBone as THREE.Object3D|null)?.quaternion??posed.neck);
        posed.head.copy((headBone as THREE.Object3D|null)?.quaternion??posed.head);
        posed.saved=true;
        if(neckBone)turnInWorld(neckBone,pitch*0.3,yaw*0.3,roll*0.3);
        if(headBone)turnInWorld(headBone,pitch*0.7,yaw*0.7,roll*0.7);

        secondary?.step(elapsed,breath,!!reduced?.matches);

        if(turnEyes){
          const w=(i:number)=>weights[i]??0;
          const up=(w(ARKIT_INDEX.eyeLookUpLeft)+w(ARKIT_INDEX.eyeLookUpRight)-w(ARKIT_INDEX.eyeLookDownLeft)-w(ARKIT_INDEX.eyeLookDownRight))/2;
          const xL=w(ARKIT_INDEX.eyeLookOutLeft)-w(ARKIT_INDEX.eyeLookInLeft);
          const xR=w(ARKIT_INDEX.eyeLookInRight)-w(ARKIT_INDEX.eyeLookOutRight);
          for(const eye of eyeBones){
            eye.bone.quaternion.copy(eye.rest);
            turnInWorld(eye.bone,THREE.MathUtils.clamp(-0.4*up,-0.35,0.35),THREE.MathUtils.clamp(0.5*(eye.left?xL:xR),-0.45,0.45),0);
          }
        }
        if(arkit){
          const rendered=lily?projectLilyFace(weights,speaking,lily):sora?projectSoraFace(weights,speaking,sora,lipCue):weights;
          if(sora){
            const pucker=sora[ARKIT_INDEX.mouthPucker]+sora[ARKIT_INDEX.mouthFunnel];
            oralLight.value=1-0.92*THREE.MathUtils.smoothstep(pucker,0.15,0.86);
          }
          // ARKit 模型：52 个通道同名直写，头、眼、牙、舌、眉、睫毛各个网格一起动。
          morphMeshes.forEach((mesh,i)=>{
            const infl=mesh.morphTargetInfluences!;
            for(const [slot,channel] of arkitTargets[i]){
              infl[slot]=Math.min(1.25,Math.max(0,(rendered[channel]??0)*(mouthGains?.[channel]??1)));
            }
          });
          return;
        }
        // Write live ARKit 52 -> BlueMaid facial morphs + manual model morph buttons.
        const projected=projectGlbFaceMorphs(weights,semanticMood,semanticSounds);
        const extra:Record<string,number>={};
        for(const [id,start] of [...timedMorphs.entries()]){
          const elapsed=nowSec-start;
          if(elapsed>TIMED_DURATION){timedMorphs.delete(id);continue;}
          const act=MORPH_ACTION_BY_ID.get(id);
          const k=envelope(elapsed,TIMED_ATTACK,TIMED_HOLD,TIMED_RELEASE)*Math.min(1.4,expressionGain??1);
          if(act)for(const m of act.morphs)extra[m]=Math.max(extra[m]??0,Math.min(1,k));
        }
        const alpha=1-Math.exp(-dt/0.12);
        for(const [id,level] of [...toggleLevels.entries()]){
          const target=toggledMorphs.has(id)?1:0;
          const next=Math.abs(target-level)<1e-3?target:level+(target-level)*alpha;
          if(next===0&&target===0){toggleLevels.delete(id);continue;}
          toggleLevels.set(id,next);
          const act=MORPH_ACTION_BY_ID.get(id);
          if(act)for(const m of act.morphs)extra[m]=Math.max(extra[m]??0,next);
        }

        const faceValues:Record<string,number>={
          ...projected,
          happy:Math.max(projected.happy,extra.happy??0),
          smile:Math.max(projected.smile,extra.smile??0),
        };
        for(const mesh of morphMeshes){
          const dict=mesh.morphTargetDictionary!;
          const infl=mesh.morphTargetInfluences!;
          if(GLB_FACE_MORPH_NODES.has(mesh.name)){
            for(const [name,idx] of Object.entries(dict)){
              infl[idx]=faceValues[name]??0;
            }
          }else if(extra.foldPalm!==undefined&&dict.foldPalm!==undefined){
            infl[dict.foldPalm]=Math.max(infl[dict.foldPalm],extra.foldPalm);
          }
        }
      },
      render(){
        const now=performance.now(),dt=(now-lastRender)/1000;lastRender=now;
        lightRig.step(dt,!!reduced?.matches);
        applyCamera(dt);
        view.render(scene,camera);
      },
      resize(w,h){
        const x=Math.max(1,Math.round(w)),y=Math.max(1,Math.round(h));
        if(width===x&&height===y)return;
        width=x;height=y;
        appliedShiftPx=Number.NaN;
        camera.aspect=x/y;
        camera.updateProjectionMatrix();
        applyCamera(0);
        view.setSize(x,y,false);
        view.render(scene,camera);
      },
      dispose,
    };
  }catch(error){dispose();throw error;}
}
