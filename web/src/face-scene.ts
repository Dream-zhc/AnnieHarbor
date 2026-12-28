// 表情预览的 3D 白模：three.js 官方 facecap.glb（52 个 ARKit 表情基，见 public/models/facecap-LICENSE.md），
// 去掉皮肤贴图换成哑光白；眼珠按 eyeLook 转、画上虹膜，头部按动作层的姿态转。
import * as THREE from 'three';
import {GLTFLoader} from 'three/examples/jsm/loaders/GLTFLoader.js';
import {MeshoptDecoder} from 'three/examples/jsm/libs/meshopt_decoder.module.js';
import {ARKIT_COUNT,ARKIT_INDEX,ARKIT_NAMES,type ArkitName,type LipCue} from './face-frames';
import {bindCanvasCamera,type CameraPreset,FaceCamera} from './face-camera';
import type {ModelMorphAction} from './face-mmd-rig';
import type {HeadPose} from './face-rig';
import {SURFACE_ANCHORS,type AnchorSite} from './actuator-protocol';
import {
  attachStudioLightRig,
  qualityMeta,
  type CustomLightOverride,
  type LightingPreset,
  type RenderQuality,
} from './face-lighting';

export type ProjectedAnchor={x:number;y:number;visible:boolean;depth:number};

export const FACE_MODEL_URL='/models/facecap.glb';
const EYE_YAW=0.45,EYE_PITCH=0.32;

export type FaceView={
  update(weights:ArrayLike<number>,head:HeadPose,expressionGain?:number,breath?:number,speaking?:boolean,lipCue?:LipCue):void;
  render():void;
  resize(width:number,height:number):void;
  dispose():void;
  readonly mapped:number;
  readonly hasBody?:boolean;
  readonly modelActions?:readonly ModelMorphAction[];
  setPreset?(preset:CameraPreset):void;
  setMacro?():void;
  resetView?():void;
  triggerModelAction?(id:string):boolean;
  clearModelActions?():void;
  activeModelActions?():string[];
  setSemanticMood?(emotion:string|null,sounds?:readonly string[],now?:number):void;
  setLighting?(preset:LightingPreset):void;
  setCustomLight?(override:CustomLightOverride|null):void;
  setStageShift?(ratio:number,immediate?:boolean):void;
  setQuality?(quality:RenderQuality):void;
  projectAnchors?(sites:readonly AnchorSite[]):Partial<Record<AnchorSite,ProjectedAnchor>>;
};

/** facecap names the sides with _L/_R; jawLeft/mouthLeft are directions and keep their names. */
export function morphIndexMap(dictionary:Record<string,number>){
  return ARKIT_NAMES.map(name=>dictionary[name]??
    dictionary[name.replace(/Left$/,'_L').replace(/Right$/,'_R')]??-1);
}

/** A rotation given in the model's rest (world) axes, as a local quaternion of `node`. */
function restFrameRotator(node:THREE.Object3D){
  const rest=node.quaternion.clone();
  const parent=node.parent?node.parent.getWorldQuaternion(new THREE.Quaternion()):new THREE.Quaternion();
  const inverse=parent.clone().invert(),turn=new THREE.Quaternion(),euler=new THREE.Euler(0,0,0,'YXZ');
  return (pitch:number,yaw:number,roll:number)=>{
    turn.setFromEuler(euler.set(pitch,yaw,roll));
    node.quaternion.copy(inverse).multiply(turn).multiply(parent).multiply(rest);
  };
}

/** Iris and pupil discs on the front of each eye: the white model has no eye texture. */
function addIris(eye:THREE.Mesh,iris:THREE.Material,pupil:THREE.Material){
  const position=eye.geometry.getAttribute('position');
  eye.geometry.computeBoundingBox();
  const bounds=eye.geometry.boundingBox!,center=bounds.getCenter(new THREE.Vector3());
  const radius=bounds.getSize(new THREE.Vector3()).length()/(2*Math.sqrt(3));
  // The face looks along +Z in the model's rest pose; the cornea is the most forward point.
  const axis=new THREE.Vector3(0,0,1).transformDirection(eye.matrixWorld.clone().invert());
  const point=new THREE.Vector3(),apex=new THREE.Vector3();
  let front=-Infinity;
  for(let i=0;i<position.count;i++){
    const reach=point.fromBufferAttribute(position,i).sub(center).dot(axis);
    if(reach>front){front=reach;apex.copy(point).add(center);}
  }
  const facing=new THREE.Quaternion().setFromUnitVectors(new THREE.Vector3(0,0,1),axis);
  for(const [size,material,lift] of [[0.34,iris,0.01],[0.14,pupil,0.018]] as const){
    const disc=new THREE.Mesh(new THREE.CircleGeometry(radius*size,40),material);
    disc.position.copy(center).addScaledVector(axis,front+radius*lift);
    disc.quaternion.copy(facing);
    eye.add(disc);
  }
}

