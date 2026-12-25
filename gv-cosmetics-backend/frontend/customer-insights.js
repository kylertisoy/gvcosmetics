/* GV Cosmetics customer insights add-on. Load after script.js. */
(() => {
  'use strict';
  if (window.GVCustomerInsightsInstalled) return;
  window.GVCustomerInsightsInstalled = true;
  const $ = id => document.getElementById(id);
  const esc = v => String(v ?? '').replace(/[&<>"']/g, x => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[x]));
  const peso = n => new Intl.NumberFormat('en-PH',{style:'currency',currency:'PHP'}).format(n||0);
  const num = n => Number(n||0).toLocaleString('en-PH');
  const val = v => v == null || v === '' ? 'Not provided' : esc(v);
  const date = v => v ? new Date(v.endsWith('Z') || /[+-]\d\d:\d\d$/.test(v) ? v : v+'Z').toLocaleDateString('en-PH',{timeZone:'Asia/Manila'}) : 'No purchase yet';
  const style = document.createElement('style');
  style.textContent = `
  .gvci-insights{font:inherit;color:#26334a;margin:0 0 18px;line-height:1.5}.gvci-insights *{box-sizing:border-box}
  .gvci-insights h2,.gvci-insights h3{margin:0 0 8px;color:#18334a}.gvci-insights p{margin:5px 0 12px}.gvci-insights small{color:#64748b}
  .gvci-ci-box{background:#fff;border:1px solid #e2e7ef;border-radius:12px;padding:18px;margin-bottom:12px;min-width:0}
  .gvci-ci-head{display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap}.gvci-ci-head h2{font-size:22px}
  .gvci-ci-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(185px,1fr));gap:12px;margin:12px 0}
  .gvci-ci-kpi{background:#107c80;color:#fff;border-radius:10px;padding:15px}.gvci-ci-kpi:nth-child(even){background:#245aab}.gvci-ci-kpi strong{display:block;font-size:25px;margin-top:3px}
  .gvci-ci-fields{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px;margin:12px 0}.gvci-ci-fields label{display:flex;flex-direction:column;gap:5px;font-weight:600;font-size:13px}
  .gvci-insights input:not([type=checkbox]),.gvci-insights select,.gvci-insights textarea{width:100%;min-width:0;border:1px solid #cbd5e1;border-radius:7px;padding:9px;background:#fff;color:#24324a;font:inherit}.gvci-insights textarea{min-height:76px;resize:vertical}
  .gvci-insights button{font:inherit;font-size:13px;padding:9px 14px;border-radius:7px;border:1px solid #245aab;background:#245aab;color:white;cursor:pointer}.gvci-insights button.secondary{background:#fff;color:#245aab}.gvci-insights button:disabled{opacity:.55;cursor:default}
  .gvci-ci-chips{display:flex;flex-wrap:wrap;gap:8px;margin:10px 0}.gvci-ci-chip{border:1px solid #cbd5e1;padding:6px 10px;border-radius:6px;display:inline-flex;gap:6px;align-items:center;font-size:13px}
  .gvci-ci-table{overflow:auto}.gvci-ci-table table{border-collapse:collapse;width:100%;font-size:13px;min-width:650px}.gvci-ci-table th,.gvci-ci-table td{text-align:left;padding:10px;border-bottom:1px solid #e2e8f0;vertical-align:top}.gvci-ci-table th{background:#eef3f9;color:#315573;white-space:nowrap}.gvci-ci-table td{overflow-wrap:anywhere}.gvci-ci-bars{display:grid;gap:8px}.gvci-ci-bar{height:8px;border-radius:5px;background:#e7edf5;overflow:hidden}.gvci-ci-bar span{display:block;height:100%;background:#107c80}.gvci-ci-msg{color:#7a2d45;font-size:13px}.gvci-ci-details{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:10px;overflow-wrap:anywhere}.gvci-ci-details small{display:block}.gvci-insights [hidden]{display:none!important}
  `;
  document.head.append(style);
  const fields = {
    gender:['Woman','Man','Non-binary','Self-described / other','Prefer not to say'],
    hair_type:['Straight','Wavy','Curly','Coily','Other','Prefer not to say'],
    fragrance:['Unscented','Fresh','Floral','Fruity','Woody','No preference'],
    budget:['Below ₱100','₱100–₱299','₱300–₱499','₱500 and above','No preference']
  };
  const labels = {gender:'Gender',hair_type:'Hair type',fragrance:'Fragrance preference',budget:'Usual product budget'};
  const selectField = (k,p) => `<label>${labels[k]}<select name="${k}"><option value="">Not provided</option>${fields[k].map(v=>`<option${p[k]===v?' selected':''} value="${esc(v)}">${esc(v)}</option>`).join('')}</select></label>`;
  let profileSeq=0, adminSeq=0;
  function sameSession(token,role){return authToken===token && currentUser?.role===role;}
  function profileHost(){
    const parent=document.querySelector('#cpage-profile .profile-wrap'); if(!parent)return null;
    let host=$('gvci-profile-insights'); if(!host){host=document.createElement('section');host.id='gvci-profile-insights';host.className='gvci-insights';const first=parent.querySelector('.profile-section');if(first)first.after(host);else parent.append(host);}return host;
  }
  async function openProfile(){
    if(currentUser?.role!=='customer')return;const host=profileHost();if(!host)return;
    const seq=++profileSeq, token=authToken;
    host.innerHTML='<div class="gvci-ci-box">Loading optional shopping profile…</div>';
    try{const data=await apiFetch('/customer-insights/me');if(seq!==profileSeq||!sameSession(token,'customer'))return;renderProfile(host,data);}
    catch(e){if(seq===profileSeq&&sameSession(token,'customer')){host.innerHTML=`<div class="gvci-ci-box"><h3>Shopping preferences</h3><p class="gvci-ci-msg">Could not load: ${esc(e.message)}</p><button type="button">Retry</button></div>`;host.querySelector('button').onclick=openProfile;}}
  }
  function renderProfile(host,data){
    const p=data.profile||{}, cats=[...new Set([...(data.available_categories||[]),...(p.categories||[])])];
    host.innerHTML=`<div class="gvci-ci-box"><h3>My shopping preferences</h3><p><small>Optional. Share only what you are comfortable sharing. Store administrators can view saved answers to understand product demand. You can edit or delete them anytime. This is not needed for account access, checkout or prices. Do not include medical or other sensitive details in your product requests.</small></p>
      <form id="gvci-pref-form"><div class="gvci-ci-fields">${Object.keys(fields).map(k=>selectField(k,p)).join('')}
      <label>Height (cm, optional)<input type="number" name="height_cm" min="30" max="300" step="0.1" value="${esc(p.height_cm)}"></label>
      <label>Weight (kg, optional)<input type="number" name="weight_kg" min="0.1" max="500" step="0.1" value="${esc(p.weight_kg)}"></label></div>
      <small>Height and weight are not required for cosmetics and are not used to score or recommend products.</small>
      <p><b>Favorite categories</b></p><div class="gvci-ci-chips">${cats.map(c=>`<label class="gvci-ci-chip"><input type="checkbox" name="categories" value="${esc(c)}" ${(p.categories||[]).includes(c)?'checked':''}>${esc(c)}</label>`).join('')||'<small>No product categories available.</small>'}</div>
      <div class="gvci-ci-fields"><label>Favorite products<textarea name="favorite_products" maxlength="400" placeholder="Products you already like">${esc(p.favorite_products)}</textarea></label><label>Products you want to see<textarea name="product_wants" maxlength="400" placeholder="Products, sizes, or scents you would like us to stock">${esc(p.product_wants)}</textarea></label></div>
      <label class="gvci-ci-chip"><input type="checkbox" name="consent" ${p.consent?'checked':''}>I voluntarily agree to share these optional details with GV Cosmetics administrators.</label>
      <div class="gvci-ci-head" style="margin-top:12px"><button type="submit">Save preferences</button><button type="button" class="secondary" id="gvci-pref-delete" ${p.consent?'':'hidden'}>Delete my optional profile</button></div><p class="gvci-ci-msg" role="status"></p></form></div>`;
    const form=host.querySelector('form'),msg=form.querySelector('[role=status]');
    form.onsubmit=async e=>{e.preventDefault();const token=authToken, seq=profileSeq, f=new FormData(form);if(!f.has('consent')){msg.textContent='Please choose whether to share these details. You can leave the profile blank.';return;}
      const payload={consent:true,categories:f.getAll('categories')};for(const k of [...Object.keys(fields),'favorite_products','product_wants'])payload[k]=f.get(k)||null;for(const k of ['height_cm','weight_kg'])payload[k]=f.get(k)===''?null:Number(f.get(k));
      const btn=form.querySelector('[type=submit]');btn.disabled=true;try{const saved=await apiFetch('/customer-insights/me',{method:'PUT',body:JSON.stringify(payload)});if(seq===profileSeq&&sameSession(token,'customer')){renderProfile(host,saved);host.querySelector('[role=status]').textContent='Preferences saved.';}}catch(e){if(sameSession(token,'customer'))msg.textContent=e.message;}finally{btn.disabled=false;}};
    $('gvci-pref-delete').onclick=async()=>{if(!confirm('Delete your optional profile? Orders and account information will not be deleted.'))return;const token=authToken,seq=profileSeq;try{await apiFetch('/customer-insights/me',{method:'DELETE'});if(seq===profileSeq&&sameSession(token,'customer'))openProfile();}catch(e){if(sameSession(token,'customer'))msg.textContent=e.message;}};
  }
  function bars(title, entries){const max=Math.max(1,...entries.map(x=>x[1]));return `<div class="gvci-ci-box"><h3>${esc(title)}</h3><div class="gvci-ci-bars">${entries.map(([k,v])=>`<div><div class="gvci-ci-head"><small>${esc(k)}</small><b>${num(v)}</b></div><div class="gvci-ci-bar"><span style="width:${Math.round(v/max*100)}%"></span></div></div>`).join('')||'<small>No records yet.</small>'}</div></div>`;}
  function count(values){const m=new Map();for(const v of values)m.set(v,(m.get(v)||0)+1);return [...m].sort((a,b)=>b[1]-a[1]||a[0].localeCompare(b[0]));}
  function adminHost(){const panel=$('ap-customers');if(!panel)return null;let host=$('gvci-admin-insights');if(!host){host=document.createElement('section');host.id='gvci-admin-insights';host.className='gvci-insights';panel.prepend(host);}return host;}
  async function openAdmin(){if(currentUser?.role!=='admin')return;const host=adminHost();if(!host)return;const token=authToken,seq=++adminSeq;host.innerHTML='<div class="gvci-ci-box">Loading customer insights…</div>';try{const data=await apiFetch('/customer-insights/admin');if(seq===adminSeq&&sameSession(token,'admin')&&host.isConnected)renderAdmin(host,data);}catch(e){if(seq===adminSeq&&sameSession(token,'admin')){host.innerHTML=`<div class="gvci-ci-box"><h3>Customer insights</h3><p class="gvci-ci-msg">${esc(e.message)}</p><button>Retry</button></div>`;host.querySelector('button').onclick=openAdmin;}}}
  function renderAdmin(host,data){const rows=data.customers||[], shared=rows.filter(c=>c.profile?.consent), bought=rows.filter(c=>c.paid_delivered_orders>0), repeat=bought.filter(c=>c.paid_delivered_orders>1);
    const gender=count(rows.map(c=>c.profile?.gender||'Not provided'));
    const interests=count(shared.flatMap(c=>c.profile.categories||[]));
    host.innerHTML=`<div class="gvci-ci-box"><div class="gvci-ci-head"><div><h2>Customer 360° Insights</h2><small>Voluntary preferences and actual purchase behavior · ${esc(data.metric_basis)}</small></div><button id="gvci-ci-refresh" class="secondary">Refresh</button></div>
    <div class="gvci-ci-grid">${[['Customer accounts',num(rows.length)],['Shared profiles',num(shared.length)],['Repeat buyers',num(repeat.length)],['Repeat buyer rate',bought.length?(100*repeat.length/bought.length).toFixed(1)+'%':'—']].map(([k,v])=>`<div class="gvci-ci-kpi">${k}<strong>${v}</strong></div>`).join('')}</div><small>Repeat buyer rate = buyers with at least two paid delivered orders ÷ buyers with at least one. Optional demographic fields are never inferred.</small></div>
    <div class="gvci-ci-grid">${bars('Gender (self-reported)',gender)}${bars('Declared category interests',interests)}${bars('Categories bought (top preference per buyer)',count(rows.map(c=>c.top_categories?.[0]?.name).filter(Boolean)))}</div>
    <div class="gvci-ci-box"><h3>Customer directory</h3><div class="gvci-ci-fields"><label>Search<input id="gvci-ci-search" placeholder="Name, email or product interest"></label><label>Gender<select id="gvci-ci-gender"><option value="">All</option>${gender.map(([g])=>`<option value="${esc(g)}">${esc(g)}</option>`).join('')}</select></label><label>Profile<select id="gvci-ci-shared"><option value="">All</option><option value="yes">Shared</option><option value="no">Not shared</option></select></label></div><p><small id="gvci-ci-count"></small></p><div class="gvci-ci-table"><table><thead><tr><th>Customer</th><th>Gender</th><th>Interest</th><th>Paid delivered orders</th><th>Net spend</th><th>Details</th></tr></thead><tbody id="gvci-ci-rows"></tbody></table></div></div><div id="gvci-ci-detail" hidden></div>`;
    $('gvci-ci-refresh').onclick=openAdmin;
    const draw=()=>{const search=$('gvci-ci-search').value.toLowerCase(),g=$('gvci-ci-gender').value,s=$('gvci-ci-shared').value;const filtered=rows.filter(c=>{const p=c.profile||{};return (!g||(p.gender||'Not provided')===g)&&(!s||(s==='yes')===!!p.consent)&&[c.name,c.email,p.favorite_products,p.product_wants,...(p.categories||[]),...(c.top_products||[]).map(x=>x.name),...(c.wishlist||[])].some(v=>String(v||'').toLowerCase().includes(search));});$('gvci-ci-count').textContent=`${filtered.length} of ${rows.length} customers`;$('gvci-ci-detail').hidden=true;$('gvci-ci-detail').replaceChildren();$('gvci-ci-rows').innerHTML=filtered.map(c=>`<tr><td><b>${esc(c.name)}</b><br><small>${esc(c.email)}</small></td><td>${val(c.profile?.gender)}</td><td>${val((c.profile?.categories||[]).join(', '))}</td><td>${num(c.paid_delivered_orders)}</td><td>${peso(c.net_spend)}</td><td><button type="button" class="secondary" data-user="${Number(c.id)}">View profile</button></td></tr>`).join('')||'<tr><td colspan="6">No matching customers.</td></tr>';};
    for(const id of ['gvci-ci-search','gvci-ci-gender','gvci-ci-shared'])$(id).addEventListener(id==='gvci-ci-search'?'input':'change',draw);
    $('gvci-ci-rows').onclick=e=>{const b=e.target.closest('[data-user]');if(!b)return;const c=rows.find(r=>Number(r.id)===Number(b.dataset.user));if(c)detail(c);};draw();
  }
  function detail(c){const p=c.profile||{}, host=$('gvci-ci-detail');const parts=[['Gender',val(p.gender)],['Height',p.height_cm==null?'Not provided':esc(p.height_cm)+' cm'],['Weight',p.weight_kg==null?'Not provided':esc(p.weight_kg)+' kg'],['Hair type',val(p.hair_type)],['Fragrance',val(p.fragrance)],['Budget',val(p.budget)],['Favorite categories',val((p.categories||[]).join(', '))],['Favorite products',val(p.favorite_products)],['Requested products',val(p.product_wants)]];
    host.hidden=false;host.innerHTML=`<div class="gvci-ci-box"><div class="gvci-ci-head"><h3>${esc(c.name)} · Customer profile</h3><button class="secondary" type="button">Close</button></div><p><small>${p.consent?'Voluntarily shared details':'No optional profile shared.'}</small></p><div class="gvci-ci-details">${parts.map(([k,v])=>`<div><small>${k}</small>${v}</div>`).join('')}</div><hr style="border:0;border-top:1px solid #e2e8f0;margin:16px 0"><h3>Observed shopping behavior</h3><div class="gvci-ci-details"><div><small>Net spending</small>${peso(c.net_spend)}</div><div><small>Net units bought</small>${num(c.net_units)}</div><div><small>Last paid delivered order (placed)</small>${esc(date(c.last_purchase))}</div><div><small>Wishlist</small>${val((c.wishlist||[]).join(', '))}</div></div><div class="gvci-ci-grid">${bars('Top purchased products (net units)',(c.top_products||[]).map(x=>[x.name,x.quantity]))}${bars('Top purchased categories (net units)',(c.top_categories||[]).map(x=>[x.name,x.quantity]))}</div></div>`;host.querySelector('button').onclick=()=>{host.hidden=true;host.replaceChildren();};host.scrollIntoView({behavior:'smooth',block:'nearest'});}
  // Existing navigation and customer table continue to work; no replacement of script.js.
  const originalCustomers=buildCustomers;buildCustomers=function(...args){const r=originalCustomers.apply(this,args);openAdmin();return r;};
  const originalPage=cPage;cPage=function(name,...args){const r=originalPage.call(this,name,...args);if(name==='profile')openProfile();return r;};
  const originalLogout=doLogout;doLogout=function(...args){++profileSeq;++adminSeq;$('gvci-admin-insights')?.remove();$('gvci-profile-insights')?.remove();return originalLogout.apply(this,args);};
  if(currentUser?.role==='customer'&&$('cpage-profile')?.classList.contains('active'))openProfile();
  if(currentUser?.role==='admin'&&$('ap-customers')?.classList.contains('on'))openAdmin();
})();
