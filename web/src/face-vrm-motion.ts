import * as THREE from 'three';

type Sphere={offset:{x:number;y:number;z:number};radius:number};
export type VrmRig={
  specVersion?:string;
  humanoid?:{humanBones?:{bone:string;node:number}[]};
  secondaryAnimation?:{
    boneGroups?:{comment?:string;bones:number[];stiffiness?:number;dragForce?:number;
      hitRadius?:number;colliderGroups?:number[]}[];
    colliderGroups?:{node:number;colliders:Sphere[]}[];
  };
};

const clamp=THREE.MathUtils.clamp;
type Collider={bone:THREE.Object3D;local:THREE.Vector3;center:THREE.Vector3;radius:number};

// 仅使用 VRM 0.x 明确标记的 hair 链。每节用摆动后的父骨骼为参照，静止时收回绑定姿态。
function spring(bone:THREE.Object3D,child:THREE.Object3D,depth:number,stiffness:number,drag:number,
  radius:number,colliders:Collider[]){
  const rest=bone.quaternion.clone();
  const axis=child.position.clone().applyQuaternion(rest).normalize();
  const previous=new THREE.Vector3(),lag=new THREE.Vector3(),velocity=new THREE.Vector3();
  const origin=new THREE.Vector3(),target=new THREE.Vector3(),tip=new THREE.Vector3(),delta=new THREE.Vector3();
  const parentQ=new THREE.Quaternion(),rotation=new THREE.Matrix4();
  // 短刘海更硬，长发末端更软。限制每节偏转，避免长骨链甩过肩膀。
  const omega=(depth===0?21:16)*Math.sqrt(clamp(stiffness,0.4,3));
  const damping=clamp(0.43+drag*0.6,0.5,0.94)*omega;
  const frequency=Math.sqrt(omega*omega-damping*damping);
  const short=depth===0&&!child.children.length;
  const cone=short?0.085:depth===0?0.032:0.006;
  return (dt:number,reset:boolean)=>{
    bone.quaternion.copy(rest);
    bone.updateMatrix();bone.matrixWorld.multiplyMatrices(bone.parent!.matrixWorld,bone.matrix);
    origin.setFromMatrixPosition(bone.matrixWorld);
    target.copy(child.position).applyMatrix4(bone.matrixWorld);
    if(reset){
      lag.setScalar(0);velocity.setScalar(0);previous.copy(target);
      return;
    }
    const length=target.distanceTo(origin);
    if(length<1e-5)return;
    // 目标的位移只传一部分给发梢。欠阻尼弹簧的解析步进不依赖浏览器刷新率。
    lag.addScaledVector(delta.subVectors(previous,target),short?0.36:depth===0?0.09:0.015);
    previous.copy(target);
    const e=Math.exp(-damping*dt),c=e*Math.cos(frequency*dt),s=e*Math.sin(frequency*dt)/frequency;
    delta.copy(lag);
    lag.multiplyScalar(c+damping*s).addScaledVector(velocity,s).clampLength(0,length*cone);
    velocity.multiplyScalar(c-damping*s).addScaledVector(delta,-omega*omega*s).clampLength(0,length*cone*omega);
    tip.copy(target).add(lag);
    for(const sphere of colliders){
      // VRM 的碰撞球可能已与原始发束重叠，只限制新增的穿入量。
      const limit=Math.min(sphere.radius+radius,target.distanceTo(sphere.center));
      delta.subVectors(tip,sphere.center);
      if(delta.lengthSq()<limit*limit)tip.copy(sphere.center).add(delta.setLength(limit));
    }
    // 只旋转，不改变骨长。父节点已按从发根到发梢的顺序更新。
    parentQ.setFromRotationMatrix(rotation.extractRotation(bone.parent!.matrixWorld)).invert();
    tip.sub(origin).normalize().applyQuaternion(parentQ);
    bone.quaternion.setFromUnitVectors(axis,tip).multiply(rest);
    bone.updateMatrix();
    bone.matrixWorld.multiplyMatrices(bone.parent!.matrixWorld,bone.matrix);
  };
}

