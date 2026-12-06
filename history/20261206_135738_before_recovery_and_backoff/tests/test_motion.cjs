const test=require('node:test');
const assert=require('node:assert/strict');
const m=require('../web/motion.js');
const near=(a,b,tolerance=1e-7)=>assert.ok(Math.abs(a-b)<tolerance,`${a} != ${b}`);

test('circular coverflow stays continuous across the last and first film',()=>{
  near(m.distance(0,19.8,20),.2);near(m.distance(19,.2,20),-1.2);
  near(m.wrap(-1,20),19);near(m.wrap(41,20),1);
});
test('fractional poster movement preserves symmetry and has no slot-boundary jump',()=>{
  const a=m.coverPose(.35,300),b=m.coverPose(-.35,300);
  near(a.x,-b.x);near(a.scale,b.scale);near(a.opacity,b.opacity);
  assert.ok(a.x>0&&a.x<309);assert.ok(a.scale<1&&a.scale>.75);
  for(const boundary of [1,2,3]){
    const left=m.coverPose(boundary-1e-6,300),right=m.coverPose(boundary+1e-6,300);
    near(left.x,right.x,.001);near(left.scale,right.scale,.001);
  }
});
test('zoom preserves the world point under the pointer, including scale limits',()=>{
  const c={x:31,y:-80,z:.72},p={x:141,y:57};
  for(const factor of [.001,.8,1.5,100]){
    const out=m.zoomAt(c,factor,p);
    near((p.x-c.x)/c.z,(p.x-out.x)/out.z);
    near((p.y-c.y)/c.z,(p.y-out.y)/out.z);
    assert.ok(out.z>=.3&&out.z<=1.8);
  }
});
test('two-finger translation and scaling keep their common anchor',()=>{
  const c={x:-50,y:20,z:.8},from={x:40,y:90},to={x:70,y:75};
  const out=m.zoomAt(c,1.25,from,to);
  near((from.x-c.x)/c.z,(to.x-out.x)/out.z);
  near((from.y-c.y)/c.z,(to.y-out.y)/out.z);
  const pan=m.zoomAt(c,1,from,to);near(pan.x,c.x+30);near(pan.y,c.y-15);
});
test('momentum travels the same distance at different frame rates',()=>{
  function run(dt){let vx=1.2,vy=-.8,x=0,y=0;for(let t=0;t<600-1e-6;t+=dt){const s=m.coast(vx,vy,dt);x+=s.dx;y+=s.dy;vx=s.vx;vy=s.vy;}return{x,y,vx,vy};}
  const a=run(1000/60),b=run(1000/120);
  for(const k of ['x','y','vx','vy'])near(a[k],b[k]);
  assert.ok(a.x<1.2*150&&a.x>0);assert.ok(a.vx<.03);
});
test('reversing direction cancels old momentum; holding still cancels a fling',()=>{
  const v=m.velocityTracker();v.reset(0,0,0);v.push(100,0,20);v.push(200,0,40);
  assert.ok(v.get(45).x>0);v.push(150,0,50);assert.ok(v.get(55).x<0);
  assert.deepEqual(v.get(140),{x:0,y:0});
});
test('wheel pixel, line, page and Shift inputs have consistent pan distances',()=>{
  assert.deepEqual(m.wheelPixels({deltaX:12,deltaY:24,deltaMode:0},700),{x:12,y:24});
  assert.deepEqual(m.wheelPixels({deltaX:1,deltaY:3,deltaMode:1},700),{x:16,y:48});
  assert.deepEqual(m.wheelPixels({deltaX:0,deltaY:1,deltaMode:2},480),{x:0,y:480});
  assert.deepEqual(m.wheelPixels({deltaX:0,deltaY:3,deltaMode:1,shiftKey:true},700),{x:48,y:0});
});

test('centering keeps the zoom and moves the selected film exactly to the viewport center',()=>{
  for(const z of [.3,.78,1,1.8])for(const point of [{x:0,y:0},{x:-1020,y:600},{x:680,y:-600}]){
    const target=m.centeredOn({x:241,y:-133,z},point);
    near(target.z,z);near(target.x+point.x*z,0);near(target.y+point.y*z,0);
    near(m.focusPose(target,point).distance,0);near(m.focusPose(target,point).scale,1.08);
  }
});
test('all films have the same base size and emphasis transfers continuously with camera position',()=>{
  const a={x:0,y:0},b={x:340,y:0};
  near(m.focusPose({x:0,y:0,z:1},b).scale,1);
  near(m.focusPose({x:-340,y:0,z:1},a).scale,1);
  near(m.focusPose({x:-340,y:0,z:1},b).scale,1.08);
  near(m.focusPose({x:-170,y:0,z:1},a).scale,m.focusPose({x:-170,y:0,z:1},b).scale);
  let previous=0;
  for(let x=-340;x<=0;x++){
    const {scale}=m.focusPose({x,y:0,z:1},a);
    assert.ok(scale>=1&&scale<=1.08);
    if(previous)assert.ok(Math.abs(scale-previous)<.001);
    previous=scale;
  }
});

test('layered layout grows the centered film and progressively shrinks distant films at every zoom',()=>{
  assert.equal(m.spaceLayout(null),'uniform');assert.equal(m.spaceLayout('invalid'),'uniform');
  for(const z of [.3,.78,1,1.8]){
    const camera={x:0,y:0,z};
    const scales=[0,345,685,1000,1600].map(x=>m.spacePose(camera,{x,y:0},'layered').scale);
    near(scales[0],1.08);
    for(let i=1;i<scales.length;i++)assert.ok(scales[i]<scales[i-1]&&scales[i]>=.34);
    near(scales[1],m.spacePose({x:0,y:0,z:1},{x:345,y:0},'layered').scale);
    const target=m.spaceSlot(13,'layered'),centered=m.centeredOn(camera,target);
    near(m.spacePose(centered,target,'layered').scale,1.08);
    near(m.spacePose(centered,target,'layered').distance,0);
  }
});
test('both layouts have unique slots and keep cards separated when centered on each film or a neighboring midpoint',()=>{
  for(const layout of ['uniform','layered']){
    const slots=Array.from({length:21},(_,i)=>m.spaceSlot(i,layout));
    assert.deepEqual(slots[0],{x:0,y:0});
    assert.equal(new Set(slots.map(p=>`${p.x},${p.y}`)).size,21);
    const anchors=[...slots];
    for(let i=0;i<slots.length;i++)for(let j=i+1;j<slots.length;j++){
      const a=slots[i],b=slots[j];
      if(Math.hypot(a.x-b.x,a.y-b.y)<650)anchors.push({x:(a.x+b.x)/2,y:(a.y+b.y)/2});
    }
    for(const anchor of anchors){
      const camera=m.centeredOn({x:0,y:0,z:1},anchor);
      const sizes=slots.map(p=>m.spacePose(camera,p,layout).scale);
      for(let i=0;i<slots.length;i++)for(let j=i+1;j<slots.length;j++){
        const dx=Math.abs(slots[i].x-slots[j].x),dy=Math.abs(slots[i].y-slots[j].y),sum=sizes[i]+sizes[j];
        assert.ok(dx>=278*sum/2||dy>=535*sum/2,`${layout}: cards ${i}/${j} overlap at ${JSON.stringify(anchor)}`);
      }
    }
  }
});
