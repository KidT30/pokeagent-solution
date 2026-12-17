// Source contracts for the local-only Teto redesign. No gameplay controls sent.
const fs=require('node:fs');
const assert=require('node:assert/strict');
const path=require('node:path');
const html=fs.readFileSync(path.join(__dirname,'../local_tools/viewer.html'),'utf8');
assert.match(html,/<title>[^<]*Teto/i,'Teto identity missing');
assert.match(html,/alt="Kasane Teto"/,'official Teto artwork missing');
assert.match(html,/data:image\/webp;base64,/,'art must be embedded for offline use');
for(const id of ['screen','mode','feedback','status'])assert.match(html,new RegExp(`id="${id}"`));
for(const action of ['play','pause','save','stop'])assert.ok(html.includes(`control('${action}')`),`missing ${action} control`);
for(const action of ['UP','DOWN','LEFT','RIGHT','A','B','START','SELECT','WAIT'])assert.ok(html.includes(`manual('${action}')`),`missing ${action} button`);
assert.match(html,/prefers-reduced-motion/);
assert.match(html,/focus-visible/);
assert.doesNotMatch(html,/<(?:script|link)[^>]*(?:src|href)=["']https?:/i,'remote dependency');
assert.match(html,/FRAME_INTERVAL_MS=1000\/30/,'frame-rate regression');
console.log('PASS: offline Teto artwork, preserved controls, accessibility and frame-loop contracts');
