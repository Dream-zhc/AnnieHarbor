// 本地 MMD 预览与白模共用播放游标、动作层和渲染循环，按当前音频采样点直接更新形态。
import * as THREE from 'three';
import {applyShapes,findTexture,type PmxData} from './face-mmd-data.ts';
import {availableModelActions,hasGazeMorphs,MMD_PACK_MORPHS,ModelMorphController,mouthProfile,
  writeMmdMorphs} from './face-mmd-rig.ts';
import {ARKIT_INDEX} from './face-frames.ts';
import {bindCanvasCamera,type CameraPreset,FaceCamera} from './face-camera.ts';
import type {FaceView,ProjectedAnchor} from './face-scene';
import type {AnchorSite} from './actuator-protocol';
import {annaAnchorVertices} from './anna-anchors';
import {isRealisticModel,localFile} from './local-avatar';
import {
  attachStudioLightRig,
  qualityMeta,
  type CustomLightOverride,
  type LightingPreset,
  type RenderQuality,
} from './face-lighting';

async function readModel(model:File,signal:AbortSignal):Promise<PmxData>{
  signal.throwIfAborted();
  if(model.size>64*1024*1024)throw Error('请选择小于 64 MB 的 PMX 文件');
  const worker=new Worker(new URL('./face-mmd-worker.ts',import.meta.url),{type:'module'});
  let abort:(()=>void)|undefined,timer:number|undefined;
  try{
    return await new Promise<PmxData>((resolve,reject)=>{
      abort=()=>reject(signal.reason);
      signal.addEventListener('abort',abort,{once:true});
      timer=window.setTimeout(()=>reject(Error('PMX 解析超时，请检查模型文件')),15000);
      worker.onmessage=({data})=>data.packed?resolve(data.packed):reject(Error('PMX 解析失败：'+data.error));
      worker.onerror=()=>reject(Error('无法加载 PMX 解析器，请刷新后重试'));
      worker.postMessage({model,enabled:MMD_PACK_MORPHS});
    });
  }finally{
    worker.terminate();
    window.clearTimeout(timer);
    if(abort)signal.removeEventListener('abort',abort);
  }
}

async function textureFromFile(file:File){
  // These textures are mostly 2048². A 1024² mip chain is enough for a 400 px portrait.
  let image:ImageBitmap;
  try{
    image=await createImageBitmap(file,{resizeWidth:1024,resizeQuality:'high',premultiplyAlpha:'none',colorSpaceConversion:'none'});
  }catch{throw Error('贴图读取失败：'+file.name+'，请重新选择模型文件夹');}
  const map=new THREE.Texture(image);
  map.flipY=false;
  map.colorSpace=THREE.SRGBColorSpace;
  map.wrapS=map.wrapT=THREE.RepeatWrapping;
  map.needsUpdate=true;
  map.addEventListener('dispose',()=>image.close());
  return map;
}

