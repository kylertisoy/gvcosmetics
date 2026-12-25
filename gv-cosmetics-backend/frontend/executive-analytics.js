/* GV Cosmetics executive analytics — load AFTER script.js (classic script).
 * Read-only extension of the existing admin analytics. Historical records use an admin-only API route.
 */
(function () {
  'use strict';
  if (window.GVCIExecutiveAnalytics) return;
  if (typeof buildAnalytics !== 'function' || typeof mapOrder !== 'function' || typeof loadCompletedRefunds !== 'function') {
    console.error('[executive analytics] Load after the existing GV Cosmetics script.js'); return;
  }
  const oldBuild = buildAnalytics, oldMap = mapOrder, oldLoadOrders = loadOrders, oldLoadProducts = loadProducts, oldSig = adminDataSignature;
  let orderOK = null, productOK = null, refundOK = null;
  mapOrder = function (raw) {
    const o = oldMap(raw);
    return Object.assign(o, { buyerId: raw.user_id ?? null, paymentMethod: raw.payment_method ?? null, paymentStatus: raw.payment_status ?? null });
  };
  loadOrders = async function () { try { await oldLoadOrders(); if (currentUser?.role === 'admin') orderOK = true; } catch (e) { if (currentUser?.role === 'admin') orderOK = false; throw e; } };
  loadProducts = async function () { try { await oldLoadProducts(); productOK = true; } catch(e) { productOK = false; throw e; } };
  loadCompletedRefunds = async function () {
    try { const data = await apiFetch('/refunds/completed'); if (!Array.isArray(data)) throw Error('Invalid refund response'); REFUNDS_DONE = data; refundOK = refundDataReady = true; }
    catch(e) { REFUNDS_DONE = []; refundOK = refundDataReady = false; console.warn('[executive analytics] Refund data unavailable:', e.message); }
  };
  // Refresh on payment / item changes as well as existing status and refund changes.
  adminDataSignature = function () { return oldSig() + '|' + [orderOK,productOK,refundOK].join(',') + JSON.stringify(ORDERS_DATA.map(o=>[o.dbId,o.buyerId,o.paymentMethod,o.paymentStatus,o.createdAt,o.lines])) + JSON.stringify(PRODUCTS.map(p=>[p.id,p.cat,p.name])) + JSON.stringify(REFUNDS_DONE.map(r=>[r.id,r.completed_at,r.order_id,r.items])); };
  const money = n => n==null ? '—' : new Intl.NumberFormat('en-PH',{style:'currency',currency:'PHP',minimumFractionDigits:2,maximumFractionDigits:2}).format(n);
  const integer = n => n==null ? '—' : new Intl.NumberFormat('en-PH',{maximumFractionDigits:0}).format(n);
  const esc = s => String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const num = n => Number.isFinite(Number(n)) ? Number(n) : 0;
  const round = n => Math.round((n+Number.EPSILON)*100)/100;
  const dateFmt = new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Manila',year:'numeric',month:'2-digit',day:'2-digit'});
  function dateKey(input) { if(!input) return null; let s=String(input); if(/^\d{4}-\d\d-\d\d$/.test(s)) return s; if(!/(?:Z|[+-]\d\d:?\d\d)$/i.test(s)) s+='Z'; const d=new Date(s); if(isNaN(d)) return null; const p=Object.fromEntries(dateFmt.formatToParts(d).map(x=>[x.type,x.value])); return `${p.year}-${p.month}-${p.day}`; }
  const nowKey=()=>dateKey(new Date().toISOString());
  const pad = n => String(n).padStart(2,'0');
  const days = (y,m)=>new Date(Date.UTC(y,m,0)).getUTCDate();
  const months=['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
  let historical=null, historyLoading=false, historyError='', historyToken=null;
  const state={year:+nowKey().slice(0,4), month:'all', category:'all', product:'all', payment:'all', tab:'executive'};
  const paymentLabels={cod:'Cash on delivery',gcash:'GCash',card:'Card',maya:'Maya',unknown:'Unknown'};
  function method(o){return String(o?.paymentMethod||'unknown').toLowerCase();}
  function payStatus(o){return String(o?.paymentStatus||'unknown').toLowerCase();}
  function catalog(){ return new Map(PRODUCTS.map(p=>[String(p.id),p])); }
  function normalizedLine(i, isRefund, cats){
    const id=isRefund?i.product_id:i.productId, name=String(i.name||'Unnamed product'), p=id==null?null:cats.get(String(id));
    const qty=num(i.qty), price=num(isRefund?i.unit_price:i.price);
    return {key:id==null?'name:'+name:'id:'+String(id),name:p?.name||name,category:p?.cat||'Uncategorized / removed',qty,amount:round(qty*price)};
  }
  function getData(){
    const cats=catalog(), orderMap=new Map(ORDERS_DATA.map(o=>[String(o.dbId),o]));
    const orders=ORDERS_DATA.filter(o=>o.status!=='Cancelled').map(o=>({key:dateKey(o.createdAt),id:o.dbId,buyer:o.buyerId,method:method(o),status:payStatus(o),orderStatus:o.status,lines:(o.lines||[]).map(i=>normalizedLine(i,false,cats))})).filter(o=>o.key);
    const refunds=saleRefunds().map(r=>({key:dateKey(r.placed),method:method(orderMap.get(String(r.order_id))),amount:num(r.amount),lines:(r.items||[]).map(i=>normalizedLine(i,true,cats))})).filter(r=>r.key);
    const items=new Map(); for(const p of PRODUCTS) items.set('id:'+p.id,{key:'id:'+p.id,name:p.name,category:p.cat||'Uncategorized / removed'});
    for(const event of [...orders,...refunds]) for(const l of event.lines) if(!items.has(l.key)) items.set(l.key,l);
    return {orders,refunds,items:[...items.values()].sort((a,b)=>a.name.localeCompare(b.name))};
  }
  function makePeriod(year, compareYear, month, today){
    const cy=+today.slice(0,4), cm=+today.slice(5,7), cd=+today.slice(8,10), m=month==='all'?null:+month;
    let endMonth=m||12, endDay=days(year,endMonth);
    if(year===cy){endMonth=m||cm; endDay=endMonth===cm?Math.min(cd,days(year,endMonth)):days(year,endMonth);}
    const startMonth=m||1;
    const priorEndDay=year===cy&&endMonth===cm?Math.min(endDay,days(compareYear,endMonth)):days(compareYear,endMonth);
    return {start:`${year}-${pad(startMonth)}-01`,end:`${year}-${pad(endMonth)}-${pad(endDay)}`,priorStart:`${compareYear}-${pad(startMonth)}-01`,priorEnd:`${compareYear}-${pad(endMonth)}-${pad(priorEndDay)}`,endMonth,endDay,priorEndDay,month:m};
  }
  function summarize(data, start, end, month, length, filters){
    const buckets=Array.from({length},()=>({gross:0,refund:0,orders:0,units:0,buyers:new Set(),unknownBuyer:false}));
    const out={gross:0,refund:0,orders:0,units:0,buyers:new Map(),unknownBuyer:false,paid:0,unpaid:0,other:0,unknownPayment:0,products:new Map(),methods:new Map(),statuses:new Map(),buckets};
    const inRange=k=>k>=start&&k<=end;
    const lineMatch=l=>(filters.category==='all'||l.category===filters.category)&&(filters.product==='all'||l.key===filters.product);
    const filtered=filters.category!=='all'||filters.product!=='all';
    const payMatch=e=>filters.payment==='all'||e.method===filters.payment;
    const bucket=k=>buckets[(month?+k.slice(8,10):+k.slice(5,7))-1];
    function product(l,sign){ const p=out.products.get(l.key)||{name:l.name,category:l.category,units:0,gross:0,refund:0}; p.units+=sign*l.qty; if(sign>0)p.gross+=l.amount;else p.refund+=l.amount;out.products.set(l.key,p); }
    for(const o of data.orders){
      if(!inRange(o.key)||!payMatch(o))continue;
      const ls=o.lines.filter(lineMatch); if(!ls.length)continue;
      const b=bucket(o.key), value=ls.reduce((s,l)=>s+l.amount,0), qty=ls.reduce((s,l)=>s+l.qty,0);
      out.statuses.set(o.orderStatus||'Unknown',(out.statuses.get(o.orderStatus||'Unknown')||0)+1);
      if(o.status==='paid')out.paid+=value;else if(o.status==='unpaid')out.unpaid+=value;else if(o.status==='unknown')out.unknownPayment+=value;else out.other+=value;
      const pm=out.methods.get(o.method)||{orders:0,gross:0,paid:0,unpaid:0,other:0};pm.orders++;pm.gross+=value;if(o.status==='paid')pm.paid+=value;else if(o.status==='unpaid')pm.unpaid+=value;else pm.other+=value;out.methods.set(o.method,pm);
      if(o.orderStatus!=='Delivered'||o.status!=='paid')continue;
      out.orders++;out.gross+=value;out.units+=qty;b.orders++;b.gross+=value;b.units+=qty;
      if(o.buyer==null){out.unknownBuyer=true;b.unknownBuyer=true;}else{const k=String(o.buyer);out.buyers.set(k,(out.buyers.get(k)||0)+1);b.buyers.add(k);}
      ls.forEach(l=>product(l,1));
    }
    for(const r of data.refunds){
      if(!inRange(r.key)||!payMatch(r))continue;
      const ls=r.lines.filter(lineMatch);if(filtered&&!ls.length)continue;
      const b=bucket(r.key), value=filtered?ls.reduce((s,l)=>s+l.amount,0):r.amount, qty=ls.reduce((s,l)=>s+l.qty,0);
      out.refund+=value;out.units-=qty;b.refund+=value;b.units-=qty;ls.forEach(l=>product(l,-1));
    }
    out.gross=round(out.gross);out.refund=round(out.refund);out.net=round(out.gross-out.refund);
    out.active=out.unknownBuyer?null:out.buyers.size;out.repeat=out.unknownBuyer?null:(out.buyers.size?100*[...out.buyers.values()].filter(x=>x>=2).length/out.buyers.size:null);
    out.avg=out.orders?out.gross/out.orders:null;
    return out;
  }
  const formatPercent=n=>n==null?'—':n.toFixed(1)+'%';
  function change(a,b){if(a==null||b==null||b<=0)return 'No comparable baseline';const x=(a-b)/b*100;return (x>0?'+':'')+x.toFixed(1)+'% vs previous year';}
  function select(id,label,options,val){return `<label class="gve-field"><span>${esc(label)}</span><select id="gve-${id}">${options.map(([v,l])=>`<option value="${esc(v)}"${String(v)===String(val)?' selected':''}>${esc(l)}</option>`).join('')}</select></label>`;}
  function card(label,a,b,format,year,netDependent=false){if(netDependent&&refundOK!==true){a=null;b=null;}return `<article class="gve-kpi"><div class="gve-kpi-head">${esc(label)}</div><div class="gve-current"><small>${year}</small><strong>${esc(format(a))}</strong></div><div class="gve-prior"><small>${year-1}</small><strong>${esc(format(b))}</strong></div><div class="gve-change">${esc(change(a,b))}</div></article>`;}
  function chart(title,labels,cur,prior,format,year){
    const all=[...cur,...prior].filter(v=>v!=null&&Number.isFinite(v));
    if(!all.length)return `<article class="gve-chart"><h3>${esc(title)}</h3><div class="gve-empty">Data unavailable for this metric.</div></article>`;
    const W=420,H=240,left=59,right=12,top=15,bottom=33,base=H-bottom;
    let min=Math.min(0,...all),max=Math.max(0,...all); if(min===max)max=min+1;
    const x=i=>left+(W-left-right)*(labels.length===1?.5:i/(labels.length-1)), y=v=>top+(max-v)/(max-min)*(base-top);
    const short=v=>Math.abs(v)>=1e6?(v/1e6).toFixed(1)+'m':Math.abs(v)>=1000?(v/1000).toFixed(1)+'k':Number(v.toFixed(1)).toString();
    function series(a,color){let path='',prev=false;return `<path d="${a.map((v,i)=>{if(v==null){prev=false;return '';}const p=(prev?'L':'M')+x(i).toFixed(2)+' '+y(v).toFixed(2);prev=true;return p;}).join(' ')}" fill="none" stroke="${color}" stroke-width="2.5" stroke-linejoin="round"/>`+a.map((v,i)=>v==null?'':`<circle cx="${x(i)}" cy="${y(v)}" r="3.6" fill="${color}"><title>${esc(labels[i]+': '+format(v))}</title></circle>`).join('');}
    const grid=Array.from({length:5},(_,i)=>{const v=min+(max-min)*i/4;return `<line x1="${left}" x2="${W-right}" y1="${y(v)}" y2="${y(v)}" stroke="#d9dce6" stroke-dasharray="3 4"/><text x="${left-7}" y="${y(v)+4}" text-anchor="end" fill="#596579" font-size="10">${esc(short(v))}</text>`;}).join('');
    const ticks=labels.map((l,i)=>labels.length>15&&i%5!==0&&i!==labels.length-1?'':`<text x="${x(i)}" y="${H-12}" font-size="10" text-anchor="middle" fill="#596579">${esc(l)}</text>`).join('');
    return `<article class="gve-chart"><h3>${esc(title)}</h3><div class="gve-legend"><span><i></i>${year}</span><span><i></i>${year-1}</span></div><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(title+' for '+year+' and '+(year-1))}">${grid}${series(prior,'#326ac4')}${series(cur,'#0b948e')}${ticks}</svg></article>`;
  }
  function table(headers,rows){return `<div class="gve-tablewrap"><table class="gve-table"><thead><tr>${headers.map(h=>`<th>${esc(h)}</th>`).join('')}</tr></thead><tbody>${rows.length?rows.map(r=>`<tr>${r.map(v=>`<td>${esc(v)}</td>`).join('')}</tr>`).join(''):`<tr><td colspan="${headers.length}">No matching records.</td></tr>`}</tbody></table></div>`;}
  function installStyle(){if(document.getElementById('gve-style'))return;const s=document.createElement('style');s.id='gve-style';s.textContent=`
#ap-analytics .gve{--ink:#192d45;--muted:#65758b;--border:#dce3eb;color:var(--ink);font-family:inherit;font-size:13px;line-height:1.45}
.gve *{box-sizing:border-box}.gve-header{display:flex;justify-content:space-between;align-items:center;gap:14px;flex-wrap:wrap;margin-bottom:16px}.gve-header h2{font-size:25px;margin:0 0 3px;color:var(--ink);font-weight:800}.gve-header p{margin:0;color:var(--muted)}.gve-actions,.gve-tabs{display:flex;gap:8px;flex-wrap:wrap}.gve button{font:inherit;font-weight:650;cursor:pointer;border:1px solid var(--border);border-radius:7px;padding:8px 12px;background:white;color:var(--ink)}.gve button:hover{border-color:#0b948e}.gve button:disabled{opacity:.5;cursor:not-allowed}.gve button.gve-primary,.gve-tabs button[aria-selected=true]{background:#133c5e;color:white;border-color:#133c5e}.gve-filters{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:9px;padding:12px;background:#e9f2f6;border:1px solid #d3e4ed;border-radius:10px;margin-bottom:10px}.gve-field{min-width:0;display:flex;flex-direction:column;gap:4px}.gve-field span{font-size:10px;font-weight:800;text-transform:uppercase;letter-spacing:.05em;color:#31556a}.gve-field select{width:100%;min-width:0;border:1px solid #bdcdd9;border-radius:6px;background:white;color:#192d45;padding:8px;font:inherit}.gve-period{color:var(--muted);font-size:11px;margin:8px 0 14px}.gve-kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:9px;margin-bottom:14px}.gve-kpi{border:1px solid var(--border);border-radius:9px;overflow:hidden;background:white;min-width:0}.gve-kpi-head{padding:8px 9px;font-size:11px;font-weight:800;text-transform:uppercase;letter-spacing:.03em}.gve-current,.gve-prior{display:flex;flex-direction:column;padding:8px 10px;color:white;min-height:57px}.gve-current{background:#107c80}.gve-prior{background:#245aab}.gve-kpi small{font-size:10px;opacity:.95}.gve-kpi strong{font-size:clamp(15px,1.4vw,23px);font-variant-numeric:tabular-nums;overflow-wrap:anywhere;line-height:1.2}.gve-change{padding:7px 9px;font-size:10px;color:var(--muted);min-height:29px}.gve-tabs{margin:0 0 12px}.gve-charts{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px}.gve-chart{background:#fbf3f7;border:1px solid #e9dce5;border-radius:10px;padding:12px;min-width:0}.gve-chart h3,.gve-section h3{font-size:14px;margin:0 0 8px;font-weight:750;color:var(--ink)}.gve-chart svg{width:100%;height:auto;display:block;overflow:visible}.gve-legend{display:flex;gap:15px;color:var(--muted);font-size:11px}.gve-legend i{display:inline-block;width:9px;height:9px;border-radius:50%;background:#0b948e;margin-right:5px}.gve-legend span:nth-child(2) i{background:#326ac4}.gve-empty{min-height:170px;display:grid;place-items:center;color:var(--muted);text-align:center}.gve-section{background:white;border:1px solid var(--border);border-radius:10px;padding:14px;margin-top:12px}.gve-section p,.gve-note{color:var(--muted);font-size:11px;margin:5px 0 10px}.gve-alert{padding:10px 12px;background:#fff4d8;border:1px solid #e7c77d;color:#694e12;border-radius:8px;margin:0 0 12px}.gve-tablewrap{overflow:auto}.gve-table{border-collapse:collapse;width:100%;font-size:12px;white-space:nowrap}.gve-table th,.gve-table td{padding:9px 10px;text-align:left;border-bottom:1px solid #e8edf3}.gve-table th{background:#edf3f8;font-size:10px;text-transform:uppercase;letter-spacing:.04em;color:#446075}.gve-table td:not(:first-child){font-variant-numeric:tabular-nums}.gve details summary{cursor:pointer;font-weight:700}.gve details[open] summary{margin-bottom:10px}.gve-footer{font-size:11px;color:var(--muted);margin:12px 0;line-height:1.6}.gve-legacy{margin-bottom:14px}.gve-legacy button{cursor:pointer;padding:8px 12px;border-radius:6px;border:1px solid #ccd6e2;background:#fff;color:#163c5d;font-weight:650}@media(max-width:1050px){.gve-charts{grid-template-columns:repeat(2,minmax(0,1fr))}}@media(max-width:700px){.gve-charts{grid-template-columns:1fr}.gve-kpis{grid-template-columns:repeat(2,minmax(0,1fr))}.gve-header h2{font-size:21px}}`;document.head.appendChild(s);}
  function cleanupCharts(el){if(typeof Chart!=='undefined'&&typeof Chart.getChart==='function')for(const c of el.querySelectorAll('canvas'))Chart.getChart(c)?.destroy();}
  function compute(){const data=getData(), today=nowKey(), currentYear=+today.slice(0,4), maxMonth=state.year===currentYear?+today.slice(5,7):12;
    if(state.month!=='all'&&+state.month>maxMonth)state.month='all';
    const cats=[...new Set(data.items.map(i=>i.category))].sort();if(state.category!=='all'&&!cats.includes(state.category))state.category='all';
    const items=data.items.filter(i=>state.category==='all'||i.category===state.category);if(state.product!=='all'&&!items.some(i=>i.key===state.product))state.product='all';
    const methods=[...new Set([...data.orders,...data.refunds].map(e=>e.method))].sort();if(state.payment!=='all'&&!methods.includes(state.payment))state.payment='all';
    const p=makePeriod(state.year,state.year-1,state.month,today), length=p.month?Math.max(days(state.year,p.month),days(state.year-1,p.month)):12;
    const a=summarize(data,p.start,p.end,p.month,length,state),b=summarize(data,p.priorStart,p.priorEnd,p.month,length,state);
    const labels=p.month?Array.from({length},(_,i)=>String(i+1)):months;
    const series=(s,prior,field)=>s.buckets.map((v,i)=>{if(i>=(p.month?(prior?p.priorEndDay:p.endDay):p.endMonth))return null;if(field==='net')return refundOK===true?round(v.gross-v.refund):null;if(field==='buyers')return v.unknownBuyer?null:v.buyers.size;return v[field];});
    const years=[...new Set([currentYear,...data.orders.map(o=>+o.key.slice(0,4)),...data.refunds.map(r=>+r.key.slice(0,4))])].filter(y=>y<=currentYear).sort((a,b)=>b-a);
    return {a,b,p,labels,series,years,cats,items,methods,maxMonth};}
  function renderHistory(el){
    if(historyToken!==authToken){historical=null;historyError='';historyToken=authToken;historyLoading=false;}
    const d=historical;
    const headers=['No.','Product','Variant','Size','Packaging','Quantity (as printed)','Unit price (reported)','Amount (reported)','Remarks'];
    const keys=['no','product','variant','size','packaging','quantity','reported_unit_price','reported_amount','remarks'];
    const ih=['Product category','Size','Stock type','Quantity','Manufacture (month/year)','Expiry (month/year)','Movement'];
    const ik=['product','size','stock_type','quantity_note','manufacture','expiry','movement'];
    let content='<section class="gve-section"><p>Loading historical records…</p></section>';
    if(historyError)content=`<div class="gve-alert">Historical records could not be loaded: ${esc(historyError)}. Check the backend deployment and admin authorization.</div>`;
    if(d){
      const total=d.records.reduce((s,r)=>s+num(r.reported_amount),0);
      const groups=new Map();for(const r of d.records)groups.set(r.product,(groups.get(r.product)||0)+num(r.reported_amount));
      const top=[...groups].sort((a,b)=>b[1]-a[1]);const peak=Math.max(1,...top.map(x=>x[1]));
      content=`<div class="gve-kpis"><article class="gve-kpi"><div class="gve-kpi-head">Reported product value</div><div class="gve-current"><strong>${money(d.reported_total)}</strong><small>Table 2 · not sales revenue</small></div></article><article class="gve-kpi"><div class="gve-kpi-head">Product entries</div><div class="gve-prior"><strong>${integer(d.records.length)}</strong><small>Documented entries</small></div></article><article class="gve-kpi"><div class="gve-kpi-head">Inventory snapshot</div><div class="gve-current"><strong>${esc(d.inventory_date)}</strong><small>Table 3</small></div></article></div><div class="gve-alert">Historical data is read-only and separate from online orders. ${esc(d.notes.join(' '))}</div><section class="gve-section"><h3>Reported product value by product group</h3><p>Amounts copied from the research paper, grouped by exact product name.</p>${top.map(([n,v])=>`<div style="display:grid;grid-template-columns:minmax(110px,1fr) 2fr minmax(95px,auto);gap:8px;align-items:center;margin:9px 0"><span>${esc(n)}</span><div style="background:#e6eef4;height:15px;border-radius:4px;overflow:hidden"><div style="background:#107c80;height:100%;width:${v/peak*100}%"></div></div><strong style="text-align:right">${money(v)}</strong></div>`).join('')}</section><section class="gve-section"><h3>Table 2 · Product and inventory data</h3><p>Source: ${esc(d.source)} · ${esc(d.source_pages)}. Sum of rows: ${money(total)}.</p>${table(headers,d.records.map(r=>keys.map(k=>k==='reported_unit_price'||k==='reported_amount'?money(r[k]):r[k])))}<button id="gve-hist-export" type="button">Export product records CSV</button></section><section class="gve-section"><h3>Table 3 · Physical inventory classification</h3><p>Historical snapshot only. Month/year ranges are retained as recorded; no day or stock quantity is invented.</p>${table(ih,d.inventory.map(r=>ik.map(k=>r[k])))}<button id="gve-inv-export" type="button">Export inventory classification CSV</button></section>`;
    }
    el.innerHTML=`<div class="gve"><div class="gve-header"><div><h2>Analytics &amp; Reports</h2><p>GV Cosmetics · Historical research records</p></div><button id="gve-hist-reload" type="button">Reload records</button></div><nav class="gve-tabs" aria-label="Analytics views">${[['executive','Executive'],['products','Top products'],['payments','Payments'],['history','Historical records'],['legacy','Original reports']].map(([k,v])=>`<button type="button" data-tab="${k}" aria-selected="${k==='history'}">${v}</button>`).join('')}</nav>${content}</div>`;
    el.querySelectorAll('[data-tab]').forEach(btn=>btn.onclick=()=>{state.tab=btn.dataset.tab;render();});
    el.querySelector('#gve-hist-reload').onclick=()=>{historical=null;historyError='';if(!historyLoading)render();};
    if(d){el.querySelector('#gve-hist-export').onclick=()=>downloadCSV('gv-research-table-2.csv',headers,d.records.map(r=>keys.map(k=>r[k])));el.querySelector('#gve-inv-export').onclick=()=>downloadCSV('gv-research-table-3.csv',ih,d.inventory.map(r=>ik.map(k=>r[k])));}
    if(!d&&!historyLoading&&!historyError){historyLoading=true;const token=authToken;apiFetch('/analytics/historical-records').then(data=>{if(authToken!==token)return;if(!Array.isArray(data.records)||!Array.isArray(data.inventory))throw Error('Invalid historical records response');historical=data;}).catch(e=>{if(authToken===token)historyError=e.message;}).finally(()=>{if(authToken===token){historyLoading=false;if(currentUser?.role==='admin'&&state.tab==='history'&&el.classList.contains('on'))render();}});}
  }
  function render(){const el=document.getElementById('ap-analytics');if(!el||currentUser?.role!=='admin')return;installStyle();cleanupCharts(el);
    if(state.tab==='history'){renderHistory(el);return;}
    if(state.tab==='legacy'){oldBuild();const back=document.createElement('div');back.className='gve-legacy';back.innerHTML='<button type="button">← Executive analytics</button>';back.firstElementChild.onclick=()=>{state.tab='executive';render();};el.prepend(back);return;}
    const {a,b,p,labels,series,years,cats,items,methods,maxMonth}=compute(), year=state.year, good=refundOK===true;
    const ready=orderOK===true&&productOK===true;const exact=a.active!==null&&b.active!==null;
    const cards=[card('Net product sales',a.net,b.net,money,year,true),card('Paid deliveries',a.orders,b.orders,integer,year),card('Distinct buyers',a.active,b.active,integer,year),card('Net units sold',a.units,b.units,integer,year,true),card('Completed refunds',a.refund,b.refund,money,year,true),card('Avg order value',a.avg,b.avg,money,year)];
    const netA=series(a,false,'net'),netB=series(b,true,'net'),ordersA=series(a,false,'orders'),ordersB=series(b,true,'orders'),buyersA=series(a,false,'buyers'),buyersB=series(b,true,'buyers');
    const productRows=[...a.products.values()].sort((x,y)=>(y.gross-y.refund)-(x.gross-x.refund)).map(v=>[v.name,v.category,good?integer(v.units):'—',money(v.gross),good?money(v.refund):'—',good?money(v.gross-v.refund):'—']);
    const payRows=[...a.methods].sort((x,y)=>y[1].gross-x[1].gross).map(([k,v])=>[paymentLabels[k]||k,integer(v.orders),money(v.gross),money(v.paid),money(v.unpaid),money(v.other)]);
    const trendRows=labels.map((l,i)=>[l,money(netA[i]),money(netB[i]),integer(ordersA[i]),integer(ordersB[i]),integer(buyersA[i]),integer(buyersB[i])]);
    let body='';if(state.tab==='executive')body=`<div class="gve-charts">${chart('Distinct buyers',labels,buyersA,buyersB,integer,year)}${chart('Order volume',labels,ordersA,ordersB,integer,year)}${chart('Net product sales (PHP)',labels,netA,netB,money,year)}</div><section class="gve-section"><h3>Order status breakdown</h3><p>Non-cancelled orders placed in the selected period, grouped by current status.</p>${table(['Status','Orders'],[...a.statuses].map(([k,v])=>[k==='Shipped'?'For Delivery':k,integer(v)]))}</section><section class="gve-section"><h3>Repeat buyers</h3><p>Share of distinct buyers with at least two matching orders in the selected period.</p><strong>${formatPercent(a.repeat)}</strong> · Previous year ${formatPercent(b.repeat)}</section><section class="gve-section"><h3>Top products</h3>${table(['Product','Category','Net units','Gross sales','Refunds','Net sales'],productRows.slice(0,8))}</section><details class="gve-section"><summary>View comparison data</summary>${table(['Period',year+' net sales',(year-1)+' net sales',year+' orders',(year-1)+' orders',year+' buyers',(year-1)+' buyers'],trendRows)}</details>`;
    if(state.tab==='products')body=`<section class="gve-section"><h3>Product performance</h3><p>Sorted by net product sales when refund data is available. Historical category labels follow the current product catalog.</p>${table(['Product','Category','Net units','Gross sales','Refunds','Net sales'],productRows)}</section>`;
    if(state.tab==='payments')body=`<div class="gve-kpis">${card('Paid order value',a.paid,b.paid,money,year)}${card('Unpaid order value',a.unpaid,b.unpaid,money,year)}${card('Other / unknown status',a.other+a.unknownPayment,b.other+b.unknownPayment,money,year)}</div><section class="gve-section"><h3>Payment methods</h3><p>Current payment status of orders placed in the selected period; values are gross merchandise amounts, not cash receipts or bank settlement totals.</p>${table(['Method','Orders','Gross value','Paid','Unpaid','Other / unknown'],payRows)}</section>`;
    el.innerHTML=`<div class="gve"><div class="gve-header"><div><h2>Analytics &amp; Reports</h2><p>GV Cosmetics · Sales and customer performance</p></div><div class="gve-actions"><button type="button" onclick="openOperations('sales')">Sales &amp; reviews</button><button id="gve-refresh" type="button">Refresh data</button><button id="gve-export" type="button" class="gve-primary" ${ready?'':'disabled'}>Export CSV</button></div></div><div class="gve-filters">${select('year','Year',years.map(y=>[y,y]),year)}${select('month','Month',[['all','Whole year'],...months.slice(0,maxMonth).map((m,i)=>[i+1,m])],state.month)}${select('category','Product category',[['all','All categories'],...cats.map(c=>[c,c])],state.category)}${select('product','Product',[['all','All products'],...items.map(i=>[i.key,i.name])],state.product)}${select('payment','Payment method',[['all','All methods'],...methods.map(m=>[m,paymentLabels[m]||m])],state.payment)}<label class="gve-field"><span>Filters</span><button id="gve-reset" type="button">Reset</button></label></div><div class="gve-period">${esc(p.start)} to ${esc(p.end)} · compared with ${esc(p.priorStart)} to ${esc(p.priorEnd)} · Philippine time (UTC+8)</div>${!ready?'<div class="gve-alert">Order or product data has not been confirmed. Refresh before using these figures; cached data may be incomplete.</div>':''}${!good?'<div class="gve-alert">Completed refunds could not be confirmed. Net sales, net units and refund totals are withheld until the data loads.</div>':''}${!exact?'<div class="gve-alert">Some orders have no customer ID. Distinct buyer and repeat buyer metrics are unavailable for affected periods. Add user_id to OrderOut as described in the installation guide.</div>':''}<div class="gve-kpis">${cards.join('')}</div><nav class="gve-tabs" aria-label="Analytics views">${[['executive','Executive'],['products','Top products'],['payments','Payments'],['history','Historical records'],['legacy','Original reports']].map(([k,v])=>`<button type="button" data-tab="${k}" aria-selected="${state.tab===k}">${v}</button>`).join('')}</nav>${body}<div class="gve-footer">Sales and buyers use paid, delivered orders placed in the period. Completed refunds are attributed to the order date. Status and payment tables include all non-cancelled orders. Product and payment filters affect all views; buyer counts use unique account IDs. Current-year comparisons use the same elapsed dates in the prior year. Figures are operational, not accounting revenue; no COGS, VAT or profit is inferred.</div></div>`;
    for(const k of ['year','month','category','product','payment'])el.querySelector('#gve-'+k).onchange=e=>{state[k]=k==='year'?Number(e.target.value):e.target.value;if(k==='category')state.product='all';render();};
    el.querySelector('#gve-reset').onclick=()=>{Object.assign(state,{year:+nowKey().slice(0,4),month:'all',category:'all',product:'all',payment:'all'});render();};
    el.querySelectorAll('[data-tab]').forEach(btn=>btn.onclick=()=>{state.tab=btn.dataset.tab;render();});
    el.querySelector('#gve-refresh').onclick=async e=>{e.target.disabled=true;e.target.textContent='Refreshing…';await Promise.allSettled([loadOrders(),loadProducts(),loadCompletedRefunds()]);if(currentUser?.role==='admin'&&document.getElementById('ap-analytics')?.classList.contains('on'))render();};
    el.querySelector('#gve-export').onclick=()=>{const csvSafe=v=>typeof v==='string'&&/^[=+@\-\t\r]/.test(v)?"'"+v:v;let rows,heads;if(state.tab==='products'){heads=['Product','Category','Net units','Gross sales PHP','Refunds PHP','Net sales PHP'];rows=[...a.products.values()].sort((x,y)=>(y.gross-y.refund)-(x.gross-x.refund)).map(v=>[v.name,v.category,good?v.units:null,round(v.gross),good?round(v.refund):null,good?round(v.gross-v.refund):null]);}else if(state.tab==='payments'){heads=['Payment method','Orders','Gross value PHP','Paid PHP','Unpaid PHP','Other/unknown PHP'];rows=[...a.methods].map(([k,v])=>[paymentLabels[k]||k,v.orders,round(v.gross),round(v.paid),round(v.unpaid),round(v.other)]);}else{heads=['Period',year+' net sales PHP',(year-1)+' net sales PHP',year+' orders',(year-1)+' orders',year+' buyers',(year-1)+' buyers'];rows=labels.map((l,i)=>[l,netA[i],netB[i],ordersA[i],ordersB[i],buyersA[i],buyersB[i]]);}const meta=['Selected start','Selected end','Prior start','Prior end','Category','Product','Payment method','Refund data verified'];downloadCSV(`gv-executive-${state.tab}-${year}-${state.month}.csv`,[...heads,...meta],rows.map(r=>[...r,p.start,p.end,p.priorStart,p.priorEnd,state.category,state.product,state.payment,good?'yes':'no'].map(csvSafe)));};
  }
  buildAnalytics=render;
  window.GVCIExecutiveAnalytics={version:'2.0.0'};
})();