/** Finds the weighted centroid of the top-displaced vertices of an ARKit morph target in world space, then maps to headMesh local space. */
function morphLandmarkWorld(
  headMesh:THREE.Mesh,
  dictionary:Record<string,number>,
  names:readonly string[],
  filter?:(wx:number,wy:number,wz:number)=>boolean,
):THREE.Vector3|null{
  const geometry=headMesh.geometry;
  const base=geometry.getAttribute('position');
  const morphs=geometry.morphAttributes.position;
  if(!base||!morphs)return null;
  let attr:THREE.BufferAttribute|THREE.InterleavedBufferAttribute|null=null;
  for(const name of names){
    const idx=dictionary[name]??dictionary[name.replace(/Left$/,'_L').replace(/Right$/,'_R')];
    if(idx!=null&&morphs[idx]){attr=morphs[idx];break;}
  }
  if(!attr)return null;
  const count=base.count;
  const mags=new Float32Array(count);
  const v=new THREE.Vector3();
  const mat=headMesh.matrixWorld;
  let maxMag=0;
  for(let i=0;i<count;i++){
    v.fromBufferAttribute(base,i).applyMatrix4(mat);
    if(filter&&!filter(v.x,v.y,v.z))continue;
    const dx=attr.getX(i),dy=attr.getY(i),dz=attr.getZ(i);
    const m=Math.hypot(dx,dy,dz);
    mags[i]=m;
    if(m>maxMag)maxMag=m;
  }
  if(maxMag<1e-5)return null;
  const threshold=maxMag*0.65;
  let sx=0,sy=0,sz=0,sw=0;
  for(let i=0;i<count;i++){
    const m=mags[i];
    if(m<threshold)continue;
    v.fromBufferAttribute(base,i).applyMatrix4(mat);
    const w=m*m;
    sx+=v.x*w;sy+=v.y*w;sz+=v.z*w;sw+=w;
  }
  return sw>0?new THREE.Vector3(sx/sw,sy/sw,sz/sw):null;
}

