// 表情预览的 3D 白模：three.js 官方 facecap.glb（52 个 ARKit 表情基，见 public/models/facecap-LICENSE.md），
// 去掉皮肤贴图换成哑光白；眼珠按 eyeLook 转、画上虹膜，头部按动作层的姿态转。
import * as THREE from 'three';
import {GLTFLoader} from 'three/examples/jsm/loaders/GLTFLoader.js';
import {MeshoptDecoder} from 'three/examples/jsm/libs/meshopt_decoder.module.js';
import {ARKIT_COUNT,ARKIT_INDEX,ARKIT_NAMES,type ArkitName} from './face-frames';
import {bindCanvasCamera,type CameraPreset,FaceCamera} from './face-camera';
import type {ModelMorphAction} from './face-mmd-rig';
import type {HeadPose} from './face-rig';

export const FACE_MODEL_URL='/models/facecap.glb';
const EYE_YAW=0.45,EYE_PITCH=0.32;

export type FaceView={
  update(weights:ArrayLike<number>,head:HeadPose,expressionGain?:number):void;
  render():void;
  resize(width:number,height:number):void;
  dispose():void;
  readonly mapped:number;
  readonly hasBody?:boolean;
  readonly modelActions?:readonly ModelMorphAction[];
  setPreset?(preset:CameraPreset):void;
  resetView?():void;
  triggerModelAction?(id:string):boolean;
  clearModelActions?():void;
  activeModelActions?():string[];
  setSemanticMood?(emotion:string|null,sounds?:readonly string[],now?:number):void;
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

export async function createFaceView(
  canvas:HTMLCanvasElement,
  url=FACE_MODEL_URL,
  onPreset?:(preset:CameraPreset)=>void,
):Promise<FaceView>{
  const renderer=new THREE.WebGLRenderer({canvas,antialias:true,alpha:true});
  renderer.setPixelRatio(Math.min(window.devicePixelRatio||1,2));
  const drawn={width:0,height:0};
  renderer.outputColorSpace=THREE.SRGBColorSpace;
  renderer.toneMapping=THREE.ACESFilmicToneMapping;
  const scene=new THREE.Scene();
  const camera=new THREE.PerspectiveCamera(24,1,0.01,100);
  scene.add(new THREE.HemisphereLight(0xffffff,0x6b7480,1.15));
  const key=new THREE.DirectionalLight(0xffffff,2.4);key.position.set(-1.2,1.6,2.4);scene.add(key);
  const rim=new THREE.DirectionalLight(0xdfe8ff,1.3);rim.position.set(1.8,1.2,-1.6);scene.add(rim);
  const fill=new THREE.DirectionalLight(0xfff4ea,0.5);fill.position.set(1.4,-0.4,1.8);scene.add(fill);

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
  const closeupHalf=size.y*0.54,closeupY=center.y-size.y*0.04;
  const rigCam=new FaceCamera({
    closeupHalf,closeupY,halfHalf:closeupHalf,halfY:closeupY,fullHalf:closeupHalf,fullY:closeupY,
    minHalf:size.y*0.22,maxHalf:size.y*1.15,centerX:center.x,centerZ:center.z,hasBody:false,
  });
  const reduced=window.matchMedia?.('(prefers-reduced-motion: reduce)').matches??false;
  const unbind=bindCanvasCamera(canvas,rigCam,onPreset);
  let lastRender=performance.now();
  const applyCamera=(dt:number)=>{
    rigCam.step(dt,reduced);
    const eye=rigCam.eye(camera.fov,camera.aspect||1);
    camera.position.set(eye.x,eye.y,eye.z);
    camera.lookAt(rigCam.current.targetX,rigCam.current.targetY,rigCam.current.targetZ);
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

  return {
    mapped:indices.filter(index=>index>=0).length,
    hasBody:false,
    setPreset(preset){rigCam.setPreset(preset);},
    resetView(){rigCam.reset();},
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
      applyCamera(dt);
      renderer.render(scene,camera);
    },
    resize(width,height){
      // setSize clears the canvas even at the same size; only redraw-and-resize on a real change
      const w=Math.round(width),h=Math.round(height);
      if(w===drawn.width&&h===drawn.height)return;
      drawn.width=w;drawn.height=h;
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