export async function createMmdView(canvas:HTMLCanvasElement,files:readonly File[],model:File|string,
  signal:AbortSignal=new AbortController().signal,initialPreset:CameraPreset='closeup',
  onPreset?:(preset:CameraPreset)=>void,monitor=false,
  options?:{lighting?:LightingPreset;quality?:RenderQuality}):Promise<FaceView>{
  const data=await readModel(typeof model==='string'?await localFile(model,signal):model,signal);
  const textures=new Map<string,THREE.Texture>(),materials:THREE.Material[]=[];
  const geometry=new THREE.BufferGeometry();
  let renderer:THREE.WebGLRenderer|undefined,skeleton:THREE.Skeleton|undefined,unbind:(()=>void)|undefined;
  const dispose=()=>{
    unbind?.();
    for(const map of textures.values())map.dispose();
    for(const material of materials)material.dispose();
    skeleton?.dispose();geometry.dispose();renderer?.dispose();
  };
  try{
    // Decode just the referenced maps and share them between material groups. A model
    // switch cancels subsequent batches; already-started decodes are closed on exit.
    const paths=[...new Set(data.materials.map(m=>m.texture).filter((path):path is string=>!!path))];
    if(paths.length>48)throw Error('PMX 引用的贴图过多');
    const decode=async(path:string)=>textureFromFile(typeof model==='string'
      ?await localFile(path,signal,model):findTexture(files,model,path));
    for(let i=0;i<paths.length;i+=3){
      signal.throwIfAborted();
      const batch=await Promise.allSettled(paths.slice(i,i+3).map(decode));
      batch.forEach((result,j)=>{if(result.status==='fulfilled')textures.set(paths[i+j],result.value);});
      for(const result of batch)if(result.status==='rejected')throw result.reason;
    }
    signal.throwIfAborted();
    const position=new THREE.BufferAttribute(data.position,3).setUsage(THREE.DynamicDrawUsage);
    geometry.setAttribute('position',position);
    geometry.setAttribute('normal',new THREE.BufferAttribute(data.normal,3));
    geometry.setAttribute('uv',new THREE.BufferAttribute(data.uv,2));
    geometry.setAttribute('skinIndex',new THREE.BufferAttribute(data.skinIndex,4));
    geometry.setAttribute('skinWeight',new THREE.BufferAttribute(data.skinWeight,4));
    geometry.setIndex(new THREE.BufferAttribute(data.indices,1));
    let first=0;
    for(const part of data.materials){
      const [r,g,b,opacity]=part.diffuse;
      const transparent=opacity<1||/(?:face\+|eyehi|_hi|bqb|5xing)\.png$/i.test(part.texture??'');
      const material=new THREE.MeshLambertMaterial({
        map:part.texture?textures.get(part.texture):null,color:new THREE.Color(r,g,b),
        side:part.doubleSided?THREE.DoubleSide:THREE.FrontSide,
        transparent,opacity,depthWrite:!transparent,alphaTest:transparent?0.01:0.25,forceSinglePass:true,
      });
      geometry.addGroup(first,part.count,materials.length);
      materials.push(material);
      first+=part.count;
    }

    const mesh=new THREE.SkinnedMesh(geometry,materials);
    const body=new THREE.Bone(),neck=new THREE.Bone(),head=new THREE.Bone();
    const eyeL=new THREE.Bone(),eyeR=new THREE.Bone();
    neck.position.fromArray(data.neck);
    head.position.fromArray(data.head).sub(neck.position);
    const headAt=new THREE.Vector3().fromArray(data.head);
    eyeL.position.fromArray(data.eyes?.[0]??data.head).sub(headAt);
    eyeR.position.fromArray(data.eyes?.[1]??data.head).sub(headAt);
    mesh.add(body);body.add(neck);neck.add(head);head.add(eyeL,eyeR);
    skeleton=new THREE.Skeleton([body,neck,head,eyeL,eyeR]);
    mesh.bind(skeleton);
    mesh.frustumCulled=false;
    const scene=new THREE.Scene();
    scene.add(mesh);

    const unit=head.position.y;
    const top=Math.max(data.bounds.maxY,data.head[1]+2.4*unit);
    const bottom=data.bounds.minY;
    const totalHeight=Math.max(unit*4,top-bottom);
    const hasBody=totalHeight>unit*6;
    const closeupHalf=unit*(monitor?2.65:2.05),closeupY=data.head[1]+0.48*unit;
    const halfBottom=top-totalHeight*0.52;
    const halfHalf=(top-halfBottom)*0.54,halfY=(top+halfBottom)*0.5;
    const fullHalf=totalHeight*0.54,fullY=(top+bottom)*0.5;
    const camera=new THREE.PerspectiveCamera(26,1,0.2,260);
    const rigCam=new FaceCamera({
      closeupHalf,closeupY,halfHalf,halfY,fullHalf,fullY,
      minHalf:unit*0.85,maxHalf:fullHalf*1.35,
      centerX:data.head[0],centerZ:data.head[2],hasBody,
    },initialPreset);
    const reduced=window.matchMedia?.('(prefers-reduced-motion: reduce)').matches??false;
    unbind=bindCanvasCamera(canvas,rigCam,onPreset);
    let lastRender=performance.now();
    let width=0,height=0;
    let appliedShiftPx=Number.NaN;
    const applyCamera=(dt:number)=>{
      rigCam.step(dt,reduced);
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
    let currentLighting:LightingPreset=options?.lighting??'studio';
    let currentQuality:RenderQuality=options?.quality??'balanced';
    const view=new THREE.WebGLRenderer({canvas,antialias:true,alpha:true});
    renderer=view;
    view.setPixelRatio(Math.min(window.devicePixelRatio||1,qualityMeta(currentQuality).maxDpr));
    const lightRig=attachStudioLightRig(scene,view,isRealisticModel(model)?'photoreal':'stylized',currentLighting,currentQuality);
    const names=data.shapes.map(s=>s.name),levels=new Float32Array(names.length);
    const turnEyes=Boolean(data.eyes)&&!hasGazeMorphs(names);
    const drop=(name:string)=>{
      const shape=data.shapes.find(item=>item.name.normalize('NFKC')===name.normalize('NFKC'));
      let most=0;
      for(let j=1;shape&&j<shape.delta.length;j+=3)most=Math.max(most,-shape.delta[j]);
      return most;
    };
    const mouth=mouthProfile(drop);
    // 「ワ」被当成大张嘴时就不是猫嘴了，不再作为按钮。
    const modelActions=availableModelActions(names).filter(action=>!(mouth.open2==='ワ'&&action.morphs.includes('ワ')));
    const morphs=new ModelMorphController();
    const rest=data.position.slice(0,data.animatedSize);
    let anchorIndices:Map<AnchorSite,number>|null=monitor?annaAnchorVertices(data.position):null;
    const point=new THREE.Vector3();
    applyCamera(0);
    return {
      mapped:names.length,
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
        if(!anchorIndices)anchorIndices=annaAnchorVertices(data.position);
        for(const site of sites){
          const vertex=anchorIndices.get(site);
          if(vertex===undefined)continue;
          mesh.getVertexPosition(vertex,point).applyMatrix4(mesh.matrixWorld).project(camera);
          result[site]={x:(point.x+1)*width/2,y:(1-point.y)*height/2,depth:point.z,
            visible:Math.abs(point.z)<=1&&Math.abs(point.x)<=1.15&&Math.abs(point.y)<=1.15};
        }
        return result;
      },
      triggerModelAction(id){return morphs.trigger(id,performance.now()/1000);},
      clearModelActions(){morphs.clear();},
      activeModelActions(){return morphs.activeIds(performance.now()/1000);},
      setSemanticMood(emotion,sounds,now){morphs.setMood(emotion,sounds,now);},
      update(weights,pose,expressionGain){
        writeMmdMorphs(names,weights,levels,mouth);
        morphs.apply(names,weights,levels,performance.now()/1000,expressionGain);
        applyShapes(data.position,rest,data.shapes,levels);
        position.clearUpdateRanges();
        position.addUpdateRange(0,rest.length);
        position.needsUpdate=true;
        // Share the rotation over the two real joints, with limits for overlapping commands.
        const pitch=THREE.MathUtils.clamp(pose.pitch,-0.33,0.33);
        const yaw=THREE.MathUtils.clamp(pose.yaw,-0.55,0.55);
        const roll=THREE.MathUtils.clamp(-pose.roll,-0.3,0.3);
        neck.rotation.set(pitch*0.3,yaw*0.3,roll*0.3,'YXZ');
        head.rotation.set(pitch*0.7,yaw*0.7,roll*0.7,'YXZ');
        if(turnEyes){
          // ARKit 视线：x>0 看她自己的左边，y>0 往上看。约 0.5 弧度对应权重 1。
          const w=(i:number)=>weights[i]??0;
          const up=w(ARKIT_INDEX.eyeLookUpLeft)+w(ARKIT_INDEX.eyeLookUpRight)-w(ARKIT_INDEX.eyeLookDownLeft)-w(ARKIT_INDEX.eyeLookDownRight);
          const xL=w(ARKIT_INDEX.eyeLookOutLeft)-w(ARKIT_INDEX.eyeLookInLeft);
          const xR=w(ARKIT_INDEX.eyeLookInRight)-w(ARKIT_INDEX.eyeLookOutRight);
          const pitchEye=THREE.MathUtils.clamp(-0.2*up,-0.35,0.35);
          eyeL.rotation.set(pitchEye,THREE.MathUtils.clamp(0.5*xL,-0.45,0.45),0,'YXZ');
          eyeR.rotation.set(pitchEye,THREE.MathUtils.clamp(0.5*xR,-0.45,0.45),0,'YXZ');
        }
      },
      render(){
        const now=performance.now(),dt=(now-lastRender)/1000;lastRender=now;
        lightRig.step(dt,reduced);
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
        view.setSize(x,y,false);view.render(scene,camera);
      },
      dispose,
    };
  }catch(error){dispose();throw error;}
}
