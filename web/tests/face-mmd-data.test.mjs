import test from 'node:test';
import assert from 'node:assert/strict';
import {applyShapes,findTexture,packPmx} from '../src/face-mmd-data.ts';

test('PMX texture resolution stays within the chosen local folder, with no basename guessing',()=>{
  const model={webkitRelativePath:'角色/第一套/anna.pmx'};
  const eye={webkitRelativePath:'角色/第一套/textures/Eye.png'};
  const other={webkitRelativePath:'角色/第二套/textures/Eye.png'};
  assert.equal(findTexture([other,eye],model,'.\\textures\\eye.png'),eye);
  assert.throws(()=>findTexture([other],model,'textures/eye.png'),/完整文件夹/);
  assert.throws(()=>findTexture([eye,eye],model,'textures/eye.png'),/唯一/);
  for(const bad of ['../第二套/textures/Eye.png','https://example.com/a.png','/root/p.png','C:\\a.png','a.svg']){
    assert.throws(()=>findTexture([eye],model,bad),/本地贴图/);
  }
});

// Small synthetic PMX sections, independent of the user's files.
function fixture(){
  const bone=(name,y,parentIndex)=>({name,parentIndex,position:[0,y,0]});
  const vertex=(y,id)=>({position:[0,y,0],normal:[0,0,1],uv:[y,0],skinIndices:[id],skinWeights:[1]});
  return {
    bones:[bone('体',0,-1),bone('首',1,0),bone('頭',2,1),bone('髪',3,2)],
    vertices:[vertex(0,0),vertex(1,1),vertex(2,2),vertex(3,3)],
    faces:[{indices:[0,1,2]},{indices:[1,2,3]}],
    textures:['a.png'],
    materials:[{faceCount:2,diffuse:[1,1,1,1],flag:1,textureIndex:0}],
    morphs:[
      {type:1,name:'あ',elements:[{index:3,position:[1,0,0]}]},
      {type:1,name:'まばたき',elements:[{index:2,position:[0,1,0]},{index:3,position:[0,0,1]}]},
      {type:1,name:'unused',elements:[{index:0,position:[1,1,1]}]},
    ],
  };
}
const enabled=new Set(['あ','まばたき']);

test('PMX reordering preserves triangles, UVs and attachment to animated parents',()=>{
  const data=packPmx(fixture(),enabled);
  assert.equal(data.animatedSize,6);
  assert.deepEqual([...data.indices],[2,3,1,3,1,0]);
  assert.deepEqual([...data.uv],[3,0,2,0,0,0,1,0]);
  assert.deepEqual([0,4,8,12].map(i=>data.skinIndex[i]),[2,2,0,1]);
  assert.equal(data.materials[0].count,6);
  assert.equal(data.materials[0].texture,'a.png');
});

test('PMX sparse deltas mix on shared vertices and never accumulate across speech or a stop',()=>{
  const {position,shapes,animatedSize}=packPmx(fixture(),enabled);
  const rest=position.slice(0,animatedSize),original=position.slice();
  const levels=new Float32Array([0.25,0.5]);
  for(let i=0;i<20;i++)applyShapes(position,rest,shapes,levels);
  assert.deepEqual([...position],[0.25,3,0.5,0,2.5,0,0,0,0,0,1,0]);
  applyShapes(position,rest,shapes,levels.fill(0));
  assert.deepEqual(position,original);
});

test('PMX with no controls or invalid indices fails before rendering',()=>{
  const pmx=fixture();
  assert.throws(()=>packPmx(pmx,new Set()),/顶点表情/);
  pmx.faces[0].indices[0]=4;
  assert.throws(()=>packPmx(pmx,enabled),/三角面顶点越界/);
  pmx.morphs[0].elements[0].index=4;
  assert.throws(()=>packPmx(pmx,enabled),/表情顶点越界/);
  pmx.bones[2].name='?';
  assert.throws(()=>packPmx(pmx,enabled),/头颈骨骼/);
});
