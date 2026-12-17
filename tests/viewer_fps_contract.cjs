// Deterministic browser-loop contract; synthetic load events, no game frames.
const fs=require('node:fs');
const vm=require('node:vm');
const assert=require('node:assert/strict');
const path=require('node:path');
const html=fs.readFileSync(path.join(__dirname,'../local_tools/viewer.html'),'utf8');
const script=html.match(/<script>([\s\S]*?)<\/script>/)[1];
let now=0,loads=0,requests=0,id=0;
const tasks=[],cancelled=new Set();
const hangFirst=process.env.HANG_FIRST_FRAME==='1';
function later(fn,ms=0,repeat=0){const task={fn,due:now+Math.max(1,ms),repeat,id:++id};tasks.push(task);return task.id}
const image={onload:null,onerror:null,set src(value){requests++;if(hangFirst&&requests===1)return;later(()=>{loads++;if(this.onload)this.onload()},5)}};
const elements={'#screen':image,'#feedback':{},'#mode':{},'#status':{}};
const context={console,Date:class extends Date{static now(){return now}},
 setTimeout:(fn,ms)=>later(fn,ms),clearTimeout:timer=>cancelled.add(timer),setInterval:(fn,ms)=>later(fn,ms,ms),
 document:{hidden:false,querySelector:s=>elements[s],addEventListener:()=>{}},
 fetch:async()=>({ok:true,json:async()=>({mode:'paused',decisions:0})})};
vm.runInNewContext(script,context,{timeout:1000});
while(tasks.length){tasks.sort((a,b)=>a.due-b.due||a.id-b.id);const task=tasks.shift();if(cancelled.has(task.id))continue;if(task.due>3000)break;now=task.due;task.fn();if(task.repeat)later(task.fn,task.repeat,task.repeat);assert.ok(requests<500,'unbounded request loop')}
const fps=loads/3;
console.log(JSON.stringify({synthetic_browser_seconds:3,loaded_frames:loads,requests,hangFirst,delivered_fps:fps}));
if(hangFirst){assert.ok(requests>1,'A hung image request permanently stopped the feed');assert.ok(loads>=20,'Feed did not recover after the hung request')}
else assert.ok(fps>=20,`Viewer loop capped at ${fps} FPS; expected at least 20`);
assert.ok(fps<=35,`Viewer loop requests too many frames: ${fps} FPS`);