// 默认只放松 T 姿势。Sora 的 A 姿势由调用方显式指定，避免误改已有站姿的模型。
function restArms(humanoid:Map<string,THREE.Object3D|undefined>,aPose:boolean){
  const arms=[];
  const direction=(from:THREE.Object3D,to:THREE.Object3D)=>
    to.getWorldPosition(new THREE.Vector3()).sub(from.getWorldPosition(new THREE.Vector3())).normalize();
  for(const side of ['left','right']){
    const arm=humanoid.get(side+'UpperArm'),elbow=humanoid.get(side+'LowerArm'),hand=humanoid.get(side+'Hand');
    if(!arm?.parent||!elbow?.parent||!hand)return;
    const sign=side==='left'?1:-1;
    if(direction(arm,elbow).x*sign<(aPose?0.42:0.97)||direction(elbow,hand).x*sign<(aPose?0.4:0.95))return;
    arms.push({arm,elbow,hand,sign});
  }
  function align(from:THREE.Object3D,to:THREE.Object3D,target:THREE.Vector3){
    const inverse=from.parent!.getWorldQuaternion(new THREE.Quaternion()).invert();
    const axis=direction(from,to).applyQuaternion(inverse);
    from.quaternion.premultiply(new THREE.Quaternion().setFromUnitVectors(axis,target.normalize().applyQuaternion(inverse)));
  }
  for(const {arm,elbow,hand,sign} of arms){
    align(arm,elbow,new THREE.Vector3(sign*0.25,-1,-0.08));
    align(elbow,hand,new THREE.Vector3(sign*0.05,-1,0.22));
  }
}

/** 胸肩只随吸气上下移动。注视始终由头颈与眼睛承担，不把这些视觉位移写进舵机目标。 */
export function createVrmMotion(vrm:VrmRig,nodes:Map<number,THREE.Object3D>,aPose=false){
  const humanoid=new Map(vrm.humanoid?.humanBones?.map(item=>[item.bone,nodes.get(item.node)]));
  restArms(humanoid,aPose);
  const chest=humanoid.get('upperChest')??humanoid.get('chest');
  const neck=humanoid.get('neck');
  const lifts:{bone:THREE.Object3D;rest:THREE.Vector3;offset:THREE.Vector3}[]=[];
  if(chest&&neck){
    const height=neck.getWorldPosition(new THREE.Vector3()).distanceTo(chest.getWorldPosition(new THREE.Vector3()));
    const lift=(bone:THREE.Object3D|undefined,fraction:number)=>{
      if(!bone?.parent||!height)return;
      const offset=new THREE.Vector3(0,height*fraction,0).applyQuaternion(bone.parent.getWorldQuaternion(new THREE.Quaternion()).invert());
      lifts.push({bone,rest:bone.position.clone(),offset});
    };
    lift(chest,0.024);
    lift(humanoid.get('leftShoulder'),0.014);
    lift(humanoid.get('rightShoulder'),0.014);
  }
  const secondary=vrm.secondaryAnimation;
  const springs:ReturnType<typeof spring>[]=[];
  const parents=new Set<THREE.Object3D>();
  const spheres:Collider[]=[];
  const used=new Set<THREE.Object3D>();
  for(const group of secondary?.boneGroups??[]){
    if(!/hair|髪|头发/i.test(group.comment??''))continue;
    const obstacles:Collider[]=[];
    for(const i of group.colliderGroups??[]){
      const data=secondary?.colliderGroups?.[i],bone=data&&nodes.get(data.node);
      if(!bone||!data)continue;
      for(const {offset,radius} of data.colliders??[]){
        obstacles.push({bone,radius,local:new THREE.Vector3(offset.x,offset.y,offset.z),center:new THREE.Vector3()});
      }
    }
    spheres.push(...obstacles);
    for(const index of group.bones){
      let bone=nodes.get(index);
      for(let depth=0;bone?.parent&&bone.children.length===1&&!used.has(bone)&&depth<32;depth++){
        const child:THREE.Object3D=bone.children[0];
        if(!(child instanceof THREE.Bone)||child.position.lengthSq()<1e-10)break;
        if(depth===0)parents.add(bone.parent);
        used.add(bone);
        springs.push(spring(bone,child,depth,group.stiffiness??1,group.dragForce??0.4,group.hitRadius??0,obstacles));
        bone=child;
      }
    }
  }
  let initialized=false;
  return {
    jointCount:springs.length,
    step(dt:number,breath:number,reduced:boolean){
      const amount=reduced?0:clamp(breath,0,1);
      for(const {bone,rest,offset} of lifts)bone.position.copy(rest).addScaledVector(offset,amount);
      if(initialized&&!reduced&&dt<=0)return;
      const reset=!initialized||reduced||dt>0.16;
      initialized=!reduced;
      for(const sphere of spheres){
        sphere.bone.updateWorldMatrix(true,false);
        sphere.center.copy(sphere.local).applyMatrix4(sphere.bone.matrixWorld);
      }
      for(const parent of parents)parent.updateWorldMatrix(true,false);
      for(const joint of springs)joint(dt,reset);
    },
  };
}
