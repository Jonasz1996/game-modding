// Stap 7 (optioneel) op de pagina Automatische audiomod: vinkje "Simulatie & bijsturen" en een knop bij een klare build.
// Apart bestand zodat fh6-autoaudio.html zelf bijna niet verandert. Start de simulatie via /api/audiosim/start.
(function(){
 I18N.add({
  s7:{nl:'7. simulatie & bijsturen (optioneel)',en:'7. simulate & tune (optional)'},
  s7T:{nl:'Stap 7: simulatie & bijsturen',en:'Step 7: simulate & tune'},
  s7go:{nl:'Simuleren en bijsturen',en:'Simulate and tune'},s7open:{nl:'Resultaat bekijken',en:'View result'},
  s7run:{nl:'loopt…',en:'running…'},s7d:{nl:'De build afspelen over het toerentalverloop van de opname, vergelijken en automatisch herbouwen als het beter kan.',en:'Play the build through the rpm course of the recording, compare and rebuild automatically if it can be better.'}
 });
 const KEY='modlab.autoaudio.step7';
 const started={};
 function box(){const mv=document.getElementById('maxv');if(!mv||document.getElementById('step7'))return;
  const l=document.createElement('label');l.innerHTML='<input type="checkbox" id="step7"> <span data-i18n="s7"></span>';
  mv.closest('label').after(l);const cb=l.querySelector('input');cb.checked=localStorage.getItem(KEY)==='1';
  cb.onchange=()=>localStorage.setItem(KEY,cb.checked?'1':'0');I18N.apply()}
 async function jget(u,b){const r=await fetch(u,b===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b)});
  const j=await r.json().catch(()=>({}));if(!r.ok)throw new Error(j.detail||r.statusText);return j}
 async function extra(j){if(j.state!=='done'||!j.build_job)return;const res=document.getElementById('result');if(!res)return;
  let sims=[];try{sims=await jget('/api/audiosim/jobs?autoaudio='+encodeURIComponent(j.id))}catch(e){}
  const cb=document.getElementById('step7');
  if(!sims.length&&cb&&cb.checked&&!started[j.id]&&j.finished&&Date.now()/1000-j.finished<600){started[j.id]=1;
   try{await jget('/api/audiosim/start',{build_job:j.build_job,autoaudio:j.id,use_ai:j.use_ai!==false});sims=await jget('/api/audiosim/jobs?autoaudio='+encodeURIComponent(j.id))}catch(e){}}
  const s=sims[0];const old=document.getElementById('s7box');if(old)old.remove();
  const d=document.createElement('div');d.id='s7box';d.className='tip';
  const link=s?`/fh6-audiosim.html?job=${encodeURIComponent(s.id)}`:`/fh6-audiosim.html?build=${encodeURIComponent(j.build_job)}&auto=${encodeURIComponent(j.id)}&start=1`;
  d.innerHTML=`<b>🎛️ ${I18N.t('s7T')}</b> · ${s?(s.state==='running'?I18N.t('s7run'):(s.score_start!=null?s.score_start+(s.score_end!=null?' → '+s.score_end:''):s.state)):I18N.t('s7d')} · <a href="${link}">${s?I18N.t('s7open'):I18N.t('s7go')}</a>`;
  res.appendChild(d)}
 window.addEventListener('DOMContentLoaded',()=>{box();
  if(typeof render==='function'){const orig=render;window.render=render=function(j){orig(j);extra(j).catch(()=>{})}}});
})();
