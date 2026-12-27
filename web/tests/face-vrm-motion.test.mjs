import assert from 'node:assert/strict';
import test from 'node:test';
import {Bone,Group,Quaternion,Vector3} from 'three';
import {createVrmMotion} from '../src/face-vrm-motion.ts';

// 用合成骨骼复现带中间节点的头发和双肩，不依赖任何本机模型文件。
function fixture({arms=false,bent=false,aPose=false,relaxA=false}={}){
  const nodes=new Map(),humanBones=[];
  function joint(parent,x,y,z,name){
    const b=new Bone();
    b.position.set(x,y,z);
    parent.add(b);
    const node=nodes.size;
    nodes.set(node,b);
    if(name)humanBones.push({node,bone:name});
    return b;
  }
  const chest=joint(new Group(),0,1,0,'chest');
  const neck=joint(chest,0,0.18,0,'neck');
  const head=joint(neck,0,0.075,0,'head');
  const support=joint(head,0,0.03,0);
  const hair=joint(support,0.08,0.07,0.03);
  const tip=joint(hair,0,-0.05,0);
  const accessory=joint(head,0.08,0,0.02);
  joint(accessory,0,-0.07,0);
  const shoulders=[],upper=[];
  for(const side of ['left','right']){
    const sign=side==='left'?1:-1;
    const shoulder=joint(chest,sign*0.1,0.1,0,side+'Shoulder');
    shoulders.push(shoulder);
    if(arms){
      const arm=joint(shoulder,sign*0.05,0,0,side+'UpperArm');
      upper.push(arm);
      const elbow=joint(arm,sign*0.25,aPose||(bent&&sign===1)?-0.2:0,0,side+'LowerArm');
      joint(elbow,sign*0.23,aPose?-0.2:0,0,side+'Hand');
    }
  }
  const index=bone=>[...nodes.values()].indexOf(bone);
  const boneGroups=[{comment:'hair',bones:[index(hair)]},{comment:'earring',bones:[index(accessory)]}];
  const motion=createVrmMotion({humanoid:{humanBones},secondaryAnimation:{boneGroups}},nodes,relaxA);
  return {motion,chest,head,hair,tip,accessory,shoulders,upper};
}

const position=b=>b.getWorldPosition(new Vector3());
const identity=new Quaternion();

test('breathing lifts both shoulders once, without steering the torso or accumulating offsets',()=>{
  const {motion,chest,head,shoulders}=fixture();
  const rest=position(chest),before=shoulders.map(position);
  head.rotation.y=0.35;
  for(let i=0;i<100;i++)motion.step(1/60,1,false);
  assert.ok(Math.abs(position(chest).y-rest.y-0.00432)<1e-7);
  for(const [i,shoulder] of shoulders.entries()){
    assert.ok(Math.abs(position(shoulder).y-before[i].y-0.00684)<1e-7);
    assert.ok(shoulder.quaternion.equals(identity));
  }
  assert.ok(chest.quaternion.equals(identity));
  motion.step(1/60,1,true);
  assert.ok(position(chest).equals(rest));
  motion.step(1/60,0,false);
  assert.ok(shoulders.every((s,i)=>position(s).equals(before[i])));
});

test('only hair lags on a turn, holds its length, settles, and resets after a stall or reduced motion',()=>{
  for(const fps of [30,60,120]){
    const {motion,head,hair,tip,accessory}=fixture();
    assert.equal(motion.jointCount,1);
    motion.step(0,0,false);
    head.rotation.y=0.32;
    motion.step(1/fps,0,false);
    const angle=hair.quaternion.angleTo(identity);
    assert.ok(angle>0.001&&angle<0.09);
    assert.ok(accessory.quaternion.equals(identity));
    assert.ok(Math.abs(position(tip).distanceTo(position(hair))-0.05)<1e-7);
    motion.step(0,0,false);
    assert.equal(hair.quaternion.angleTo(identity),angle);
    for(let i=0;i<fps;i++)motion.step(1/fps,0,false);
    assert.ok(hair.quaternion.angleTo(identity)<0.0001);
    head.rotation.y=-0.32;
    motion.step(0.5,0,false);
    assert.ok(hair.quaternion.equals(identity));
    head.rotation.y=0;
    motion.step(1/fps,0,true);
    assert.ok(hair.quaternion.equals(identity));
    motion.step(1/fps,0,false);
    assert.ok(hair.quaternion.equals(identity));
  }
});

test('relax both arms only for a symmetric T pose, keep asymmetric poses untouched',()=>{
  for(const arm of fixture({arms:true}).upper){
    assert.ok(position(arm.children[0]).y<position(arm).y-0.2);
  }
  for(const arm of fixture({arms:true,bent:true}).upper)assert.ok(arm.quaternion.equals(identity));
  const missing=createVrmMotion({},new Map());
  assert.equal(missing.jointCount,0);
  missing.step(1/60,1,false);
});

test('Sora opts in to resting both arms from an A pose without changing ordinary VRM poses',()=>{
  for(const arm of fixture({arms:true,aPose:true}).upper)assert.ok(arm.quaternion.equals(identity));
  for(const arm of fixture({arms:true,aPose:true,relaxA:true}).upper){
    assert.ok(position(arm.children[0]).y<position(arm).y-0.29);
  }
});