export async function createFaceView(
  canvas:HTMLCanvasElement,
  url=FACE_MODEL_URL,
  onPreset?:(preset:CameraPreset)=>void,
  options?:{framingScale?:number;verticalBias?:number;lighting?:LightingPreset;quality?:RenderQuality},
):Promise<FaceView>{
  let currentQuality:RenderQuality=options?.quality??'balanced';
  let currentLighting:LightingPreset=options?.lighting??'studio';
  const renderer=new THREE.WebGLRenderer({canvas,antialias:true,alpha:true});
  renderer.setPixelRatio(Math.min(window.devicePixelRatio||1,qualityMeta(currentQuality).maxDpr));
  const drawn={width:0,height:0};
  renderer.outputColorSpace=THREE.SRGBColorSpace;
  renderer.toneMapping=THREE.ACESFilmicToneMapping;
  const scene=new THREE.Scene();
  const camera=new THREE.PerspectiveCamera(24,1,0.01,100);
  const lightRig=attachStudioLightRig(scene,renderer,'white',currentLighting,currentQuality);

  const loader=new GLTFLoader().setMeshoptDecoder(MeshoptDecoder);
  // The skin texture is KTX2 (it needs a Basis transcoder); a white model does not use it.
  loader.register(()=>({name:'KHR_texture_basisu',loadTexture:()=>Promise.resolve(null)}) as never);
  let gltf;
  try{gltf=await loader.loadAsync(url);}
  catch(error){renderer.dispose();throw error;}
  const root=gltf.scene;
  const materials={
    skin:new THREE.MeshStandardMaterial({color:0xf1efec,roughness:0.6,metalness:0}),
    teeth:new THREE.MeshStandardMaterial({color:0xc9c3ba,roughness:0.45,metalness:0}),  // a shade darker: the open mouth reads
    // The eye nodes are mirrored, which flips their winding: draw both sides.
    sclera:new THREE.MeshStandardMaterial({color:0xfbfbfb,roughness:0.25,metalness:0,side:THREE.DoubleSide}),
    iris:new THREE.MeshStandardMaterial({color:0x6b7686,roughness:0.4,metalness:0,side:THREE.DoubleSide}),
    pupil:new THREE.MeshStandardMaterial({color:0x111214,roughness:0.3,metalness:0,side:THREE.DoubleSide}),
  };
  let head:THREE.Mesh|null=null;
  const eyes:THREE.Mesh[]=[];
  root.traverse(object=>{
    const mesh=object as THREE.Mesh;
    if(!mesh.isMesh)return;
    const name=(mesh.parent?.name??'')+'/'+mesh.name;
    if(mesh.morphTargetDictionary&&'jawOpen' in mesh.morphTargetDictionary){head=mesh;mesh.material=materials.skin;}
    else if(/eye/i.test(name)){mesh.material=materials.sclera;eyes.push(mesh);}
    else mesh.material=/teeth/i.test(name)?materials.teeth:materials.skin;
  });
  if(!head)throw Error('模型里没有带 52 个表情基的头部网格');
  const headMesh=head as THREE.Mesh;
  scene.add(root);
  root.updateMatrixWorld(true);
  for(const eye of eyes)addIris(eye,materials.iris,materials.pupil);

  const box=new THREE.Box3().setFromObject(headMesh);
  const center=box.getCenter(new THREE.Vector3()),size=box.getSize(new THREE.Vector3());
  headMesh.castShadow=true;headMesh.receiveShadow=true;
  lightRig.configureShadowTarget(center,Math.max(size.x,size.y,size.z)*0.8);
  const framingScale=options?.framingScale??1;
  const verticalBias=options?.verticalBias??-0.04;
  const closeupHalf=size.y*0.54*framingScale,closeupY=center.y+size.y*verticalBias;
  const rigCam=new FaceCamera({
    closeupHalf,closeupY,halfHalf:closeupHalf,halfY:closeupY,fullHalf:closeupHalf,fullY:closeupY,
    minHalf:size.y*0.22,maxHalf:size.y*1.35,centerX:center.x,centerZ:center.z,hasBody:false,
  });
  const reduced=window.matchMedia?.('(prefers-reduced-motion: reduce)').matches??false;
  const unbind=bindCanvasCamera(canvas,rigCam,onPreset);
  let lastRender=performance.now();
  let appliedShiftPx=Number.NaN;
  const applyCamera=(dt:number)=>{
    rigCam.step(dt,reduced);
    const eye=rigCam.eye(camera.fov,camera.aspect||1);
    camera.position.set(eye.x,eye.y,eye.z);
    camera.lookAt(rigCam.current.targetX,rigCam.current.targetY,rigCam.current.targetZ);
    if(drawn.width>0&&drawn.height>0){
      const shiftPx=rigCam.stageShift*drawn.width;
      if(Math.abs(shiftPx-appliedShiftPx)>=0.25||Number.isNaN(appliedShiftPx)){
        appliedShiftPx=shiftPx;
        if(Math.abs(shiftPx)<0.35)camera.clearViewOffset();
        else camera.setViewOffset(drawn.width,drawn.height,shiftPx,0,drawn.width,drawn.height);
      }
    }
  };
  applyCamera(0);

  // The head pivot carries the eyes, head and teeth; eye turns are in the head's rest axes.
  const pivot=headMesh.parent?.parent??headMesh.parent??headMesh;
  const turnHead=restFrameRotator(pivot);
  const eyeTurns=eyes.map(eye=>{
    const group=eye.parent?.parent??eye.parent??eye;
    return {left:/left/i.test(group.name+(eye.parent?.name??'')),turn:restFrameRotator(group)};
  });
  const indices=morphIndexMap(headMesh.morphTargetDictionary!);
  const influences=headMesh.morphTargetInfluences!;
  // Compute exact anatomical 3D skin-surface landmarks from headMesh vertices, morph deltas & eye meshes.
  const invHeadWorld=headMesh.matrixWorld.clone().invert();
  const anchorLocal=new Map<AnchorSite,THREE.Vector3>();
  const worldTmp=new THREE.Vector3();
  const setFromWorld=(site:AnchorSite,w:THREE.Vector3)=>anchorLocal.set(site,w.clone().applyMatrix4(invHeadWorld));
  for(const [site,meta] of Object.entries(SURFACE_ANCHORS) as Array<[Exclude<AnchorSite,'custom'>,(typeof SURFACE_ANCHORS)[Exclude<AnchorSite,'custom'>]]>){
    worldTmp.set(center.x+meta.local[0]*size.x,center.y+meta.local[1]*size.y,center.z+meta.local[2]*size.z);
    setFromWorld(site,worldTmp);
  }
  const dict=headMesh.morphTargetDictionary!;
  const basePos=headMesh.geometry.getAttribute('position');
  // Find exact eye front centers in world space (larger world X = robot left / screen right, smaller = robot right / screen left)
  const eyeWorlds:THREE.Vector3[]=[];
  for(const eye of eyes){
    eye.updateWorldMatrix(true,false);
    const eb=new THREE.Box3().setFromObject(eye);
    const ew=eb.getCenter(new THREE.Vector3());
    ew.z=eb.max.z;
    eyeWorlds.push(ew);
  }
  eyeWorlds.sort((a,b)=>a.x-b.x);
  let eyeRW:THREE.Vector3|null=null,eyeLW:THREE.Vector3|null=null;
  if(eyeWorlds.length>=2){
    eyeRW=eyeWorlds[0];
    eyeLW=eyeWorlds[eyeWorlds.length-1];
    setFromWorld('eye_r',eyeRW);
    setFromWorld('eye_l',eyeLW);
  }
  // Morph-derived facial skin landmarks in world space (guarantees bilateral symmetry regardless of mesh local axis orientation)
  const pickW=(site:AnchorSite,names:readonly string[],filter?:(wx:number,wy:number,wz:number)=>boolean)=>{
    const pt=morphLandmarkWorld(headMesh,dict,names,filter);
    if(pt)setFromWorld(site,pt);
    return pt;
  };
  const eyeLY=eyeLW?.y??center.y,eyeRY=eyeRW?.y??center.y;
  const sideL=(wx:number)=>wx>center.x+size.x*0.01;
  const sideR=(wx:number)=>wx<center.x-size.x*0.01;
  pickW('brow_inner_l',['browInnerUp','browDownLeft'],(wx,wy)=>wx>center.x+size.x*0.02&&wx<center.x+size.x*0.24&&wy>eyeLY);
  pickW('brow_inner_r',['browInnerUp','browDownRight'],(wx,wy)=>wx<center.x-size.x*0.02&&wx>center.x-size.x*0.24&&wy>eyeRY);
  pickW('brow_outer_l',['browOuterUpLeft'],(wx,wy)=>sideL(wx)&&wy>eyeLY);
  pickW('brow_outer_r',['browOuterUpRight'],(wx,wy)=>sideR(wx)&&wy>eyeRY);
  pickW('eyelid_lu',['eyeBlinkLeft','eyeWideLeft'],(wx,wy)=>sideL(wx)&&wy>=eyeLY-size.y*0.01);
  pickW('eyelid_ru',['eyeBlinkRight','eyeWideRight'],(wx,wy)=>sideR(wx)&&wy>=eyeRY-size.y*0.01);
  pickW('eyelid_ld',['eyeSquintLeft'],(wx,wy)=>sideL(wx)&&wy<eyeLY);
  pickW('eyelid_rd',['eyeSquintRight'],(wx,wy)=>sideR(wx)&&wy<eyeRY);
  pickW('cheek_l',['cheekSquintLeft','cheekPuff'],sideL);
  pickW('cheek_r',['cheekSquintRight','cheekPuff'],sideR);
  const ulL=pickW('lip_ul',['mouthUpperUpLeft'],sideL);
  const ulR=pickW('lip_ur',['mouthUpperUpRight'],sideR);
  if(ulL&&ulR)setFromWorld('lip_um',ulL.clone().add(ulR).multiplyScalar(0.5));
  pickW('mouth_corner_l',['mouthSmileLeft','mouthStretchLeft'],sideL);
  pickW('mouth_corner_r',['mouthSmileRight','mouthStretchRight'],sideR);
  const llL=pickW('lip_ll',['mouthLowerDownLeft'],sideL);
  const llR=pickW('lip_lr',['mouthLowerDownRight'],sideR);
  if(llL&&llR)setFromWorld('lip_lm',llL.clone().add(llR).multiplyScalar(0.5));
  pickW('lip_pucker',['mouthPucker','mouthFunnel']);
  // Exact chin bottom vertex in headMesh space + jawline side + sub-chin neck collar anchors
  let chinWorld=new THREE.Vector3(center.x,box.min.y+size.y*0.04,center.z+size.z*0.32);
  if(basePos){
    let minY=Infinity;
    const vTmp=new THREE.Vector3();
    for(let i=0;i<basePos.count;i++){
      vTmp.fromBufferAttribute(basePos,i).applyMatrix4(headMesh.matrixWorld);
      if(Math.abs(vTmp.x-center.x)<size.x*0.08&&vTmp.z>center.z&&vTmp.y<minY){
        minY=vTmp.y;chinWorld.copy(vTmp);
      }
    }
  }
  setFromWorld('jaw_open',new THREE.Vector3(chinWorld.x,chinWorld.y+size.y*0.025,chinWorld.z));
  setFromWorld('jaw_shift',new THREE.Vector3(center.x-size.x*0.18,chinWorld.y+size.y*0.06,chinWorld.z-size.z*0.04));
  // Neck 3-DOF anchors sit neatly along the visible collar arc right beneath the chin
  setFromWorld('neck_pitch',new THREE.Vector3(center.x-size.x*0.16,chinWorld.y-size.y*0.055,chinWorld.z-size.z*0.08));
  setFromWorld('neck_yaw',new THREE.Vector3(center.x,chinWorld.y-size.y*0.075,chinWorld.z-size.z*0.10));
  setFromWorld('neck_roll',new THREE.Vector3(center.x+size.x*0.16,chinWorld.y-size.y*0.055,chinWorld.z-size.z*0.08));
  const projVec=new THREE.Vector3();

  return {
    mapped:indices.filter(index=>index>=0).length,
    hasBody:false,
    setPreset(preset){rigCam.setPreset(preset);},
    setMacro(){rigCam.setMacro();},
    resetView(){rigCam.reset();},
    setLighting(preset){currentLighting=preset;lightRig.apply(preset,currentQuality);},
    setCustomLight(override){lightRig.setCustom(override);},
    setStageShift(ratio,immediate){rigCam.setStageShift(ratio,immediate);},
    setQuality(quality){
      currentQuality=quality;
      renderer.setPixelRatio(Math.min(window.devicePixelRatio||1,qualityMeta(quality).maxDpr));
      lightRig.apply(currentLighting,quality);
      if(drawn.width&&drawn.height)renderer.setSize(drawn.width,drawn.height,false);
    },
    projectAnchors(sites){
      const out:Partial<Record<AnchorSite,ProjectedAnchor>>={};
      if(!drawn.width||!drawn.height)return out;
      headMesh.updateWorldMatrix(true,false);
      camera.updateMatrixWorld();
      for(const site of sites){
        if(site==='custom')continue;
        const local=anchorLocal.get(site);
        if(!local)continue;
        projVec.copy(local).applyMatrix4(headMesh.matrixWorld).project(camera);
        const visible=projVec.z>=-1&&projVec.z<=1&&projVec.x>=-1.15&&projVec.x<=1.15&&projVec.y>=-1.15&&projVec.y<=1.15;
        out[site]={
          x:(projVec.x*0.5+0.5)*drawn.width,
          y:(-projVec.y*0.5+0.5)*drawn.height,
          visible,
          depth:projVec.z,
        };
      }
      return out;
    },
    update(weights,pose){
      for(let i=0;i<ARKIT_COUNT;i++)if(indices[i]>=0)influences[indices[i]]=weights[i];
      const w=(name:ArkitName)=>weights[ARKIT_INDEX[name]];
      for(const eye of eyeTurns){
        const yaw=eye.left?w('eyeLookOutLeft')-w('eyeLookInLeft'):w('eyeLookInRight')-w('eyeLookOutRight');
        const pitch=eye.left?w('eyeLookDownLeft')-w('eyeLookUpLeft'):w('eyeLookDownRight')-w('eyeLookUpRight');
        eye.turn(pitch*EYE_PITCH,yaw*EYE_YAW,0);
      }
      turnHead(pose.pitch,pose.yaw,-pose.roll);
    },
    render(){
      const now=performance.now(),dt=(now-lastRender)/1000;lastRender=now;
      lightRig.step(dt,reduced);
      applyCamera(dt);
      renderer.render(scene,camera);
    },
    resize(width,height){
      // setSize clears the canvas even at the same size; only redraw-and-resize on a real change
      const w=Math.round(width),h=Math.round(height);
      if(w===drawn.width&&h===drawn.height)return;
      drawn.width=w;drawn.height=h;
      appliedShiftPx=Number.NaN;
      renderer.setSize(w,h,false);camera.aspect=w/Math.max(1,h);camera.updateProjectionMatrix();
      applyCamera(0);
      renderer.render(scene,camera);
    },
    dispose(){
      unbind();
      root.traverse(object=>{const mesh=object as THREE.Mesh;if(mesh.isMesh)mesh.geometry.dispose();});
      for(const material of Object.values(materials))material.dispose();
      renderer.dispose();
    },
  };
}
