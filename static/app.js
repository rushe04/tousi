const form=document.querySelector('#form');
const symbolInput=document.querySelector('#symbol');
const saveButton=document.querySelector('#save');
const statusEl=document.querySelector('#status');
const envEl=document.querySelector('#env');
const metricsEl=document.querySelector('#metrics');
const sourcesEl=document.querySelector('#sources');
const canvas=document.querySelector('#canvas');
const ctx=canvas.getContext('2d');
const character=new Image();
character.src='/assets/character.jpg';
let latest=null;
character.onload=()=>drawEmpty();
form.addEventListener('submit',async e=>{e.preventDefault();await generate();});
saveButton.addEventListener('click',async()=>{if(!latest)return;setStatus('保存しています...');try{const res=await fetch('/api/save-image',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({imageData:canvas.toDataURL('image/png'),analysis:latest})});const data=await res.json();if(!res.ok)throw new Error(data.error||'保存に失敗しました。');setStatus(`保存しました: ${data.png} / ${data.json}`);}catch(err){setStatus(err.message,true);}});
async function generate(){const metrics=[...form.querySelectorAll('input[name="metric"]:checked')].map(x=>x.value);setStatus('取得しています...');saveButton.disabled=true;try{const res=await fetch('/api/analyze',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({symbol:symbolInput.value.trim(),metrics})});const data=await res.json();if(!res.ok)throw new Error(data.error||'生成に失敗しました。');latest=data;render(data);draw(data);saveButton.disabled=false;setStatus('プレビューを生成しました。');}catch(err){setStatus(err.message,true);}}
async function loadConfig(){try{const res=await fetch('/api/config');const data=await res.json();renderEnv(data.env);}catch{renderEnv({});}}
function render(data){renderEnv(data.env);metricsEl.innerHTML='';sourcesEl.innerHTML='';for(const m of data.metrics){const row=document.createElement('div');row.className='row';row.innerHTML=`<b>${esc(m.label)}</b><span>${esc(m.display_value)}${esc(m.unit||'')}<small>${esc(m.as_of||'')} ${esc(m.source||'')}</small><small>${esc(m.note||'')}</small></span>`;metricsEl.appendChild(row);}for(const p of data.problems||[]){const row=document.createElement('div');row.className='row';row.innerHTML=`<b>${esc(p.source)}</b><span>${esc(p.message)}</span>`;metricsEl.appendChild(row);}if(data.sources?.length){sourcesEl.innerHTML='<strong>出典</strong>';for(const s of data.sources){const a=document.createElement('a');a.href=s.url;a.target='_blank';a.rel='noreferrer';a.textContent=s.name;sourcesEl.appendChild(document.createElement('br'));sourcesEl.appendChild(a);}}}
function renderEnv(env){envEl.innerHTML='';for(const [k,label] of Object.entries({JQUANTS_API_KEY:'J-Quants',EDINETDB_API_KEY:'EDINET DB',OPENAI_API_KEY:'OpenAI'})){const el=document.createElement('div');el.className='pill';el.innerHTML=`<span>${label}</span><strong>${env?.[k]?'設定済み':'未設定'}</strong>`;envEl.appendChild(el);}}
function drawEmpty(){base();board('銘柄コードと指標を選んで生成',['データ取得後、ここに指標が入ります。']);bubble(['数字はCanvasで重ねるので、画像内の文字は崩れません。']);footer('学習用の情報整理です。投資助言ではありません。');}
function draw(data){base();board(`${data.company_name} (${data.symbol})`,data.metrics.map(m=>`${m.label}: ${m.display_value}${m.unit||''}${m.as_of?'  '+m.as_of:''}`));bubble(wrapApprox(data.explanation,31).slice(0,9));footer(`${data.generated_at}  出典: ${(data.sources||[]).map(s=>s.name).join(' / ')}  ${data.disclaimer}`);}
function base(){ctx.clearRect(0,0,canvas.width,canvas.height);if(character.complete&&character.naturalWidth)ctx.drawImage(character,0,0,canvas.width,canvas.height);else{const g=ctx.createLinearGradient(0,0,canvas.width,canvas.height);g.addColorStop(0,'#dce8ef');g.addColorStop(1,'#f1dce1');ctx.fillStyle=g;ctx.fillRect(0,0,canvas.width,canvas.height);}ctx.fillStyle='rgba(12,18,24,.16)';ctx.fillRect(0,0,canvas.width,canvas.height);}
function board(title,lines){const x=46,y=118,w=392,h=770;round(x,y,w,h,24,'rgba(21,45,43,.88)','rgba(255,255,255,.42)');ctx.fillStyle='white';ctx.font='bold 30px "Yu Gothic","Meiryo",sans-serif';fillWrap(title,x+24,y+56,w-48,38,2);ctx.strokeStyle='rgba(255,255,255,.35)';ctx.beginPath();ctx.moveTo(x+24,y+112);ctx.lineTo(x+w-24,y+112);ctx.stroke();let cy=y+156;ctx.font='24px "Yu Gothic","Meiryo",sans-serif';for(const line of lines.slice(0,10)){for(const part of wrap(line,w-50).slice(0,2)){ctx.fillStyle='#f5fbf8';ctx.fillText(part,x+24,cy);cy+=34;}cy+=12;if(cy>y+h-42)break;}}
function bubble(lines){const x=62,y=1034,w=900,h=352;round(x,y,w,h,28,'rgba(255,255,255,.92)','rgba(96,36,52,.26)');ctx.fillStyle='#b9536a';ctx.font='bold 30px "Yu Gothic","Meiryo",sans-serif';ctx.fillText('ここがポイント',x+32,y+54);ctx.fillStyle='#1b1f24';ctx.font='25px "Yu Gothic","Meiryo",sans-serif';let cy=y+100;for(const line of lines){for(const part of wrap(line,w-64)){ctx.fillText(part,x+32,cy);cy+=34;if(cy>y+h-36)return;}}}
function footer(text){const x=48,y=1448,w=928;round(x,y-34,w,62,16,'rgba(255,255,255,.76)','rgba(30,40,50,.12)');ctx.fillStyle='#35404a';ctx.font='18px "Yu Gothic","Meiryo",sans-serif';const lines=wrap(text,w-30);ctx.fillText(lines[0]||'',x+15,y);if(lines[1])ctx.fillText(lines[1],x+15,y+22);}
function round(x,y,w,h,r,fill,stroke){ctx.beginPath();ctx.moveTo(x+r,y);ctx.arcTo(x+w,y,x+w,y+h,r);ctx.arcTo(x+w,y+h,x,y+h,r);ctx.arcTo(x,y+h,x,y,r);ctx.arcTo(x,y,x+w,y,r);ctx.closePath();ctx.fillStyle=fill;ctx.fill();if(stroke){ctx.strokeStyle=stroke;ctx.lineWidth=2;ctx.stroke();}}
function fillWrap(t,x,y,w,lh,max=20){wrap(t,w).slice(0,max).forEach((line,i)=>ctx.fillText(line,x,y+i*lh));}
function wrapApprox(text,n){const s=String(text||'').replace(/\s+/g,' '),out=[];for(let i=0;i<s.length;i+=n)out.push(s.slice(i,i+n));return out;}
function wrap(text,max){const out=[];let line='';for(const ch of String(text||'')){const next=line+ch;if(ctx.measureText(next).width>max&&line){out.push(line);line=ch;}else line=next;}if(line)out.push(line);return out;}
function setStatus(msg,err=false){statusEl.textContent=msg;statusEl.classList.toggle('error',err);}
function esc(v){return String(v??'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#039;');}
loadConfig();
