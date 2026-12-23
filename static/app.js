const $=id=>document.getElementById(id)
const esc=x=>String(x??'—').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;')
let demo=false,timer,data,rendered
const form=document.querySelector('form')
async function api(path,obj){
 let r,value
 try{r=await fetch('/api/'+path,obj?{method:'POST',headers:{'X-Ozon-ML':'1'},body:JSON.stringify(obj)}:{})}
 catch{throw Error('Нет связи с сервером')}
 // Пустой ответ или страница вместо данных: сервер перезапускается или занят (отвечает прокси).
 try{value=await r.json()}catch{throw Error('Сервер не ответил'+(r.ok?'':' (код '+r.status+')'))}
 if(!r.ok)throw Error(value.error||'Ошибка запроса')
 return value
}
// ===== Единая шкала прогресса — одинаковая во всех программах Ozon (стили .pg в style.css) =====
// pgHtml({title, text, pct, elapsed, left, note, state, flat, stop}): pct — 0…100 или null (неизвестно: бегущая полоса);
// elapsed/left — секунды; state — "ok" | "err"; note — строка под полосой вместо «прошло…»; stop — HTML ссылки «Остановить».
const pgClock = (s) => { s = Math.max(0, Math.round(s || 0)); const h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60, x = s % 60; return (h ? h + ":" + String(m).padStart(2, "0") : m) + ":" + String(x).padStart(2, "0"); };
const pgEsc = (s) => String(s == null ? "" : s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
function pgHtml(o) {
  const known = o.pct != null && o.pct > 0 || o.state === "ok";
  const pct = o.state === "ok" ? 100 : Math.max(0, Math.min(100, o.pct || 0));
  const t = o.note != null ? o.note : o.elapsed == null ? "" : o.state === "ok" ? "заняло " + pgClock(o.elapsed)
    : "прошло " + pgClock(o.elapsed) + (o.state === "err" ? "" : o.left != null && known ? " · осталось ~" + pgClock(o.left) : known && o.elapsed > 3 && pct >= 3 ? " · осталось ~" + pgClock(o.elapsed * (100 - pct) / pct) : "");   // ошибка — без «осталось»
  return `<div class="pg${o.flat ? " flat" : ""}${o.state ? " " + o.state : ""}" role="progressbar" aria-valuemin="0" aria-valuemax="100"${known ? ` aria-valuenow="${Math.floor(pct)}"` : ""}>
    <div class="pg-h"><b>${pgEsc(o.title || "Работаю")}</b><span>${pgEsc(o.text || "")}</span>${known ? `<b class="pg-pct">${Math.floor(pct)}%</b>` : ""}${o.stop || ""}</div>
    <div class="pg-bar${known ? "" : " indet"}"><i style="width:${known ? Math.max(1.5, pct).toFixed(1) : 34}%"></i></div>${t ? `<div class="pg-t">${pgEsc(t)}</div>` : ""}</div>`;
}
// pgWait(el, title, promise, text): ожидание одного ответа без счёта. Шкала появляется через 0,4 с (быстрый ответ — без мигания),
// «прошло» идёт каждую секунду. Возвращает результат promise; содержимое el после — забота вызывающего.
async function pgWait(el, title, promise, text) {
  const el0 = typeof el === "string" ? document.querySelector(el) : el;
  const t0 = Date.now();
  const draw = () => {
    if (!el0) return;
    const h = pgHtml({ title, text, pct: null, elapsed: (Date.now() - t0) / 1000, flat: true });
    el0.innerHTML = el0.tagName === "TABLE" ? `<tbody><tr><td>${h}</td></tr></tbody>` : h;      // в таблице — строкой
  };
  const show = setTimeout(draw, 400), tick = setInterval(() => { if (Date.now() - t0 > 400) draw(); }, 1000);
  try { return await promise; } finally { clearTimeout(show); clearInterval(tick); }
}
// ===== конец единой шкалы =====
const fmt=x=>Number(x).toLocaleString('ru',{maximumFractionDigits:2})
const names={vol_down_gap:'Разница цены с меньшим объёмом, ₽',vol_up_gap:'Разница цены с большим объёмом, ₽',shop:'Магазин',sku:'Товар',group_key:'Группа',category:'Категория',color_index_eod:'Цвет индекса',price:'Цена продавца, ₽',delta:'Изменение цены, %',ratio:'Цена к первой продаже',age:'День партии',since_first:'Дней с первой продажи',weekday:'День недели (пн = 0)',cancel:'Доля отмен ранее',premium:'Доля покупателей с Premium',bank:'Доля оплат картой Ozon Банка',lag:'Скидка вчера, %',recent:'Скидка магазина за 28 дней',curve:'Скидка по возрасту партии',idx_ozon_value_eod:'Индекс цены',idx_external_value_eod:'Индекс к другим площадкам',comp_ozon_gap:'Цена к мин. конкуренту на Ozon, %',comp_external_gap:'Цена к мин. конкуренту на других площадках, %',comp_ozon_change:'Мин. цена конкурента на Ozon за сутки, %',comp_external_change:'Мин. цена конкурента на других площадках за сутки, %',ozon_actions:'Акции',stock_available:'Остаток, шт.',stock_clusters:'Кластеры с остатком',ads_expense:'Реклама, ₽',drr_total:'ДРР',position_category:'Позиция',hits_view:'Показы',conv_tocart:'Конверсия',shop_review_avg:'Рейтинг магазина',content_rating:'Контент-рейтинг карточки',product_rating:'Оценка товара',product_reviews:'Отзывов на товар',product_reviews_new:'Новых отзывов за день',local_index:'Локальность',before_action:'До старта акции (1 = да)',presale_days:'Дней продаж до акции',action_days:'Дней подряд в акции',boost:'Буст акции, %',action_share:'Доля продаж по акции',multi:'Доля заказов из нескольких товаров',comp_wb_gap:'Цена к медиане конкурентов WB, %',promo_ratio:'Цена с вашими акциями к цене без них',seller_actions_count_eod:'Ваших акций',elastic_boost:'Эластичный бустинг (1 = да)',pricing_strategy:'Стратегия цен Озона',month_day:'День месяца',curve_jump:'Скачок кривой партии за сутки, п. п.',lag_gap:'Скидка вчера минус кривая вчера, п. п.',old_ratio:'Цена к зачёркнутой',min_ratio:'Цена к минимальной',ads_expense_cpc:'Реклама за клики, ₽',ads_expense_cpo:'Реклама за заказы, ₽',auto_action_enabled_eod:'Автоакции включены',curve_prev:'Кривая партии вчера',background:'Фон Озона: другие товары на карточке в тот же день, %',sale:'Распродажа Озона (1 = да)',ozon_actions_eod:'Акции',shop_ads_1:'Расход магазина на рекламу вчера к среднему',shop_ads_3:'Расход магазина 3 дня назад к среднему',shop_ads_7:'Расход магазина 7 дней назад к среднему',shop_ads_10:'Расход магазина 10 дней назад к среднему',shop_ads_14:'Расход магазина 14 дней назад к среднему',shop_ads_21:'Расход магазина 21 день назад к среднему',shop_gap_prev:'Скидка магазина вчера минус средняя за предыдущие 28 дней, п. п.',shop_ads_sum10:'Расход магазина за 10 дней к 10 дням до них'}
const events={seller_price:'смены цены',buyer_price:'смены цены покупателя',action_in:'входа в акцию',action_out:'выхода из акции',auto_action:'автоакции',price_index:'изменения индекса',cluster_in:'появления в кластере',cluster_out:'ухода из кластера',stock_low:'низкого остатка',ad_campaign:'смены кампании',ad_bid:'смены ставки',card_fail:'сбоя карточки',returns_unchecked:'непроверенных возвратов',cluster_refused:'отказа кластера',clearance:'распродажи',price_reason:'ручной смены цены',other:'ручного события'}
const label=k=>names[k]||(k.startsWith('effect_')?'Прошлый эффект после ':'Дней после ')+(events[k.split('_').slice(1).join('_')]||k.split('_').slice(1).join('_'))
const shopName=s=>data?.shops?.[s]||s
const shopOptions=xs=>[...new Set(xs)].map(x=>'<option value="'+esc(x)+'">'+esc(shopName(x))+'</option>').join('')
const noGroup=g=>!g||/^\d{4}-\d{2}-\d{2}$/.test(g)
const groupName=g=>noGroup(g)?'без группы':g
const table=(head,rows)=>'<div class="scroll"><table><thead><tr>'+head.map(h=>'<th>'+h+'</th>').join('')+'</tr></thead><tbody>'+rows.map(r=>'<tr>'+r.map((c,i)=>'<td'+(i?' class="num"':'')+'>'+c+'</td>').join('')+'</tr>').join('')+'</tbody></table></div>'
const pp=v=>v==null?'—':fmt(v)
function weeksTable(rows,explain){
 if(!rows?.length)return ''
 return table(['Неделя','Штук','Модель',...(explain?['Фон + разница товара']:['Как вчера','По дню партии'])],
  rows.map(r=>['<span'+(r.date_from?'':' class="strong"')+'>'+esc(r.label)+'</span>',fmt(r.units),'<b>'+pp(r.mae)+'</b>',...(explain?[pp(r.base)]:[pp(r.lag),pp(r.curve)])]))
}
const options=(xs,title)=>[...new Set(xs)].map(x=>'<option value="'+esc(x)+'">'+esc(x||title)+'</option>').join('')
function report(d){
 if(!d.last){$('result').innerHTML='<article><h2>Первый расчёт</h2>Нажмите «Обучить сейчас» или «Демо», чтобы посмотреть пример на вымышленных заказах.</article>';return}
 const m=d.metrics
 $('result').innerHTML=(m.preliminary||demo||d.stale?'<div class="notice"><strong>Проверка прогноза · предварительно</strong><br>'+(demo?'Демо на вымышленных заказах. ':'')+(d.stale?'Расчёт устарел. ':'')+'Дней с продажами — '+m.history+', нужно '+d.config.days+'. Выигрыш — '+fmt(m.gain)+'%, нужно '+d.config.gain+'%.</div>':'')+
 '<p>Модель показывает связи, а не причины. Расчёт от '+esc(d.last.started.slice(0,10))+'.</p>'+
 '<article class="picker"><div class="row"><button id="pick" aria-expanded="false"></button>'+
 '<div class="switch modes" role="tablist"><button role="tab" data-mode="advice">Что сделать</button><button role="tab" data-mode="research">Исследование</button><button role="tab" data-mode="explain">Объяснение</button><button role="tab" data-mode="forecast">Прогноз</button><button role="tab" data-mode="ads">Реклама</button><button role="tab" data-mode="price">Цена → скидка</button><button role="tab" data-mode="reaction">Реакция на цену</button></div></div>'+
 '<div id="panel" class="panel" hidden><input id="find" type="search" placeholder="Найти группу, SKU, артикул или название" aria-label="Поиск"><div id="list" class="list"></div><div class="row"><button id="clearSel">Сбросить выбор</button><button id="closeSel" class="primary">Готово</button></div></div>'+
 '<div id="chips" class="chips"></div></article>'+
 '<div id="forecastView"><div id="adsShort"></div><article><h2>Что важнее всего</h2><p><small id="scope"></small></p><div id="bars"></div></article><div id="details"></div>'+
 '<article><h2>Точность · все магазины</h2><small>'+m.test_from+' — '+m.test_to+' · '+m.days+' дн. с продажами · '+m.batches+' партий · '+fmt(m.units)+' шт.</small><div class="cards">'+
 [['Ошибка модели',m.mae],['По дню партии',m.curve],['Как вчера',m.lag]].map(([t,v])=>'<div>'+t+'<br><strong>'+fmt(v)+' п. п.</strong></div>').join('')+'</div>'+
 (d.weeks?.length?'<h3>По неделям</h3><p><small>Каждая неделя проверяется моделью, обученной на всём до её начала. Дни распродаж Озона — отдельной строкой.</small></p>'+weeksTable(d.weeks):'')+
 (m.no_lag!=null?'<p><small>Смещение модели '+signed(m.bias)+' п. п. Без «Скидки вчера» ошибка '+fmt(m.no_lag)+' п. п., без признаков уровня магазина — '+fmt(m.no_shop)+' п. п.'+(m.no_rating!=null?', без рейтинга магазина — '+fmt(m.no_rating)+' п. п.':'')+'</small></p>':'')+
 (m.mae_level!=null?'<p><small>Цель «скидка дня» — ошибка '+fmt(m.mae_level)+' п. п., цель «изменение за сутки» — '+fmt(m.mae_change)+' п. п. Цель меняется в настройках.</small></p>':'')+
 (d.segments?.length?'<details><summary>Точность по срезам</summary>'+table(['Срез','Штук','Модель','Как вчера','По дню партии','Смещение'],d.segments.map(g=>[esc(g.segment),fmt(g.units),fmt(g.mae),fmt(g.lag),fmt(g.curve),signed(g.bias)]))+'<small>Ошибка в п. п., меньше — лучше. Смещение: плюс — модель завышает скидку.</small></details>':'')+'<small>Меньше — лучше. Данные по дню партии есть для '+fmt(m.curve_coverage)+'% штук, за вчера — для '+fmt(m.lag_coverage)+'%. Для пропусков взята средняя скидка магазина за прошлые 28 дней, затем средняя по обучению.</small></article></div>'+
 '<div id="researchView" hidden></div><div id="explainView" hidden></div><div id="adviceView" hidden></div><div id="adsView" hidden></div><div id="priceView" hidden></div><div id="reactionView" hidden></div>'+
 '<article><details id="fillBox"><summary><b>Заполненность признаков</b> <small id="fillSum"></small></summary><p><small>По выбранным товарам (или по всему магазину), доля дней с продажами, где значение есть. Пустой или не меняющийся признак модель оценить не может — его нужно чинить в «Статистике Ozon».</small></p><div id="fill"></div></details></article>'
 if(!demo && d.last.top10){
  const run=d.last
  const lines=['Аналитика Ozon '+d.version+' · '+run.started,
   m.test_from+' — '+m.test_to+' · '+m.units+' шт.',
   m.preliminary||d.stale?'Предварительно — решения не принимать':'Пороги пройдены',
   run.warning,'Ошибка модели '+fmt(m.mae)+' п. п.','По дню партии '+fmt(m.curve)+' п. п.',
   'Как вчера '+fmt(m.lag)+' п. п.','Выигрыш '+fmt(m.gain)+'%',
   m.mae_level!=null?'Цель «скидка дня» '+fmt(m.mae_level)+' п. п. · цель «изменение за сутки» '+fmt(m.mae_change)+' п. п.':'',
   m.bias!=null?'Смещение прогноза '+fmt(m.bias)+' п. п.':'',
   ...(d.weeks||[]).map(w=>'Неделя '+w.label+': модель '+pp(w.mae)+', как вчера '+pp(w.lag)+' п. п.'),
   ...(d.explain_weeks||[]).filter(w=>!w.date_from).map(w=>'Объяснение, '+w.label.toLowerCase()+': модель '+pp(w.mae)+', фон + разница '+pp(w.base)+' п. п.'),
   'Расчёт '+(run.duration??'—')+' с · пик памяти процесса '+(run.peak_mib??'—')+' МиБ',
   'Топ-10 по всем магазинам, средний абсолютный вклад в п. п.',
   ...Object.entries(JSON.parse(run.top10)).map(([k,v],i)=>(i+1)+'. '+label(k)+' — '+fmt(v))]
  const summary=lines.filter(Boolean).join('\n')
  $('forecastView').insertAdjacentHTML('beforeend','<article><details><summary>Отчёт по всем магазинам</summary><pre style="white-space:pre-wrap"></pre></details><button id="copyReport">Скопировать отчёт</button></article>')
  const pre=$('result').querySelector('pre')
  pre.textContent=summary
  $('copyReport').onclick=async()=>{
   try{await navigator.clipboard.writeText(summary);$('copyReport').textContent='Скопировано'}
   catch{pre.parentElement.open=true;$('copyReport').textContent='Выделите и скопируйте текст выше'}
  }
 }
 setupSelection(d)
}
// Опрос сервера. Неудачный ответ его не останавливает: повтор через 2, 4, 8, дальше каждые 10 с, пока сервер не ответит.
let loads=0,fails=0
async function load(){
 clearTimeout(timer)
 const mine=++loads
 let d
 // Результаты, которые уже на странице, сервер второй раз не шлёт (same) — только ход расчёта.
 try{d=await api((demo?'demo':'state')+(data?.token?'?have='+encodeURIComponent(data.token):''))
  if(d.same)d={...data,...d}}
 catch(e){
  if(mine!==loads)return
  $('error').textContent=e.message+'. Повторяю сам, расчёт на сервере от этого не останавливается.'
  timer=setTimeout(load,Math.min(10000,2000*2**fails++))
  return
 }
 if(mine!==loads)return        // уже отправлен более новый запрос
 if(fails){fails=0;$('error').textContent=''}
 if(d.busy)timer=setTimeout(load,1000)
 try{
 data=d
 $('version').textContent='v'+d.version
 $('status').textContent=(demo?'Демо · вымышленные заказы · ':'')+(d.busy?'Идёт расчёт… · ':'')+d.status
 $('run').disabled=$('demo').disabled=d.busy
 $('demo').textContent=demo?'Мои данные':'Демо'
 if(!form.dataset.loaded){for(const [k,v] of Object.entries(d.config))if(form.elements[k])form.elements[k].value=v; form.dataset.loaded=1}
 $('runs').innerHTML=d.runs.map(r=>'<div class="entry">'+esc(r.started.slice(0,16).replace('T',' '))+' · '+({auto:'По расписанию',manual:'Вручную',demo:'Демо'})[r.source]+' · <b>'+({running:'В работе',ok:'Готово',error:'Ошибка'})[r.status]+'</b><br><small>'+esc(r.error||((r.rows??'—')+' строк · '+(r.features??'—')+' признаков · '+(r.duration??'—')+' с'))+(r.peak_mib?' · пик '+fmt(r.peak_mib)+' МиБ':'')+'</small>'+(r.warning?'<p>'+esc(r.warning)+'</p>':'')+'</div>').join('')||'Запусков пока нет'
 const key=(demo?'demo':'real')+':'+(d.last?.id??'')+':'+(d.stale?1:0)
 if(key!==rendered){rendered=key;report(d)}
 if(d.runs[0]?.status==='error' && (d.runs[0].source==='demo')===demo)$('error').textContent='Последний расчёт не удался. См. журнал.'
 liveProgress(d)
 }catch(e){$('error').textContent=e.message}
}
async function post(path,obj){
 $('error').textContent=''
 try{await api(path,obj);await load();return true}catch(e){$('error').textContent=e.message;load()}   // ответ потерялся, а расчёт мог начаться
}
document.querySelectorAll('nav button').forEach(btn=>btn.onclick=()=>{
 document.querySelectorAll('section').forEach(el=>el.hidden=el.id!==btn.dataset.tab)
 document.querySelectorAll('nav button').forEach(el=>el.classList.toggle('on',btn===el))
 load()
})
$('demo').onclick=()=>{demo=!demo;$('error').textContent='';if(demo)post('start',{demo});else load()}
$('run').onclick=()=>post('start',{demo})
form.onsubmit=async e=>{e.preventDefault();if(await post('config',Object.fromEntries(new FormData(form))))document.querySelector('output').textContent='Сохранено. Для обновления выводов запустите обучение.'}
load()

const signed=v=>(v>0?'+':'')+fmt(v)
// Выбор групп и товаров хранится в браузере отдельно для демо и своих данных.
const store=JSON.parse(localStorage.getItem('ozonml-ui')||'{}')
const fresh=()=>({groups:[],skus:[],feature:null,sku:null,report:null,mode:'advice',window:3,focus:'',v09:1,batches:true,v0181:1})
// Недостающие поля сохранённого выбора (из старых версий) берутся по умолчанию.
const view=()=>{const k=demo?'demo':'real',v=store[k]??=fresh();for(const[f,d]of Object.entries(fresh()))if(!(f in v))v[f]=['v09','v0181'].includes(f)?0:d;return v}
const remember=()=>localStorage.setItem('ozonml-ui',JSON.stringify(store))
let token=0,pending,current=null,drawChange=()=>{}
function setupSelection(d){
 const ui=view()
 // С 0.9.0 главный экран — «Что сделать».
 if(!ui.v09){ui.mode='research';ui.v09=1;remember()}
 // С 0.18.1 по умолчанию — все товары, вместе с партиями.
 if(!ui.v0181){ui.batches=true;ui.v0181=1;remember()}
 const shops=[...new Set(d.catalog.map(i=>i.shop))]
 if(!shops.length){$('bars').textContent='Нет строк проверки. Обучите модель заново.';return}
 if(!shops.includes(ui.shop))Object.assign(ui,{shop:shops[0],groups:[],skus:[]})
 $('shop').innerHTML=shopOptions(shops);$('shop').hidden=false
 $('shop').value=ui.shop
 $('shop').onchange=()=>{Object.assign(ui,{shop:$('shop').value,groups:[],skus:[]});remember();drawList();refresh()}
 $('pick').onclick=()=>{const open=$('panel').hidden;$('panel').hidden=!open;$('pick').setAttribute('aria-expanded',open);if(open)$('find').focus()}
 $('closeSel').onclick=()=>{$('panel').hidden=true;$('pick').setAttribute('aria-expanded',false)}
 $('clearSel').onclick=()=>{ui.groups=[];ui.skus=[];remember();drawList();refresh()}
 $('find').oninput=drawList
 document.querySelectorAll('.modes button').forEach(b=>b.onclick=()=>{ui.mode=b.dataset.mode;remember();showMode();refresh()})
 showMode()
 $('list').onchange=e=>{
  const box=e.target,list=box.dataset.kind==='g'?ui.groups:ui.skus
  const at=list.indexOf(box.value)
  if(box.checked&&at<0)list.push(box.value);if(!box.checked&&at>=0)list.splice(at,1)
  remember();drawChips();clearTimeout(pending);pending=setTimeout(refresh,250)
 }
 $('chips').onclick=e=>{
  const b=e.target.closest('button');if(!b)return
  const list=b.dataset.kind==='g'?ui.groups:ui.skus
  list.splice(list.indexOf(b.dataset.v),1);remember();drawList();refresh()
 }
 drawList();refresh()
}
function showMode(){
 const ui=view()
 if(!['research','advice','explain','forecast','ads','price','reaction'].includes(ui.mode))ui.mode='advice'
 $('researchView').hidden=ui.mode!=='research'
 $('forecastView').hidden=ui.mode!=='forecast';$('explainView').hidden=ui.mode!=='explain';$('adviceView').hidden=ui.mode!=='advice';$('adsView').hidden=ui.mode!=='ads';$('priceView').hidden=ui.mode!=='price';$('reactionView').hidden=ui.mode!=='reaction'
 document.querySelectorAll('.modes button').forEach(b=>{const on=b.dataset.mode===ui.mode;b.classList.toggle('on',on);b.setAttribute('aria-selected',on)})
}
const product=i=>[i.sku,i.offer_id,i.name].filter(Boolean).join(' · ')
const explained=()=>new Set((data.explained||[]).filter(e=>e.shop===view().shop).map(e=>e.sku))
// Ручные группы — первыми, затем остальные по алфавиту; автоключи-даты и товары без группы — в конце.
function drawList(){
 const ui=view(),q=$('find').value.trim().toLowerCase()
 const items=data.catalog.filter(i=>i.shop===ui.shop),cards=explained()
 const manual=new Set((data.groups||[]).filter(g=>g.shop===ui.shop&&g.manual).map(g=>g.grp))
 const groups=[...new Set(items.filter(i=>!noGroup(i.grp)).map(i=>i.grp))].sort((a,b)=>(manual.has(b)-manual.has(a))||a.localeCompare(b,'ru'))
 const loose=items.filter(i=>noGroup(i.grp))
 const line=i=>'<label class="sku"><input type="checkbox" data-kind="s" value="'+esc(i.sku)+'"'+(ui.skus.includes(i.sku)?' checked':'')+'> <span>'+esc(product(i))+(cards.has(i.sku)?' <span class="tag">карточка</span>':'')+'</span> <small>'+fmt(i.units)+' шт.</small></label>'
 $('list').innerHTML=groups.map(g=>{
  const own=items.filter(i=>i.grp===g)
  const hitGroup=!q||g.toLowerCase().includes(q)
  const shown=hitGroup?own:own.filter(i=>product(i).toLowerCase().includes(q))
  if(!shown.length)return ''
  const units=own.reduce((a,i)=>a+i.units,0)
  return '<div class="grp"><label><input type="checkbox" data-kind="g" value="'+esc(g)+'"'+(ui.groups.includes(g)?' checked':'')+'> <b>'+esc(g)+'</b>'+(manual.has(g)?' <span class="tag">вручную</span>':'')+' <small>'+own.length+' тов. · '+fmt(units)+' шт.</small></label>'+shown.map(line).join('')+'</div>'
 }).join('')+(()=>{const shown=loose.filter(i=>!q||product(i).toLowerCase().includes(q)||'без группы'.includes(q));return shown.length?'<div class="grp"><small>Без группы</small>'+shown.map(line).join('')+'</div>':''})()||'<p>Ничего не найдено</p>'
 drawChips()
}
function drawChips(){
 const ui=view(),n=ui.groups.length+ui.skus.length
 $('pick').textContent=n?'Выбрано: '+(ui.groups.length?ui.groups.length+' гр.':'')+(ui.groups.length&&ui.skus.length?', ':'')+(ui.skus.length?ui.skus.length+' тов.':'')+' ▾':'Все группы и товары ▾'
 const names=Object.fromEntries(data.catalog.filter(i=>i.shop===ui.shop).map(i=>[i.sku,product(i)]))
 $('chips').innerHTML=ui.groups.map(g=>'<button class="chip" data-kind="g" data-v="'+esc(g)+'" title="Убрать">Группа: '+esc(groupName(g))+' ×</button>').join('')+
  ui.skus.map(k=>'<button class="chip" data-kind="s" data-v="'+esc(k)+'" title="Убрать">Товар: '+esc(names[k]||k)+' ×</button>').join('')
}
async function refresh(){
 const ui=view(),mine=++token
 $('scope').textContent='Считаю…'
 try{
  if(ui.mode==='research'){
   $('fillBox').parentElement.hidden=true
   $('researchView').innerHTML='<article id="researchWait"></article>'
   const report=await pgWait($('researchWait'),'Загружаю исследование',api('research',{demo,shop:ui.shop,groups:ui.groups,skus:ui.skus}),shopName(ui.shop))
   if(mine===token)renderStudy(report)
   return
  }
  $('fillBox').parentElement.hidden=false
  const r=await pgWait($('bars'),'Считаю вклад факторов',api('explore',{demo,shop:ui.shop,groups:ui.groups,skus:ui.skus,feature:ui.feature}),shopName(ui.shop))
  if(mine!==token)return
  current=r
  const n=ui.groups.length+ui.skus.length
  $('scope').textContent=(n?'Выбранные группы и товары':'Весь магазин «'+shopName(ui.shop)+'»')+' · '+fmt(r.units)+' шт. за период проверки · средний вклад по модулю, п. п.'
  const used=r.items.filter(i=>i.magnitude>0),unused=r.items.filter(i=>!(i.magnitude>0))
  $('bars').innerHTML=used.slice(0,10).map(i=>'<div class="factor"><div class="row"><span>'+esc(label(i.feature))+' <small>'+esc(i.direction)+(i.filled<99.5?' · заполнено '+fmt(i.filled)+'%':'')+'</small></span><b>'+fmt(i.magnitude)+'</b></div><div class="track"><div style="width:'+100*i.magnitude/used[0].magnitude+'%"></div></div></div>').join('')+(unused.length?'<details><summary>Не используются моделью: '+unused.length+'</summary><small>'+unused.map(i=>esc(label(i.feature))+' — заполнено '+fmt(i.filled)+'%').join(' · ')+'</small><p><small>Модель не нашла в этих факторах ничего, чего нет в остальных, или значения пустые и не меняются.</small></p></details>':'')||'Нет продаж в выбранном за период проверки'
  renderDetails(r)
  drawFill(r.fill||[])
  if(ui.mode==='explain'){
   $('explainView').innerHTML='<article id="explainWait"></article>'
   const x=await pgWait($('explainWait'),'Считаю, что повлияло',api('explain',{demo,shop:ui.shop,groups:ui.groups,skus:ui.skus,window:ui.window,batches:!!ui.batches}),shopName(ui.shop))
   if(mine===token)renderExplain(x)
   if(ui.skus.length){
    const r=await api('ads',{demo,shop:ui.shop,groups:[],skus:ui.skus})
    if(mine===token&&r.cards.length)$('explainView').insertAdjacentHTML('beforeend','<article>'+adsCards(r)+'</article>')
   }
  }
  if(ui.mode==='ads'){
   $('adsView').innerHTML='<article id="adsWait"></article>'
   const r=await pgWait($('adsWait'),'Считаю рекламу',api('ads',{demo,shop:ui.shop,groups:ui.groups,skus:ui.skus}),shopName(ui.shop))
   if(mine===token)renderAds(r)
  }
  if(ui.mode==='forecast'){
   api('ads',{demo,shop:ui.shop,groups:[],skus:[]}).then(r=>{if(mine===token)$('adsShort').innerHTML='<article><h2>Скидки магазина и реклама</h2>'+jumpPanel(r.jumps)+adsForecast(r)+'<p><small>Подробно — во вкладке «Реклама».</small></p></article>'}).catch(e=>{$('adsShort').innerHTML=''})
  }
  if(ui.mode==='advice'){
   $('adviceView').innerHTML='<article id="adviceWait"></article>'
   const a=await pgWait($('adviceWait'),'Подбираю советы',api('advice',{demo,shop:ui.shop,groups:ui.groups,skus:ui.skus}),shopName(ui.shop))
   if(mine===token)renderAdvice(a)
   api('price',{demo,shop:ui.shop,groups:[],skus:[]}).then(p=>{if(mine===token)$('adviceView').insertAdjacentHTML('beforeend',priceLevers(p))}).catch(()=>{})
  }
  if(ui.mode==='price'){
   $('priceView').innerHTML='<article id="priceWait"></article>'
   const p=await pgWait($('priceWait'),'Считаю «Цена → скидка»',api('price',{demo,shop:ui.shop,groups:ui.groups,skus:ui.skus}),shopName(ui.shop))
   if(mine===token)renderPrice(p)
  }
  if(ui.mode==='reaction'){
   $('reactionView').innerHTML='<article id="reactionWait"></article>'
   const p=await pgWait($('reactionWait'),'Открываю «Реакция на цену»',api('reaction',{demo,shop:ui.shop,groups:[],skus:[]}),shopName(ui.shop))
   if(mine===token)renderReaction(p)
  }
 }catch(e){if(mine===token){$('scope').textContent=e.message;if(ui.mode!=='forecast')$(ui.mode+'View').innerHTML='<article><p>'+esc(e.message)+'</p></article>'}}
}
function drawFill(rows){
 const bad=rows.filter(r=>r.note&&r.note.includes('модель не может'))
 $('fillSum').textContent=rows.length?(bad.length?'· не собирается или не меняется: '+bad.length+' из '+rows.length:'· все признаки заполнены'):''
 $('fill').innerHTML=rows.length?table(['Признак','Заполнено','Разных значений','Данные с','Что значит'],
  rows.map(r=>[esc(label(r.feature)),fmt(r.pct)+'%',fmt(r.distinct),esc(r.first||'—'),r.note?'<span class="'+(r.note.includes('модель не может')?'warn':'muted')+'">'+esc(r.note)+'</span>':'']))+'<small>«Разных значений» — наибольшее у одного товара. Дни — только дни с продажами.</small>':'<p>Нет данных</p>'
}
function inSelection(row){
 const ui=view()
 return row.shop===ui.shop&&(!ui.groups.length&&!ui.skus.length||ui.groups.includes(row.grp)||ui.skus.includes(row.sku))
}
function renderDetails(r){
 const ui=view(),d=data
 const changes=d.changes.filter(inSelection),predictions=d.predictions.filter(inSelection)
 const skus=[...new Set([...changes,...predictions].map(p=>p.sku))].sort()
 if(!$('feature')){
  $('details').innerHTML='<article><div class="row"><h2>Как скидка зависит от фактора</h2><select id="feature" aria-label="Фактор"></select></div><p><small>Слева от нуля фактор снижает оценку модели, справа — повышает. Рядом указана фактическая скидка.</small></p><div id="chart"></div></article>'+
  '<article><div class="row"><h2>Почему изменилась скидка вчера</h2><select aria-label="Товар" id="sku"></select></div><div id="change"></div><div id="future"></div></article>'+
  '<article><h2>Скачать отчёт</h2><p><small>По группам и товарам, выбранным выше. Если ничего не выбрано — по всему магазину. Файл CSV открывается в Excel. В нём также проверка по неделям, заполненность признаков, объяснение и «до и после» для товаров на одной карточке.</small></p>'+
  '<label class="inline"><input type="checkbox" id="separate" checked> Каждая группа и товар отдельно</label> <label class="inline"><input type="checkbox" id="together" checked> Всё выбранное вместе</label>'+
  '<details><summary id="fsum"></summary><div class="row start"><button id="fAll">Все</button><button id="fTop">Топ-10</button><button id="fNone">Снять все</button></div><div id="flist" class="flist"></div></details>'+
  '<button id="download" class="primary">Скачать отчёт</button> <small id="dlstate"></small></article>'
  $('feature').onchange=async()=>{
   ui.feature=$('feature').value;remember()
   const mine=++token
   try{const x=await api('explore',{demo,shop:ui.shop,groups:ui.groups,skus:ui.skus,feature:ui.feature});if(mine===token){current=x;drawChart(x)}}
   catch(e){$('chart').textContent=e.message}
  }
  $('sku').onchange=()=>{ui.sku=$('sku').value;remember();drawChange()}
  $('flist').onchange=()=>{ui.report=[...$('flist').querySelectorAll('input:checked')].map(i=>i.value);remember();drawFeatures()}
  $('fAll').onclick=()=>{ui.report=current.items.map(i=>i.feature);remember();drawFeatures()}
  $('fTop').onclick=()=>{ui.report=null;remember();drawFeatures()}
  $('fNone').onclick=()=>{ui.report=[];remember();drawFeatures()}
  $('download').onclick=()=>downloadReport('dlstate')
 }
 $('feature').innerHTML=r.items.map(i=>'<option value="'+esc(i.feature)+'">'+esc(label(i.feature))+(i.magnitude>0?'':' — не используется')+'</option>').join('')
 if(r.feature)$('feature').value=r.feature
 drawChart(r)
 $('sku').innerHTML=options(skus.map(k=>k))
 const names=Object.fromEntries(d.catalog.filter(i=>i.shop===ui.shop).map(i=>[i.sku,product(i)]))
 for(const o of $('sku').options)o.textContent=names[o.value]||o.value
 if(skus.includes(ui.sku))$('sku').value=ui.sku
 drawChange=()=>{
  const sku=$('sku').value,a=changes.filter(c=>c.sku===sku),c0=a[0]
  $('change').innerHTML=!skus.length?'<p>Нет товаров в выбранном.</p>':!c0?'<p>Нет продаж с известной оплатой за оба дня.</p>':
  '<p>'+esc(c0.day)+' к предыдущему дню · факт <b>'+signed(c0.actual)+' п. п.</b></p><p>Модель объясняет '+signed(c0.estimated)+' п. п. Остаток '+signed(c0.actual-c0.estimated)+' п. п.</p>'+
  a.filter(c=>Math.abs(c.effect)>=0.005).map(c=>'<div class="entry row"><span>'+esc(label(c.feature))+'<br><small>'+esc(c.old_value)+' → '+esc(c.new_value)+'</small></span><b>'+signed(c.effect)+' п. п.</b></div>').join('')
  const future=predictions.filter(p=>p.sku===sku)
  $('future').innerHTML=future.length?'<h2>Ожидаемая скидка</h2><div class="cards">'+future.map(p=>'<div>'+esc(p.date_msk)+'<br><strong>'+fmt(p.discount_pct)+'%</strong></div>').join('')+'</div><small>При последней известной цене продавца. На второй день вместо вчерашней скидки используется прогноз на первый. Точность этих прогнозов отдельно не проверялась.</small>':''
 }
 drawChange()
 drawFeatures()
}
function drawChart(r){
 const points=r.bins
 const max=Math.max(...points.map(p=>Math.abs(p.effect)),0.001)
 $('chart').innerHTML=points.map(p=>{
  const width=Math.abs(p.effect)*50/max
  return '<div class="bin"><span>'+esc(p.label)+'<br><small>'+fmt(p.units)+' шт.</small></span><div class="axis"><i style="background:'+(p.effect<0?'#c2683c':'#109576')+';left:'+(p.effect<0?50-width:50)+'%;width:'+width+'%"></i></div><span>'+signed(p.effect)+' п. п.<br><small>Факт '+fmt(p.discount)+'%</small></span></div>'
 }).join('')||'Нет значений за период проверки'
}
function chosenFeatures(){
 const ui=view(),all=current.items.map(i=>i.feature)
 return ui.report===null?all.slice(0,10):ui.report.filter(f=>all.includes(f))
}
function drawFeatures(){
 const picked=chosenFeatures()
 $('flist').innerHTML=current.items.map(i=>'<label class="inline"><input type="checkbox" value="'+esc(i.feature)+'"'+(picked.includes(i.feature)?' checked':'')+'> '+esc(label(i.feature))+'</label>').join('')
 $('fsum').textContent='Факторы: '+(view().report===null?'топ-10':'выбрано '+picked.length)
}
async function downloadReport(state){
 const ui=view(),features=chosenFeatures(),note=$(state)
 note.textContent=''
 try{
  const r=await pgWait(note,'Готовлю отчёт',fetch('/api/report',{method:'POST',headers:{'X-Ozon-ML':'1'},body:JSON.stringify({demo,shop:ui.shop,groups:ui.groups,skus:ui.skus,features,window:ui.window,batches:!!ui.batches,
   labels:Object.fromEntries(current.items.map(i=>[i.feature,label(i.feature)])),separate:$('separate').checked,together:$('together').checked})}))
  if(!r.ok)throw Error((await r.json()).error||'Ошибка запроса')
  const a=document.createElement('a')
  a.href=URL.createObjectURL(await r.blob())
  const lat={А:'A',В:'B',Е:'E',К:'K',М:'M',Н:'H',О:'O',Р:'P',С:'C',Т:'T',Х:'X'}
  a.download='ozon_ml_'+[...shopName(ui.shop)].map(c=>/[\w-]/.test(c)?c:lat[c.toUpperCase()]||'_').join('')+'_'+data.last.started.slice(0,10)+'.csv'
  document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(a.href),1000)
  note.textContent=''
 }catch(e){note.textContent=e.message}
}

// Режим «Реклама»: расходы магазина, ДРР и скидки остальных товаров. Прошлое описывается, прогноз — с проверкой.
const dm=s=>s?s.slice(8,10)+'.'+s.slice(5,7):'—'
const pc=v=>v==null?'—':Math.round(100*v)+'%'
const pps=v=>v==null?'—':signed(Math.round(v*100)/100)
function jumpPanel(j){
 if(!j?.forecasts?.length)return ''
 const title='<h2>Скачки скидки магазина · три дня</h2>'
 const rows=j.forecasts.map(f=>[dm(f.day),f.status?esc(f.status):pps(f.change),
  ...[3,5,10].map(t=>pc(f.thresholds.find(x=>x.threshold===t)?.probability)),fmt(f.dates)])
 const scores=j.forecasts.flatMap(f=>f.thresholds.map(t=>[dm(f.day),'+'+t.threshold,fmt(t.events),
  t.brier.toFixed(4),t.base_brier.toFixed(4),esc(t.status)]))
 const errors=j.forecasts.filter(f=>!f.status).map(f=>[dm(f.day),fmt(f.mae),fmt(f.baseline),f.jump_mae==null?'—':fmt(f.jump_mae)])
 const events=j.events.slice().reverse().map(e=>[esc(e.day),pps(e.change),e.sale?'да':'—',
  ...['spend','drr','revenue','price','units'].map(k=>pps(e.values[k+'_7']))])
 const names={spend:'Расход, %',drr:'ДРР, п. п.',revenue:'Выручка, %',price:'Цена за день, %',units:'Штуки, %'}
 const comparison=j.comparisons.map(c=>{
  const [key,n]=c.factor.split('_')
  return ['+'+c.threshold,n,names[key],fmt(c.events),pps(c.before),fmt(c.controls),pps(c.normal)]
 })
 return title+'<p>Эксперимент. Медиана суточных изменений по сопоставимым SKU в п. п. Каждый день сравнивается с предыдущим. Прочерк означает нехватку данных.</p>'+
  table(['Дата','Изменение','≥ +3','≥ +5','≥ +10','Дат проверки'],rows)+
  (scores.length?'<details><summary>Проверка прогноза на следующих неделях</summary><p>Ошибка величины в п. п. по сравнению с нулевым изменением. Скачок — рост от 3 п. п.</p>'+
   table(['Дата прогноза','Ошибка','Без изменения','При скачках'],errors)+
   '<p>Ошибка вероятности по Брайеру. Меньше — лучше. Для сравнения взята частота на обучении. Публикуем вероятность при наличии хотя бы пяти событий и пяти остальных дней на проверке.</p>'+
   table(['Дата','Порог','Событий','Модель','Частота','Итог'],scores)+'</details>':'')+
  '<details><summary>Что предшествовало скачкам ('+events.length+')</summary>'+
  '<p>Семь дней до скачка к предыдущим семи. ДРР по суммам. Цена — среднее дневных медиан изменения цены продавца по одинаковым SKU. Все окна доступны в CSV.</p>'+
  (events.length?table(['Дата','Рост, п. п.','Распродажа','Реклама, %','ДРР, п. п.','Выручка, %','Цена, %','Штуки, %'],events):'<p>Скачков не найдено.</p>')+
  (comparison.length?'<p>Медианы вне распродаж при пяти и более наблюдениях в обеих группах. Обычные дни — рост меньше 3 п. п. Связь требует проверки экспериментом.</p>'+
   table(['Порог','Дней в окне','Показатель','Скачков','До скачка','Обычных дней','Обычно'],comparison):'')+'</details>'
}
function adsForecast(r){
 const f=r.forecast||{},c=r.check||{}
 return (f.status?'<p>Прогноз на '+dm(f.day)+': '+esc(f.status)+'.</p>':
  '<p><b>Прогноз на '+dm(f.day)+'</b> <span class="tag">отдельная модель рекламы</span><br>Изменение скидки магазина (медиана по сопоставимым SKU к вчера): <b>'+pps(f.change)+' п. п.</b>, вероятность скачка от +'+fmt(r.jump)+' п. п. — <b>'+pc(f.prob)+'</b>.<br><small>'+esc(r.models_names[f.model])+(f.lag?' · лаг '+f.lag+' дн. выбран на обучении':'')+' · на проверке ошибка '+fmt(f.mae)+' п. п. на '+f.dates+' датах, Brier '+fmt(f.brier)+' (по обычной частоте '+fmt(f.base_brier)+')</small></p>')+
  '<p><small>'+esc(c.verdict||'')+'</small></p>'
}
function adsCards(r){
 return r.cards.map(c=>{
  const rows=c.rows.slice(-14).reverse()
  return '<h2>Чем товар отличается от остальных · '+esc(c.sku)+'</h2><p><small>Описание прошлого. Своё изменение скидки к вчера, общий фон остальных (медиана, без него и без его группы), разница сверх фона; свой расход и расход остальных.</small></p>'+
   table(['День','Своё, п. п.','Фон без него','Фон без группы','Сверх фона','Свой расход','Остальные','Прирост магазина','Его вклад'],
    rows.map(x=>[dm(x.day)+(x.elevated?' <span class="tag">всплеск</span>':''),pps(x.change),pps(x.background)+' <small>'+x.n+' SKU</small>',pps(x.background_group),'<b>'+pps(x.excess)+'</b>',rub(x.spend),rub(x.others),rub(x.delta),rub(x.sku_delta)+(x.share!=null?' ('+pc(x.share)+')':'')+(x.note?'<br><small>'+esc(x.note)+'</small>':'')]))
 }).join('')
}
function renderAds(r){
 const lag=r.lag_table||[],eps=(r.episodes||[]).slice(-8).reverse(),m=r.check?.models||{}
 const head='<p><small>Расход — сумма по SKU из витрины «Статистики» (ads_expense, иначе CPC + CPO), московские сутки. '+esc(r.drr_note)+'. Выручка: '+esc(r.revenue_note)+'. Изменение скидки — SKU к себе вчера при '+r.min_units+'+ оплаченных шт. в оба дня'+(r.min_units<5?' (демо: порог 1 шт.)':'')+', затем медиана по '+r.min_skus+'+ сопоставимым SKU. Повышенный день — расход от '+Math.round(r.elevated*100)+'% среднего за 7 предыдущих дней.</small></p>'
 if(!r.spend_known){$('adsView').innerHTML=jumpPanel(r.jumps)+'<article><h2>Реклама магазина</h2><p>В витрине нет расходов на рекламу — разбор невозможен.</p>'+head+'</article>';return}
 const out=r.outlook||[]
 $('adsView').innerHTML='<article>'+jumpPanel(r.jumps)+'</article><article><h2>Чего ждать от скидок в магазине в целом</h2>'+adsForecast(r)+
  (out.length?'<h3>Даты после последних всплесков <span class="tag">описание прошлого</span></h3><ul>'+out.map(o=>'<li>'+dm(o.day)+' — через '+o.lag+' дн. после всплеска '+dm(o.episode)+': раньше скачок в '+pc(o.rate)+' случаев, в обычные дни '+pc(o.base_rate)+(o.status?' · '+esc(o.status):'')+'</li>').join('')+'</ul>':'')+head+'</article>'+
  (r.cards?.length?'<article>'+adsCards(r)+'</article>':'')+
  '<article><h2>Повышение расходов → скидки остальных: через сколько дней</h2><p><small>Описание прошлого, не причина. «Скачок» — медиана изменения скидки остальных товаров от +'+fmt(r.jump)+' п. п.; товар с основным приростом расхода и его группа исключены из результата, их расход остаётся во входе. Контроль — товары, у которых своя реклама в тот день была стабильной (±20%). Одна дата магазина — одно наблюдение; эпизод — соседние повышенные дни вместе.</small></p>'+
  table(['Лаг','Повышенных дат','Скачок после','В остальные даты','Среднее после / обычно','Эпизоды: со скачком / ожидаемо','Контроль','Вне распродаж','Постепенно','Статус'],
   lag.map(x=>['<b class="nowrap">'+x.lag+' дн.</b>',x.all.dates,'<b>'+pc(x.all.rate)+'</b>',pc(x.all.base_rate)+' <small>из '+x.all.other_dates+'</small>',pps(x.all.mean)+' / '+pps(x.all.base_mean),x.episodes.hits+' из '+x.episodes.known+' / '+pc(x.episodes.expected),pc(x.control.rate)+' / '+pc(x.control.base_rate),pc(x.ordinary.rate)+' / '+pc(x.ordinary.base_rate),pps(x.gradual.mean),esc([x.status,x.note].filter(Boolean).join('; ')||'—')]))+
  '</article><article><h2>Эпизоды</h2><p><small>Последовательность событий и возможные объяснения. Порядок событий внутри одних суток не установить.</small></p>'+
  (eps.length?eps.map(e=>'<details><summary><b>'+dm(e.start)+(e.end!==e.start?'–'+dm(e.end):'')+'</b> · '+esc(e.kind)+(e.main?' · '+esc(e.main):'')+(e.sale?' <span class="tag">распродажа</span>':'')+'</summary><p>'+e.lines.map(esc).join('<br>')+'</p><p><small>Возможные объяснения:</small></p><ul>'+e.explanations.map(x=>'<li><small>'+esc(x)+'</small></li>').join('')+'</ul></details>').join(''):'<p>Повышенных дней не было.</p>')+
  '</article><article><h2>Добавляет ли реклама точность</h2><p><small>Скользящая проверка: каждая из '+(r.check.weeks||[]).length+' последних недель — моделями, обученными на всём до неё; лаг выбирается только на обучении. Все модели — на одних и тех же датах. Brier — точность вероятности скачка, меньше — лучше.</small></p>'+
  table(['Модель','Дат','Ошибка, п. п.','Вне распродаж','Brier','Brier по обычной частоте','Ложных срабатываний','Пойманных скачков','Недель лучше А'],
   Object.entries(m).map(([k,x])=>[esc(r.models_names[k]),x.status?esc(x.status):x.dates,x.status?'':'<b>'+fmt(x.mae)+'</b>',x.mae_ordinary==null?'—':fmt(x.mae_ordinary),x.brier==null?'—':fmt(x.brier),x.base_brier==null?'—':fmt(x.base_brier),x.false_alarms??'—',x.caught==null?'—':x.caught+' из '+x.jumps,x.weeks_better??'—']))+
  '<p>'+esc(r.check.verdict||'')+'</p>'+Object.entries(r.parts||{}).map(([k,v])=>'<p><small>Только '+(k==='cards'?'постоянные карточки':'партии')+': '+esc(v)+'</small></p>').join('')+
  (r.sku_check&&!r.sku_check.status?'<p><small>Модель SKU: по одному общему фону ошибка '+fmt(r.sku_check.background)+' п. п., со своими расходами и расходами остальных — '+fmt(r.sku_check.with_spend)+' п. п.</small></p>':'')+
  '</article><article><h2>Обратный порядок</h2><p><small>Не растут ли скидки или заказы раньше расходов: как часто после скачка скидок (или роста заказов от 20%) через N дней был повышенный расход. «Оплата за заказ» растёт вместе с заказами.</small></p>'+
  table(['Через','После скачка скидок','Без скачка','После роста заказов','Без роста'],(r.reverse||[]).map(x=>[x.lag+' дн.',pc(x.jump.rate)+' <small>из '+x.jump.dates+'</small>',pc(x.jump.base_rate),pc(x.orders.rate),pc(x.orders.base_rate)]))+
  '</article><article><details><summary><b>Расходы и скидки по дням</b></summary>'+
  table(['День','Расход по SKU','Итог кампаний','Не распределено','Выручка','ДРР','Среднее 7 дн.','Изменение скидки','SKU'],(r.daily||[]).slice(-30).reverse().map(x=>[dm(x.day)+(x.elevated?' <span class="tag">повышен</span>':'')+(x.sale?' <span class="tag">распродажа</span>':''),rub(x.spend),rub(x.campaigns),rub(x.unallocated),rub(x.revenue),x.drr==null?'—':fmt(x.drr)+'%',rub(x.base),pps(x.y),x.n]))+
  '<small>«Не распределено» — итог кампаний (в нём баннеры) минус сумма по SKU; в анализ не добавляется, чтобы не считать дважды.</small></details></article>'
}

// Режим «Объяснение»: товары на одной карточке, фон Озона, «до и после».
function renderExplain(x){
 const ui=view(),d=data
 const names=Object.fromEntries(d.catalog.filter(i=>i.shop===ui.shop).map(i=>[i.sku,product(i)]))
 const head='<div class="notice soft"><strong>Объяснение: использует данные того же дня, для прогноза не годится.</strong><br><small>Фон Озона — средняя скидка других товаров на одной карточке в тот же день: так распродажи и общие движения не приписываются случайным факторам. Партии и своя группа в фон не входят: иначе он забирал бы «День партии» и общую цену группы. «Скидка вчера», кривая партии и прошлые эффекты сюда не входят.</small></div>'
 const toggle='<label class="toggle"><input type="checkbox" id="batchToggle"'+(x.batches?' checked':'')+'> Товары партиями</label>'
 const skipped=(x.hidden.length?'<p><small>Идут партиями и сейчас скрыты: '+x.hidden.slice(0,12).map(k=>esc(names[k]||k)).join(', ')+(x.hidden.length>12?' и ещё '+(x.hidden.length-12):'')+'. Включите «Товары партиями», чтобы объяснить их отдельной моделью с «Днём партии». </small><button id="addCards">Объяснять как товары на карточке</button> <small id="addState"></small></p>':'')+
  (x.skipped.length?'<p><small>Нет в объяснении (мало продаж): '+x.skipped.map(k=>esc(names[k]||k)).join(', ')+'.</small></p>':'')
 if(!x.products.length){
  $('explainView').innerHTML='<article>'+head+'<div class="row"><h2>Нет товаров на одной карточке</h2>'+toggle+'</div><p>'+(ui.groups.length||ui.skus.length?'В выбранном только товары партиями (карты, флешки). Включите «Товары партиями» — для них останутся «День партии», фон Озона и распродажи.':'В магазине нет товаров на одной карточке с продажами.')+'</p>'+skipped+'</article>'
  bindToggle();bindAdd(x);return
 }
 if(!x.products.some(p=>p.sku===ui.focus))ui.focus=x.products.length===1?x.products[0].sku:''
 const focus=x.products.find(p=>p.sku===ui.focus)
 const items=focus?focus.items:x.items,level=focus?focus.level:x.level
 const events=focus?focus.events:x.events,cases=x.cases.filter(c=>!focus||c.sku===focus.sku)
 const series=focus?focus.series:combine(x.products)
 const weak=x.products.filter(p=>p.preliminary)
 const used=items.filter(i=>i.magnitude>0)
 const lots=focus?(focus.batch?[focus]:[]):x.products.filter(p=>p.batch),onlyLots=lots.length&&lots.length===(focus?1:x.products.length)
 const curve=focus?focus.curve:x.curve,nLots=Math.max(0,...(curve?.rows||[]).map(r=>r.batches))
 $('explainView').innerHTML='<article>'+head+'<div class="row">'+toggle+'</div>'+skipped+
  (onlyLots?'<p class="notice soft"><b>Товары партиями: главный фактор — День партии.</b> <small>Отдельная модель по всей жизни партий: «День партии», «Дней с первой продажи», фон Озона, распродажи и разница цены с соседними объёмами группы. «Скидка вчера», кривая партии и прошлые эффекты не входят.</small></p>':'')+
  '<div class="row"><h2>От чего зависит скидка</h2><select id="focus" aria-label="Товар"><option value="">Все выбранные ('+x.products.length+')</option>'+x.products.map(p=>'<option value="'+esc(p.sku)+'">'+esc(names[p.sku]||p.sku)+'</option>').join('')+'</select></div>'+
  (weak.length&&(!focus||focus.preliminary)?'<p class="warn"><b>Предварительно</b> — '+(focus?'':weak.map(p=>esc(names[p.sku]||p.sku)).join(', ')+': ')+'меньше '+x.min_days+' дней с продажами или меньше '+x.min_events+' чистых случаев ни по одному типу событий (у партий — меньше '+x.min_batch_days+' дней).</p>':'')+
  '<p><small>'+(focus?focus.days+' дн. с продажами · ':'')+'средний вклад по модулю за '+(onlyLots?'всю жизнь партий':lots.length?'последние 120 дней (у партий — всю жизнь)':'последние 120 дней')+', п. п. Уровень самого товара (SKU, магазин) — '+fmt(level)+' п. п., в список не входит.</small></p>'+
  (used.length?leverBars(used):'<p>Модель не нашла связей.</p>')+
  '</article>'+(lots.length&&curve?.rows?.length?'<article><h2>День партии'+(nLots>1?' · общая кривая '+nLots+' парт.':'')+'</h2><div class="legend"><span class="l6">Вклад дня партии</span><span class="l1">Скидка</span><span class="l5">День распродажи</span></div><div id="curve"></div><p><small>Жирная линия — вклад «Дня партии» по модели от средней скидки выбранного: та же партия без влияния цены, фона и распродаж. Тонкая — средняя по штукам скидка выбранных партий по дню от старта акции, без дней распродаж. Дни 11.11, «Чёрной пятницы» и других распродаж из настроек — отдельными точками: их вклад модель относит к распродаже, а не ко дню партии.</small></p></article>':'')+
  '<article><h2>Скидка по дням</h2><div class="legend"><span class="l1">Скидка товара</span><span class="l2">Фон Озона</span><span class="l3">Оценка модели</span><span class="l4">Распродажа</span></div><div id="plot"></div></article>'+
  '<article><div class="row"><h2>До и после событий</h2><div class="switch small"><button data-w="3">± 3 дня</button><button data-w="7">± 7 дней</button></div></div>'+
  '<p><small>Скидка за '+x.window+' дн. до и после, день события не берётся. Эффект = изменение скидки товара − изменение фона Озона. Если в окне есть другое событие товара или распродажа — случай «смешано» и в итог не идёт.</small></p>'+
  (events.length?table(['Событие','Случаев','Медиана, п. п.','Разброс, п. п.'],events.map(e=>[esc(e.name)+(e.preliminary&&e.cases?' <span class="tag">мало случаев</span>':''),e.cases+' из '+e.total,e.median==null?'—':'<b>'+signed(e.median)+'</b>',e.low==null?'—':signed(e.low)+' … '+signed(e.high)])):'<p>Событий не найдено.</p>')+
  (cases.length?'<details><summary>Все случаи: '+cases.length+'</summary>'+table(['Дата','Товар','Событие','Скидка до → после','Фон до → после','Эффект','Статус'],cases.slice().reverse().map(c=>[esc(c.day),esc(names[c.sku]||c.sku),esc(c.name)+'<br><small>'+esc(c.detail)+'</small>',c.before==null?'—':fmt(c.before)+' → '+fmt(c.after),c.bg_before==null?'—':fmt(c.bg_before)+' → '+fmt(c.bg_after),c.effect==null?'—':signed(c.effect),'<span class="'+(c.status==='чистое'?'ok':'muted')+'">'+esc(c.status)+'</span>']))+'</details>':'')+
  '</article><article><h2>Проверка объяснения по неделям</h2><p><small>Каждая неделя — моделью, обученной на всём до неё. Опора — фон Озона плюс средняя разница товара с фоном за прошлые 28 дней. Все товары на одной карточке обоих магазинов.</small></p>'+(weeksTable(d.explain_weeks,true)||'<p>Мало истории для проверки.</p>')+(lots.length&&d.batch_weeks?.length?'<h3>Товары партиями</h3>'+weeksTable(d.batch_weeks,true):'')+'</article>'+
  '<article><h2>Скачать отчёт</h2><p><small>CSV для Excel по выбранному: объяснение по каждому товару и вместе, скидка по дням, «до и после» с окном ± '+x.window+' дн., проверка и заполненность.</small></p><button id="download2" class="primary">Скачать отчёт</button> <small id="dlstate2"></small></article>'
 $('focus').value=ui.focus
 $('focus').onchange=()=>{ui.focus=$('focus').value;remember();renderExplain(x)}
 $('explainView').querySelectorAll('[data-w]').forEach(b=>{b.classList.toggle('on',+b.dataset.w===x.window);b.onclick=()=>{ui.window=+b.dataset.w;remember();refresh()}})
 drawPlot(series)
 if($('curve'))drawCurve(curve)
 $('download2').onclick=()=>downloadReport('dlstate2')
 bindToggle();bindAdd(x)
}
let studyAll=false   // «Исследование»: показывать и строки «Мало сравнений»
function bindToggle(){$('batchToggle').onchange=e=>{view().batches=e.target.checked;view().focus='';remember();refresh()}}
// Общая кривая «День партии»: линия — дни без распродаж, точки — дни распродаж.
function drawCurve(c){
 const rows=c.rows,W=Math.max(320,Math.min(900,$('curve').clientWidth||720)),H=W<500?220:250,L=30,B=22
 const vals=[...rows.flatMap(r=>[r.target,r.effect]),...c.sales.map(s=>s.target)]
 const lo=Math.floor(Math.min(...vals)-1),hi=Math.ceil(Math.max(...vals)+1),a1=Math.max(1,...rows.map(r=>r.age),...c.sales.map(s=>s.age))
 const X=a=>L+(W-L-6)*a/a1,Y=v=>6+(H-B-6)*(hi-v)/(hi-lo)
 const path=k=>rows.map((r,i)=>(i?'L':'M')+X(r.age).toFixed(1)+' '+Y(r[k]).toFixed(1)).join('')
 const step=Math.max(1,Math.ceil((hi-lo)/5)),ticks=[];for(let v=Math.ceil(lo/step)*step;v<=hi;v+=step)ticks.push(v)
 const ages=[];const as=a1>60?14:a1>20?7:1;for(let a=0;a<=a1;a+=as)ages.push(a)
 $('curve').innerHTML='<svg viewBox="0 0 '+W+' '+H+'" role="img" aria-label="Скидка по дню партии">'+
  ticks.map(v=>'<line x1="'+L+'" x2="'+W+'" y1="'+Y(v)+'" y2="'+Y(v)+'" stroke="#edf0f6"/><text x="'+(L-5)+'" y="'+(Y(v)+4)+'" text-anchor="end">'+v+'</text>').join('')+
  ages.map(a=>'<text x="'+X(a)+'" y="'+(H-5)+'" text-anchor="middle">'+a+'</text>').join('')+
  '<path d="'+path('target')+'" class="p1 thin"/><path d="'+path('effect')+'" class="p6"/>'+
  c.sales.map(s=>'<circle cx="'+X(s.age).toFixed(1)+'" cy="'+Y(s.target).toFixed(1)+'" r="4.5" class="p5"><title>'+esc(s.day)+' · день партии '+s.age+' · '+fmt(s.target)+'%</title></circle>').join('')+'</svg>'+
  '<small>Скидка Озона, % · по горизонтали — день партии от старта акции.'+(c.sales.length?' Дни распродаж: '+[...new Set(c.sales.map(s=>s.day.slice(8,10)+'.'+s.day.slice(5,7)))].join(', ')+'.':'')+'</small>'
}
const levers={price:'Цена и индекс цены',actions:'Акции Озона',ads:'Реклама',stock:'Остатки и кластеры',card:'Карточка и отзывы',shop:'Рейтинг магазина'}
const bar=(i,top)=>'<div class="factor"><div class="row"><span>'+esc(label(i.feature))+' <small>'+esc(i.direction)+(levers[i.lever]&&i.lever!=='batch'?' · '+levers[i.lever]:'')+'</small></span><b>'+fmt(i.magnitude)+'</b></div><div class="track"><div style="width:'+100*i.magnitude/top+'%"></div></div></div>'
// Рычаги — то, что продавец меняет сам; фон — распродажи, день недели, общие движения Озона.
function leverBars(used){
 const top=used[0].magnitude,mine=used.filter(i=>i.lever&&!['background','batch'].includes(i.lever)),rest=used.filter(i=>!i.lever||i.lever==='background'),life=used.filter(i=>i.lever==='batch')
 return (life.length?'<h3>Жизнь партии</h3>'+life.map(i=>bar(i,top)).join(''):'')+'<h3>Рычаги продавца</h3>'+(mine.slice(0,8).map(i=>bar(i,top)).join('')||'<p><small>Рычаги почти не связаны со скидкой.</small></p>')+
  '<h3>Фон — от продавца не зависит</h3>'+(rest.slice(0,6).map(i=>bar(i,top)).join('')||'<p><small>—</small></p>')
}
const conf={high:'высокая',medium:'средняя',low:'низкая'},place={product:'',model:'такого у товара не было',none:'вне опыта модели'}
const rub=v=>v==null?'—':Math.round(v).toLocaleString('ru')+' ₽'
// Кто платит скидку: по начислениям Озон возвращает её продавцу баллами и партнёрскими программами.
function whoPays(m,days){
 if(!m)return '<article><h2>Кто платит скидку Озона</h2><p><small>В «Статистике Ozon» пока мало начислений по проданным заказам — показать, сколько скидки возместил Озон, нельзя.</small></p></article>'
 const s=m.share,full=s!=null&&s>=97
 return '<article><h2>Кто платит скидку Озона</h2><div class="cards"><div>Озон возместил вам<br><strong>'+(s==null?'—':fmt(Math.round(s*10)/10)+'%')+'</strong><br><small>от скидки покупателю</small></div><div>Скидка в среднем<br><strong>'+rub(m.disc)+'</strong><br><small>с заказа, цена '+rub(m.price)+'</small></div><div>Вернули баллами<br><strong>'+rub(m.back)+'</strong><br><small>и партнёрскими программами</small></div></div>'+
  '<p><small>'+(s==null?'':full?'Скидку оплатил Озон: её рост не уменьшает ваши деньги, а покупатель платит меньше.':'Часть скидки ('+fmt(Math.round((100-s)*10)/10)+'%) начислениями не вернулась. Она учтена в расчёте «вы получите за шт.».')+' По начислениям за '+days+' дн.: '+fmt(m.units)+' заказов по одной штуке, без возвратов.</small></p></article>'
}
// Режим «Что сделать»: рычаги продавца, «что если», уверенность по «до и после», уроки партий.
function renderAdvice(a){
 const ui=view(),d=data
 const names=Object.fromEntries(d.catalog.filter(i=>i.shop===ui.shop).map(i=>[i.sku,product(i)]))
 const head='<div class="notice soft"><strong>Что сделать, чтобы скидка Озона была больше.</strong><br><small>Оценка по модели объяснения при том же фоне Озона: это связь, а не причина. Совет — только если данных по рычагу достаточно и прошлые случаи «до и после» с ним согласны; остальное — гипотезы. Рядом с ценой — сколько вы получите за штуку и сколько заказов нужно, чтобы заработать столько же. Меняйте по одному рычагу.</small>'+(a.rating?'<br><small>Рейтинг магазина на проверке по неделям: с ним ошибка '+fmt(a.rating.mae)+', без него '+fmt(a.rating.no_rating)+' п. п. — '+(a.rating.no_rating>a.rating.mae?'связь подтверждается.':'связь не подтверждается.')+'</small>':'')+'</div>'
 const batches=a.batches.length?'<article><h2>Партии: что было связано с большей скидкой</h2><p><small>Скидка первых '+a.batch_days+' дней акции. Лучшая и худшая половины партий одной категории в магазине.</small></p>'+
  a.batches.map(b=>'<h3>'+esc(b.category)+' <small>'+b.batches+' парт.</small></h3>'+(b.enough?'<p><small>Скидка: лучшие '+fmt(b.best_disc)+'%, худшие '+fmt(b.worst_disc)+'%</small></p><ul>'+b.tips.map(t=>'<li>'+esc(t)+'</li>').join('')+'</ul>':'<p><small>Мало партий для сравнения: нужно не меньше '+a.min_batches+'.</small></p>')).join('')+'</article>':''
 // Товары без поставок 2 месяца и больше (по последней приёмке на склад Озона) на главной не показываем.
 const dm=v=>v?v.slice(8,10)+'.'+v.slice(5,7)+'.'+v.slice(0,4):''
 const hid=a.hidden||[]
 const gone=hid.length?'<details class="notice soft"><summary>Скрыто товаров: '+hid.length+' — не было поставок '+a.supply_months+' месяца и больше</summary><small>'+
   (a.supply_known?'Считаем от последней подтверждённой приёмки на склад Озона; показываем, если она не раньше '+dm(a.supply_cut)+'. Продажи старого остатка, возвраты и отменённые заявки срок не продлевают.':'В копии «Статистики Ozon» нет заявок на поставку — дата последней поставки неизвестна. Нужна «Статистика Ozon» 1.9 или новее.')+
   '</small><ul>'+hid.map(h=>'<li>'+esc(names[h.sku]||h.sku)+' — '+(h.last?'последняя поставка '+dm(h.last):'поставок не найдено')+'</li>').join('')+'</ul></details>':''
 if(!a.products.length){
  $('adviceView').innerHTML='<article>'+head+gone+'<h2>Нет товаров на одной карточке</h2><p>'+(hid.length?'Все товары на одной карточке скрыты: не было поставок '+a.supply_months+' месяца и больше.':ui.groups.length||ui.skus.length?'В выбранном только товары партиями — для них ниже сравнение партий.':'В магазине нет товаров на одной карточке с продажами.')+'</p></article>'+batches
  return
 }
 if(!a.products.some(p=>p.sku===ui.focus))ui.focus=a.products.length===1?a.products[0].sku:''
 const shown=ui.focus?a.products.filter(p=>p.sku===ui.focus):a.products,one=shown.length===1
 // Деньги за штуку: сколько получит продавец и сколько заказов нужно, чтобы заработать столько же.
 const many=v=>v==null?'—':fmt(Math.abs(Math.round(v)))+'%'
 const need=m=>!m?'':m.need==null?'<b class="warn">в убыток</b>':m.need>0?'нужно на '+many(m.need)+' больше заказов':'можно потерять до '+many(m.need)+' заказов'
 const money=r=>r.lever!=='price'?'':'<div class="rec-m">'+(r.money?'<span>Вы получите за шт. <b>'+rub(r.money.then)+'</b> вместо '+rub(r.money.now)+'</span><span>Чтобы заработать столько же: '+need(r.money)+(r.money.by_cost?'':' <small>(без себестоимости)</small>')+'</span>':'<span><small>Сколько вы получите за шт., не посчитано: у товара меньше '+a.money_min+' продаж с начислениями за '+a.money_days+' дн.</small></span>')+
  (r.orders?'<span>Раньше после '+(r.m<1?'снижения':'повышения')+' цены (обычно на '+many(r.orders.step)+') заказы за сутки: <b>'+signed(Math.round(r.orders.orders))+'%</b> <small>'+r.orders.cases+' случ. '+(r.orders.own?'у этого товара':'по магазину')+'</small></span>':'<span><small>Как меняются заказы, неизвестно: мало прошлых смен цены.</small></span>')+'</div>'
 const rec=r=>'<div class="rec '+r.confidence+'"><div class="row"><b>'+esc(r.title)+'</b><span class="gain">'+(r.info?signed(r.delta):'+'+fmt(r.delta))+' п. п.</span></div>'+
   '<small>'+(r.keep?'Иначе скидка ниже на '+fmt(r.delta)+' п. п.':'Скидка '+fmt(r.disc)+'%'+(r.buyer!=null?' · покупатель платит '+rub(r.buyer):''))+'</small> <span class="tag conf">уверенность: '+conf[r.confidence]+'</span>'+(place[r.place]?' <span class="tag">'+place[r.place]+'</span>':'')+
   money(r)+'<small class="muted">'+esc(r.why)+'</small></div>'
 const card=p=>{
  const recs=p.recs.length?p.recs.map(rec).join(''):'<p>'+(p.ideas.length?'Надёжных советов нет: по каждому рычагу мало данных или прошлые случаи не согласны с моделью. Ниже — гипотезы для проверки.':'Заметных рычагов нет: ни одно изменение не двигает скидку больше чем на '+fmt(a.min_gain)+' п. п.')+'</p>'
  const ideas=p.ideas.length?'<h3>Гипотезы — проверить на одном товаре</h3><p><small class="muted">Только оценка модели: мало дней с данными (нужно '+a.min_lever_days+'), нет или мало согласных случаев «до и после», значение вне опыта товара или проверка не подтверждает связь.</small></p>'+p.ideas.map(rec).join(''):''
  const cover=Object.keys(p.cover||{}).length?'<p><small class="muted">История товара — '+p.history+' дн. с продажами: цена известна '+(p.cover.price??0)+' дн., индекс цены — '+(p.cover.idx_ozon_value_eod??0)+' дн.</small></p>':''
  const steps=p.steps.length?table(['Цена продавца','Скидка Озона','Изменение','Покупатель платит','Вы получите за шт.','Чтобы заработать столько же',''],[{m:1,price:p.price,disc:p.pred,delta:0,buyer:p.buyer,place:'product',money:p.money?{then:p.money.now}:null},...p.steps].sort((x,y)=>x.m-y.m).map(s=>[(s.m===1?'<b>сейчас</b> ':signed(Math.round((s.m-1)*100))+'% · ')+rub(s.price),fmt(s.disc)+'%',s.m===1?'—':'<b class="'+(s.delta>0?'ok':'warn')+'">'+signed(s.delta)+'</b>',rub(s.buyer),rub(s.money?.then),s.m===1?'—':need(s.money)||'—',place[s.place]?'<small class="muted">'+place[s.place]+'</small>':''])):'<p><small>Цены нет — «что если» по цене не считается.</small></p>'
  const other=p.levers.length?table(['Действие','Что меняется','Скидка','Изменение',''],p.levers.map(s=>[esc(s.title),'<small>'+Object.entries(s.changes).map(([c,[x,y]])=>esc(label(c))+': '+pp(x)+' → '+pp(y)).join('<br>')+'</small>',fmt(s.disc)+'%','<b class="'+(s.delta>=a.min_gain?'ok':s.delta<=-a.min_gain?'warn':'muted')+'">'+signed(s.delta)+'</b>',place[s.place]?'<small class="muted">'+place[s.place]+'</small>':''])):''
  return '<article><h2>'+esc(names[p.sku]||p.sku)+'</h2>'+
   '<div class="cards"><div>Скидка сейчас<br><strong>'+fmt(p.pred)+'%</strong><br><small>факт '+esc(p.day.slice(8,10)+'.'+p.day.slice(5,7))+': '+fmt(p.actual)+'%</small></div><div>Фон Озона<br><strong>'+pp(p.background)+'%</strong><br><small>другие товары на карточке</small></div><div>Цена продавца<br><strong>'+rub(p.price)+'</strong><br><small>покупатель '+rub(p.buyer)+'</small></div>'+(p.money?'<div>Вы получите за шт.<br><strong>'+rub(p.money.now)+'</strong><br><small>комиссия '+fmt(p.money.commission)+'%'+(p.money.logistics!=null?', логистика '+rub(p.money.logistics):'')+(p.money.cost?', себест. '+rub(p.money.cost):'')+'</small></div>':'')+'</div>'+
   '<h3>Что сделать</h3>'+recs+ideas+(p.quiet.length?'<p><small class="muted">Почти не влияет: '+esc(p.quiet.join(', '))+'.</small></p>':'')+
   (one?'<h3>Что если изменить цену</h3>'+cover+steps+(other?'<h3>Что если — другие рычаги</h3>'+other:''):'<details><summary>Что если: цена и другие рычаги</summary>'+steps+other+'</details>')+'</article>'
 }
 $('adviceView').innerHTML='<article>'+head+'<div class="row"><h2>Товары на одной карточке</h2><select id="focus2" aria-label="Товар"><option value="">Все выбранные ('+a.products.length+')</option>'+a.products.map(p=>'<option value="'+esc(p.sku)+'">'+esc(names[p.sku]||p.sku)+'</option>').join('')+'</select></div>'+
  '<p><small>«Что если» — на последнем дне с продажами, всё остальное как было. Значения, которых у товара не было, помечены: модель их не видела и может ошибаться.</small></p>'+gone+'</article>'+whoPays(a.money,a.money_days)+
  shown.map(card).join('')+batches+
  '<article><h2>Скачать отчёт</h2><p><small>CSV для Excel: советы, «что если», партии, объяснение и «до и после».</small></p><button id="download3" class="primary">Скачать отчёт</button> <small id="dlstate3"></small></article>'
 $('focus2').value=ui.focus
 $('focus2').onchange=()=>{ui.focus=$('focus2').value;remember();renderAdvice(a)}
 $('download3').onclick=()=>downloadReport('dlstate3')
}
function bindAdd(x){
 if(!$('addCards'))return
 $('addCards').onclick=async()=>{
  const cfg=data.config,have=String(cfg.explain_skus||'').split(/[,;]/).map(s=>s.trim()).filter(Boolean)
  const next=[...new Set([...have,...x.skipped])].join(', ')
  if(await post('config',{...cfg,explain_skus:next})){$('addState').textContent='Сохранено. Нажмите «Обучить сейчас», чтобы пересчитать.';form.elements.explain_skus.value=next}
 }
}
function combine(products){
 const by={}
 for(const p of products)for(const r of p.series){
  const a=by[r.day]??={day:r.day,u:0,t:0,b:0,bu:0,p:0,sale:r.sale}
  a.u+=r.units;a.t+=r.target*r.units;a.p+=r.pred*r.units
  if(r.background!=null){a.b+=r.background*r.units;a.bu+=r.units}
 }
 return Object.values(by).sort((a,b)=>a.day<b.day?-1:1).map(a=>({day:a.day,units:a.u,target:a.t/a.u,pred:a.p/a.u,background:a.bu?a.b/a.bu:null,sale:a.sale}))
}
function drawPlot(rows){
 if(!rows.length){$('plot').textContent='Нет дней с продажами';return}
 const W=Math.max(320,Math.min(900,$('plot').clientWidth||720)),H=W<500?220:250,L=30,B=22,vals=rows.flatMap(r=>[r.target,r.pred,r.background]).filter(v=>v!=null)
 const lo=Math.floor(Math.min(...vals)-1),hi=Math.ceil(Math.max(...vals)+1)
 const t0=Date.parse(rows[0].day),t1=Math.max(Date.parse(rows.at(-1).day),t0+864e5)
 const X=d=>L+(W-L-6)*(Date.parse(d)-t0)/(t1-t0),Y=v=>6+(H-B-6)*(hi-v)/(hi-lo)
 const path=k=>{let s='',pen=false;for(const r of rows){if(r[k]==null){pen=false;continue}s+=(pen?'L':'M')+X(r.day).toFixed(1)+' '+Y(r[k]).toFixed(1);pen=true}return s}
 const step=Math.max(1,Math.ceil((hi-lo)/5)),ticks=[];for(let v=Math.ceil(lo/step)*step;v<=hi;v+=step)ticks.push(v)
 const w=Math.max(2,(W-L)/rows.length)
 const months=rows.filter((r,i)=>i===0||r.day.slice(5,7)!==rows[i-1].day.slice(5,7)).filter((r,i,a)=>W>=500||i%2===0||a.length<4)
 $('plot').innerHTML='<svg viewBox="0 0 '+W+' '+H+'" role="img" aria-label="Скидка товара, фон Озона и оценка модели по дням">'+
  rows.filter(r=>r.sale).map(r=>'<rect x="'+(X(r.day)-w/2).toFixed(1)+'" y="6" width="'+w.toFixed(1)+'" height="'+(H-B-6)+'" fill="#fff0cb"/>').join('')+
  ticks.map(v=>'<line x1="'+L+'" x2="'+W+'" y1="'+Y(v)+'" y2="'+Y(v)+'" stroke="#edf0f6"/><text x="'+(L-5)+'" y="'+(Y(v)+4)+'" text-anchor="end">'+v+'</text>').join('')+
  months.map(r=>'<text x="'+X(r.day)+'" y="'+(H-5)+'">'+r.day.slice(8,10)+'.'+r.day.slice(5,7)+'</text>').join('')+
  '<path d="'+path('background')+'" class="p2"/><path d="'+path('pred')+'" class="p3"/><path d="'+path('target')+'" class="p1"/></svg>'+
  '<small>Скидка Озона, %. Оценка модели — по всем дням, на которых она обучена; честная ошибка — в проверке по неделям ниже.</small>'
}

// Установка как приложение и ярлык на рабочий стол.
let installPrompt=null
const standalone=()=>matchMedia('(display-mode: standalone)').matches||matchMedia('(display-mode: window-controls-overlay)').matches||navigator.standalone===true
function appState(){
 const ios=/iPhone|iPad|iPod/.test(navigator.userAgent)
 $('install').hidden=$('install2').hidden=!installPrompt||standalone()
 $('appState').textContent=standalone()?'Программа открыта как приложение. Ярлык уже на рабочем столе или экране «Домой».':
  installPrompt?'Нажмите «Установить приложение»: появится отдельное окно и ярлык на рабочем столе.':
  ios?'В Safari: «Поделиться» → «На экран „Домой“».':
  'Если кнопки установки нет — способы вручную ниже или файл-ярлык.'
 $('appSecure').textContent=isSecureContext?'':'Адрес открыт по http: браузер может не предложить «Установить». Ярлык и «Добавить на главный экран» работают всегда. Для полной установки откройте HTTPS-адрес сервера Tailscale с портом 10001.'
}
addEventListener('beforeinstallprompt',e=>{e.preventDefault();installPrompt=e;appState()})
addEventListener('appinstalled',()=>{installPrompt=null;appState()})
async function install(){
 if(!installPrompt){document.querySelector('[data-tab=settings]').click();$('appHelp').open=true;return}
 installPrompt.prompt();await installPrompt.userChoice;installPrompt=null;appState()
}
$('install').onclick=$('install2').onclick=install
$('shortcut').onclick=()=>{
 const url=location.origin+'/',ua=navigator.userAgent,name='Аналитика Ozon'
 const [file,text,type]=/Mac/.test(ua)&&!/iPhone|iPad/.test(ua)?
  [name+'.webloc','<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n<plist version="1.0"><dict><key>URL</key><string>'+url+'</string></dict></plist>\n','application/xml']:
  /Linux/.test(ua)&&!/Android/.test(ua)?
  [name+'.desktop','[Desktop Entry]\nType=Link\nName='+name+'\nURL='+url+'\nIcon=web-browser\n','application/x-desktop']:
  [name+'.url','[InternetShortcut]\r\nURL='+url+'\r\nIconFile='+location.origin+'/favicon.ico\r\nIconIndex=0\r\n','application/octet-stream']
 const a=document.createElement('a')
 a.href=URL.createObjectURL(new Blob([text],{type}));a.download=file
 document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(a.href),1000)
}
appState()
if('serviceWorker' in navigator&&isSecureContext)navigator.serviceWorker.register('/sw.js').catch(()=>{})
// Быстрые действия ярлыка приложения: ?mode=advice|explain|forecast — режим, ?tab=log — журнал.
{const q=new URLSearchParams(location.search)
 if(['research','advice','explain','forecast','ads','price','reaction'].includes(q.get('mode'))){Object.assign(view(),{mode:q.get('mode'),v09:1});remember()}
 if(q.get('tab'))document.querySelector('nav button[data-tab="'+q.get('tab')+'"]')?.click()
 if(q.size)history.replaceState(null,'','/')}


// Живая шкала расчёта. Процесс сообщает этап, проценты и сколько обычно идёт текущий шаг (по прошлому
// такому же расчёту). Между сообщениями полоса плавно идёт к концу шага по этому времени, а без него —
// замедляясь; конец шага не проходит, назад не идёт.
let live=null,shown=0,anim=null,hideAt=0
const clock=s=>{s=Math.max(0,Math.round(s));return Math.floor(s/60)+':'+String(s%60).padStart(2,'0')}
function liveProgress(d){
 const p=d.progress
 if(d.busy&&p){
  if(!live||live.run!==p.run)shown=0
  live={...p,got:performance.now()}
  hideAt=0
  $('progress').hidden=false
  if(!anim)anim=setInterval(drawProgress,200)
  drawProgress()
 }else if(live){
  live={...live,pct:100,upto:100,stage:d.runs[0]?.status==='error'?'Расчёт не удался — см. журнал':'Готово',done:true}
  hideAt=performance.now()+2500
  drawProgress()
 }
}
function drawProgress(){
 if(!live)return
 const now=performance.now(),dt=live.done?0:(now-live.got)/1000,elapsed=live.elapsed+dt,since=(live.age||0)+dt,eta=live.eta||0
 let goal=live.pct
 if(!live.done&&live.upto>live.pct)goal=live.pct+(live.upto-live.pct)*(eta>0?Math.min(.95,since/eta):1-Math.exp(-since/15))
 if(goal>shown)shown=live.done?100:Math.min(100,shown+Math.max((goal-shown)*.3,Math.min(.15,goal-shown)))
 // Осталось: по времени этапов прошлого расчёта; без него — по скорости этого.
 const left=live.done?0:live.known&&live.left!=null?live.left-eta+Math.max(eta-since,eta*.1):shown>8?elapsed*(100-shown)/shown:null
 const slow=!live.done&&eta>0&&since>2*eta+10
 $('pBar').style.width=shown.toFixed(1)+'%'
 $('progress').classList.toggle('err',!!live.done&&live.stage.startsWith('Расчёт не удался'))
 $('progress').classList.toggle('ok',!!live.done&&!live.stage.startsWith('Расчёт не удался'))
 $('pPct').textContent=Math.floor(shown)+'%'
 $('pStage').textContent=(live.source==='demo'?'Демо · ':'')+live.stage
 $('progress').setAttribute('aria-valuenow',Math.floor(shown))
 $('pTime').textContent=live.done?'Расчёт занял '+clock(elapsed):'Прошло '+clock(elapsed)+(left!=null?' · осталось ~'+clock(left)+(live.known?'':' (оценка по ходу, прошлого расчёта нет)'):' · оцениваю время')+(slow?' · этап идёт дольше обычного':'')
 if(hideAt&&now>hideAt){clearInterval(anim);anim=null;live=null;shown=0;$('progress').hidden=true}
}

// Режим «Цена → скидка» (0.12.0): что стало со скидкой, оплатой и заказами после прошлых смен цены.
const share=v=>v==null?'—':Math.round(100*v)+'%'
const hrs=v=>v==null?'—':(Math.round(v*10)/10).toLocaleString('ru')+' ч'
function priceLevers(r){
 return '<article class="lev"><h2>Как увеличить скидку</h2><p><small>Действие не ставится выше только из-за роста процента скидки: смотрите, сколько платит покупатель и что с заказами. Себестоимость неизвестна — рост прибыли не обещается.</small></p>'+
  table(['Действие','Что это','1. Связь со скидкой','2. Оплата и заказы','3. Затраты продавца','4. Срок эффекта','5. Эпизоды и проверка'],
   (r.levers||[]).map(l=>['<b>'+esc(l.title)+'</b>','<span class="tag">'+esc(l.kind)+'</span>',esc(l.link),esc(l.buyer),esc(l.cost),esc(l.timing),esc(l.episodes)]))+'</article>'
}
function scenarioCard(sc){
 const head='<h2>Товар '+esc((sc.events?.[0]?.name)||sc.sku)+'</h2><p>Сейчас: цена продавца <b>'+rub(sc.price)+'</b>, покупатель платит <b>'+rub(sc.buyer)+'</b> (медиана за 7 дней), скидка <b>'+pp(sc.discount)+'%</b>.'+(sc.note?'<br><small>'+esc(sc.note)+'</small>':'')+'</p>'
 const cases=sc.cases.map(c=>{
  const name='Цена '+(c.size>0?'+':'−')+Math.abs(c.size)+'% → '+rub(c.scenario_price)
  if(!c.episodes)return '<h3>'+name+'</h3><p>'+esc(c.status)+'</p>'
  const ck=c.check||{}
  return '<h3>'+name+(c.status?' <span class="tag">'+esc(c.status)+'</span>':'')+'</h3>'+
   '<p>Ожидаемое изменение скидки: <b>'+pps(c.pp)+' п. п.</b> (прошлые эпизоды: '+pps(c.pp_min)+' … '+pps(c.pp_max)+'). Покупатель заплатит около <b>'+rub(c.buyer_after)+'</b> ('+(c.buyer_change>0?'+':'')+rub(c.buyer_change)+'). '+
   (c.share!=null?'Поглощено ростом скидки — '+share(c.share)+' ожидаемого изменения оплаты. ':'')+'Заказы за сутки: '+(c.orders_pct==null?'—':pps(c.orders_pct)+'%')+'.<br><small>Независимых эпизодов: '+c.episodes+' (ступеней '+c.steps+(c.unmeasured?', не измерено '+c.unmeasured:'')+(c.sales?', в распродажи '+c.sales:'')+'). '+
   (ck.status?esc(ck.status):'Проверка на '+ck.n+' отложенных эпизодах: ошибка '+fmt(ck.mae)+' п. п., у «скидка не изменится» — '+fmt(ck.mae_naive)+' п. п.'+(ck.mae>=ck.mae_naive?' <b>Не лучше «скидка не изменится» — надёжного ответа на этот сценарий пока нет.</b>':''))+'</small></p>'+
   (c.examples?.length?'<p><small>Ближайшие реальные примеры:</small></p>'+table(['День','Цена','Оплата','Скидка, п. п.','Поглощено','Итог','Заказы'],c.examples.map(e=>[dm(e.day)+(e.sale?' <span class="tag">распродажа</span>':''),rub(e.p0)+' → '+rub(e.p1)+' ('+pps(e.step)+'%)',rub(e.b0)+' → '+rub(e.b1),pps(e.pp),rub(e.absorbed)+' · '+share(e.share),esc(e.case),e.orders_pct==null?'—':pps(e.orders_pct)+'%'])):'')
 }).join('')
 const cmp=x=>x.cells?x.higher+' из '+x.cells+', медиана '+pps(x.median)+' п. п.':'нет сопоставлений'
 return '<article>'+head+cases+'<p><small>При прочих равных у этого товара: карта Ozon — '+cmp(sc.card_cmp)+'; рассрочка (метка заказа) — '+cmp(sc.inst_cmp)+'.</small></p>'+eventsTable(sc.events||[],r_hold)+'</article>'
}
let r_hold=1
function eventsTable(evs,hold){
 if(!evs.length)return '<p>Смен цены от 3% не было.</p>'
 return '<details><summary><b>Все смены цены: '+evs.length+'</b></summary>'+
  table(['Когда (первая продажа по новой цене)','Цена продавца','Оплата, медиана (средняя)','Скидка до → после','Δ, п. п.','При прежней скидке','Поглощено','Итог','Заказы с отменами, шт./сутки','Через 1 / 2–3 / 4–7 сут.','Карта Ozon и стандарт.','Пометки'],
   evs.slice().reverse().map(e=>[esc(e.t)+(e.cabinet?'<br><small>в кабинете '+esc(e.cabinet)+'</small>':'')+'<br><small>эпизод '+e.episode+'</small>',
    rub(e.p0)+' → '+rub(e.p1)+'<br><small>'+pps(e.step)+'%</small>',
    e.ok?rub(e.b0)+' → '+rub(e.b1)+'<br><small>('+rub(e.b0_mean)+' → '+rub(e.b1_mean)+')</small>':'<small>'+esc(e.why)+'</small>',
    e.ok?pp(e.d0)+'% → '+pp(e.d1)+'%<br><small>по суммам '+pp(e.d0_sums)+' → '+pp(e.d1_sums)+'; среднее % по шт. '+pp(e.d0_mean_pct)+' → '+pp(e.d1_mean_pct)+'</small>':'—',
    e.ok?'<b>'+pps(e.pp)+'</b>':'—',
    e.ok?rub(e.b_expected):'—',
    e.ok?rub(e.absorbed)+'<br><small>'+(e.share==null?'доля не считается: мал знаменатель':share(e.share))+'</small>':'—',
    e.ok?esc(e.case_text)+'<br><small>покупатель '+(e.buyer_change>0?'+':'')+rub(e.buyer_change)+' ('+pps(e.buyer_pct)+'%)</small>':'—',
    fmt(e.orders_day_before??0)+' → '+fmt(e.orders_day_after??0)+'<br><small>отмен '+fmt(e.cancel_before)+' / '+fmt(e.cancel_after)+'; окно '+hrs(e.hours_before)+' / '+hrs(e.hours_after)+'</small>',
    (e.stages||[]).map(s=>s.status?'—':pps(s.pp)+(s.lines?'<small> ('+s.lines+')</small>':'')).join(' / '),
    e.mix?share(e.mix.bank_before)+' → '+share(e.mix.bank_after)+'<br><small>при прежних долях '+pps(e.mix.pp_standardized)+' п. п.</small>':'—',
    esc([e.incomplete?'неполные сутки':'',e.sale?'распродажа':'',e.skip?'искажённый интервал':'',e.no_stock?'нет остатка':'',e.lines_before<3||e.lines_after<3?'мало позиций':''].filter(Boolean).join(', ')||'—')]))+'</details>'
}
function renderPrice(r){
 r_hold=r.hold
 const s=r.summary||{},c=s.cards||{}
 const sum=x=>x.ups?'Повышений цены от 5%: <b>'+x.ups+'</b> ('+x.skus+' SKU). Скидка выросла — '+x.rose+' (покупатель всё равно платил больше — '+x.rose_paid_more+', меньше — '+x.rose_paid_less+'), снизилась — '+x.fell+'. Медианная доля поглощения — '+share(x.share_median)+'.':'Измеримых повышений цены от 5% нет.'
 $('priceView').innerHTML='<article><h2>Что было со скидкой после смены цены</h2>'+
  '<p>Постоянные карточки: '+sum(c)+'<br>Партии: '+sum(s.batches||{})+'</p>'+
  '<p><small>Частота по магазину — не про конкретный товар. Окно — позиции FBO с точной старой и новой ценой, до '+r.window_h+' ч с каждой стороны, обрезается соседней сменой цены; минимум '+r.min_lines+' позиции с известной оплатой с каждой стороны. Оплата — медиана по штукам (средняя для контроля). Скидка D = 1 − оплата/цена. «При прежней скидке» = новая цена × старая оплата / старая цена; поглощено = это минус фактическая оплата; доля — от ожидаемого изменения оплаты, а не от изменения цены продавца. «Оплата практически сохранилась» — в пределах ±'+fmt(r.hold)+'% (Настройки), точные числа сохраняются. Повышения одного товара не дальше '+r.episode_days+' дней — один эпизод.</small></p>'+
  '<p><small>При прочих равных по магазину: с картой Ozon скидка выше в '+r.card_cmp.higher+' из '+r.card_cmp.cells+' сопоставлений (SKU, день, цена, Premium), медиана '+pps(r.card_cmp.median)+' п. п.; рассрочка (метка заказа) — '+r.inst_cmp.higher+' из '+r.inst_cmp.cells+(r.inst_seen?'':' — меток рассрочки в заказах нет')+'.</small></p></article>'+
  (r.skus.length?r.skus.map(scenarioCard).join(''):'<article><p>Выберите товар выше — появится сценарий «цена ±5%» с примерами и проверкой.</p>'+eventsTable(r.events||[],r.hold)+'</article>')+
  priceLevers(r)
}

// Проверка модели спроса на партиях: ошибка прогноза заказов против нынешней формулы «Цен» и «как вчера».
function renderReaction(r){
 const box=$('reactionView'),p0=v=>v==null?'—':Math.round(100*v)+'%',chg=v=>v==null?'—':(v>0?'+':'')+Math.round(v)+'%'
 const days=v=>v==null?'—':(v>0?'+':'')+fmt(Math.round(v*10)/10)
 if(!r.lines.length){box.innerHTML='<article><h2>Реакция на цену</h2><p>'+(r.none?'Для этого магазина проверки нет: она считается по партиям «микро» и «юсб» Discon и «сд» birshop. Если это они — запустите «Обучить сейчас» и проверьте названия в «Группах SKU» Статистики.':'Подходящих партий с заказами не нашлось. Проверьте названия в «Группах SKU» Статистики.')+'</p></article>';return}
 const head={better:['ok','Модель точнее нынешней формулы'],no:['warn','Модель не точнее — оставляем нынешнюю формулу'],few:['warn','Проверок мало — вывод делать рано']}
 const line=l=>{
  const [cls,text]=head[l.verdict],t=l.total,m=l.model,e=l.example
  return '<article><h2>'+esc(l.title)+'</h2><p><b class="'+cls+'">'+text+'</b></p>'+
  (t?'<div class="cards">'+[['Ошибка модели',t.model],['Нынешняя формула',t.now],['Как вчера',t.same]].map(([n,v])=>'<div>'+n+'<br><strong>'+p0(v)+'</strong></div>').join('')+'</div>'+
   '<p><small>Насколько прогноз заказов каждого объёма расходился с делом в первые сутки после смены цены. Около '+p0(t.noise)+' — неизбежная случайность, меньше не бывает. Модель была лучшей в '+t.wins+' из '+t.of+' партий.</small></p>':'')+
  (e?'<h3>Если поднять цену одного объёма на 10%</h3>'+table(['Заказы','По модели','По нынешней формуле'],[['Этот объём',chg(e.model.own),chg(e.now.own)],['Остальные объёмы',chg(e.model.rest),chg(e.now.rest)],['Вся партия',chg(e.model.all),chg(e.now.all)]])+
   '<p><small>Для объёма с четвертью заказов партии. Числа модели по всем партиям: переход между объёмами '+fmt(m.b)+' (от '+fmt(m.b_lo)+' до '+fmt(m.b_hi)+'), общий спрос '+fmt(m.eps)+' (от '+fmt(m.eps_lo)+' до '+fmt(m.eps_hi)+'); в формуле — '+fmt(r.now.b)+' и '+fmt(r.now.eps)+'. Чем шире границы, тем меньше им можно верить. Смен цены в расчёте — '+m.changes+'.</small></p>':'')+
  (l.volumes.length?'<h3>Какой объём сильнее зависит от своей цены</h3>'+table(['Объём','Его заказы при +10% к цене','Смен цены',''],l.volumes.map(v=>['<b>'+esc(v.name)+'</b>',chg(v.own),fmt(v.changes),v.sure?(v.b>m.b?'сильнее других':'слабее других'):'<span class="muted">отличие не доказано</span>']))+
   '<p><small>Если бы на объём приходилась четверть заказов партии. Чем меньше смен цены, тем ближе число к общему по линейке; объёмы, у которых цену меняли реже 4 раз, не показаны.'+(t?' Со своей реакцией объёмов ошибка модели '+p0(t.model)+', с одним числом на линейку — '+p0(t.line)+'.':'')+'</small></p>':'')+
  '<h3>Проверка по партиям</h3>'+table(['Партия','Училась на','Окон','Модель','Формула','Как вчера','Конец партии, дн.'],l.tests.map(x=>[
   '<b>'+esc(x.key)+'</b><br><small>с '+esc(x.start)+' · '+fmt(x.sold)+' шт.</small>',
   x.learned.length?esc(x.learned.map(k=>k+(x.shares.includes(k)?' (пропорции)':'')).join(', ')):'—',fmt(x.windows),
   ...(x.windows?[p0(x.model),p0(x.now),p0(x.same)]:['—','—','—']),
   (x.finish?days(x.finish.model)+' / '+days(x.finish.now)+' / '+days(x.finish.same):'—')+(x.why?'<br><small>'+esc(x.why)+'</small>':'')]))+
  '<p><small>Партию модель видит впервые: училась только на том, что было до её старта. «Окно» — время от смены цены (от 3%) до следующей, не дольше суток; в вывод идут партии от '+r.min_windows+' окон, нужно '+r.min_tests+' такие партии. «Конец партии» — когда продана половина, прогноз дня, в который продастся 80%: модель / формула / как вчера; плюс — на деле раньше, прочерк — не дошла или в середине распродажа.</small></p></article>'
 }
 const c=r.clusters,g=r.rating
 box.innerHTML='<div class="notice">Пробная проверка. На «Цены» в «Поставках» она пока не влияет.</div>'+r.lines.map(line).join('')+
  '<article><h2>Когда в кластере кончился товар</h2>'+(c&&c.keep!=null?'<p>Остаётся около <b>'+p0(c.keep)+'</b> обычных заказов этого кластера (от '+p0(c.lo)+' до '+p0(c.hi)+').</p>'+
   table(['Кластер','Остаётся','Ждали, шт.','Было, шт.','Дней'],c.rows.map(x=>[esc(x.cluster),p0(x.keep),fmt(Math.round(x.expected)),fmt(x.fact),fmt(x.days)]))+
   '<p><small>Только дни, когда есть снимок остатков; партии: '+esc(c.batches.join(', '))+'. Сравнение с обычной долей кластера в заказах того же объёма. В прогноз заказов пока не входит.</small></p>':
   '<p>Пока мало дней, когда товар кончился в кластере, а в других ещё был. Снимков остатков — '+fmt(c?c.days:0)+' дн.</p>')+'</article>'+
  '<article><h2>Когда упала оценка товара</h2><p>'+(g&&g.change!=null?'Доля товара в заказах партии изменилась на <b>'+chg(g.change)+'</b> (медиана, '+g.measured+' случаев).':'Оценить нельзя: падений оценки у этих партий — '+fmt(g?g.events:0)+', из них пригодных для сравнения — '+fmt(g?g.measured:0)+', нужно 8.')+'</p></article>'+
  (r.missing.length?'<p><small>Нет заказов или группы: '+esc(r.missing.join(', '))+'.</small></p>':'')
}

function renderStudy(r){
 const box=$('researchView')
 if(r.empty){box.innerHTML='<article>Для этого магазина ещё нет исследования. Оно появится после следующего расчёта.</article>';return}
 const scopes={sku:'Сам товар',group:'Другие товары группы',rest:'Остальной магазин',shop:'Весь магазин'}
 const namesOfSources={color_index_eod:'Индекс',stock_available:'Остатки',action_days:'Дни в акции',ads_expense:'Реклама',product_rating:'Отзывы',fin_points:'Баллы за скидки'}
 const options=(map)=>Object.entries(map).map(([k,v])=>'<option value="'+esc(k)+'">'+esc(v)+'</option>').join('')
 const sign=v=>v==null?'—':signed(v)
 const rate=(n,d)=>d?fmt(n*100/d)+'% ('+n+'/'+d+')':'—'
 const ordered=Object.keys(r.labels).sort((a,b)=>(!!r.events[b]-!!r.events[a])||(r.actions.includes(b)-r.actions.includes(a)))
 const list=ordered.map(k=>'<option value="'+esc(k)+'">'+esc(r.labels[k])+' · '+(r.events[k]||0)+'</option>').join('')
 box.innerHTML='<article><h2>От чего растёт скидка · '+esc(r.name)+'</h2>'+
 '<p>Сравнение с тремя днями до события. Скидка в процентных пунктах. Плюс в «Платит» означает, что покупателю стало дороже.</p>'+
 '<div class="row"><label>Что изменилось <select id="studyKey"><option value="">Все изменения</option>'+list+'</select></label>'+
 '<label>Где смотрим <select id="studyScope">'+options(scopes)+'</select></label>'+
 '<label>Через <select id="studyLag"><option value="">Все сроки</option>'+r.lags.map(n=>'<option value="'+n+'">'+(n?n+' дн.':'тот же день')+'</option>').join('')+'</select></label></div>'+
 '<p><small>Выбор товаров ограничивает источник действия. События всего магазина остаются общими. Действия продавца и изменения показателей показаны отдельно.</small></p>'+
 '<div id="studyRows"></div></article><article><h2>Что было перед ростом</h2><div id="studyBack"></div></article>'+
 '<article><details><summary>Данные и пропуски</summary>'+table(['Источник','Последний день','Статус'],r.coverage.map(z=>z.map(esc)))+
 table(['В расчёте','Первые данные','Дней с данными'],Object.entries(namesOfSources).map(([k,v])=>[v,...(r.sources[k]||['—',0])]))+
 '<p>Цена без заказов зависит от доступа к Premium Pro. В расчёт скидки идут только заказы FBO с известной оплатой. Ставка и расход различаются. Подключение рассрочки и её стоимость вносятся через «События» в Статистике.</p></details>'+
 '<details><summary>Как читать результаты</summary><p>До события берём медиану за 3 дня, минимум 2 дня с оплатой от 3 шт. После — конкретный день. Повторы в пределах 3 дней объединяем. Несколько товаров за одну дату считаются один раз. День 0 может содержать продажи до действия.</p>'+
 '<p>«Факт» — изменение скидки. «С поправкой» — с учётом долей карты Ozon и Premium до события (совпало от 70% суммы до изменения), за вычетом движения других групп магазина или указанного контрольного товара. Для партий сначала вычитаем обычную скидку на таком же дне жизни по двум и более другим партиям той же линейки. Для расходов магазина в «Остальном магазине» берём товары вне группы с наибольшим ростом расхода, если их собственная реклама изменилась максимум на 20% от медианы прошлой недели. Для всего магазина и остальных групп сравнение идёт со вторым магазином, минимум 3 постоянных товара. Прочерк означает нехватку данных. Без поправки видны и смешанные случаи.</p>'+
 '<p>«Повторяется» — минимум 12 дат с поправкой за два или более месяца, совпадение направления от 70%, медиана в каждой половине истории от 0,3 п. п. Это наблюдение. Много проверок повышает шанс случайных совпадений. Перед изменением цен или бюджета нужен отдельный опыт.</p>'+
 '<p>Рост расходов и ДРР за 7, 14 и 28 дней — минимум на 20% к предыдущему такому же периоду. Пороги ДРР проверяются по суммам за неделю. Конверсия, доставка, отмены и возвраты сравниваются с предыдущей неделей (изменение от 20%, минимум 5 дней). Возвраты — число возвратов дня к заказам за прошлые 7 дней. Доставка — от заказа до даты доставки по завершённым отправлениям.</p><p>Заказы включают отмены. Деньги в рублях, расходы на рекламу и прибыль за день. Для всего магазина расход суммарный, остальные показатели — медианы по товарам. Прибыль по датам начисления, без гарантии привязки к дню заказа. Пропуск не равен нулю.</p></details></article>'
 const draw=()=>{
  const key=$('studyKey').value,scope=$('studyScope').value,lag=$('studyLag').value
  const pick=(k,n)=>(!key||key===k)&&(!lag||n===Number(lag))
  const lines=r.rows.filter(a=>pick(a.key,a.lag)&&a.scope===scope).sort((a,b)=>a.key===b.key?a.lag-b.lag:b.n-a.n||a.key.localeCompare(b.key))
  const few=lines.filter(a=>a.status==='Мало сравнений').length
  const rowsFor=act=>{
   const group=lines.filter(a=>r.actions.includes(a.key)===act&&(studyAll||a.status!=='Мало сравнений'))
   if(!group.length)return ''
   return '<h3>'+(act?'Действия и поставки':'Изменения показателей')+'</h3>'+table(
    ['Событие','День','Факт','С поправкой','Рост / сравнений','Дат','Платит, ₽','Заказы, шт.','Реклама, ₽','Прибыль, ₽','Вывод'],
    group.map(a=>['<button class="studyLink" data-i="'+r.rows.indexOf(a)+'">'+esc(r.labels[a.key])+'</button>',a.lag,sign(a.raw),'<b>'+sign(a.effect)+'</b>',a.positive+' / '+a.n,a.total,sign(a.paid),sign(a.orders),sign(a.spend),sign(a.profit),esc(a.status)]))
  }
  const shown=rowsFor(true)+rowsFor(false)
  $('studyRows').innerHTML=(lines.length?'<small>Нажмите на событие, чтобы увидеть даты. Рост считается по дням с поправкой.</small>':'<p>Нет подходящих сравнений. Проверьте срок, область и данные ниже.</p>')+
   (few?'<p><label class="toggle"><input type="checkbox" id="studyAll"'+(studyAll?' checked':'')+'> Показать строки «Мало сравнений» ('+few+' из '+lines.length+')</label></p>':'')+
   '<div id="studyDates"></div>'+(shown||(lines.length?'<p class="muted">Все строки — «Мало сравнений»: надёжных выводов пока нет. Их можно показать галочкой выше.</p>':''))
  if(few)$('studyAll').onchange=e=>{studyAll=e.target.checked;draw()}
  $('studyRows').querySelectorAll('.studyLink').forEach(btn=>btn.onclick=()=>{
   const a=r.rows[+btn.dataset.i],dest=$('studyDates')
   dest.innerHTML='<h3>'+esc(r.labels[a.key])+' · день '+a.lag+'</h3><p>Смешанных дат '+a.mixed+' из '+a.total+'. Последние даты'+(a.cost==null?'':'. Стоимость рассрочки '+fmt(a.cost)+'%')+'</p>'+
    table(['Дата действия','Факт','С поправкой','Фон','Платит, ₽','Заказы','Реклама, ₽','Прибыль, ₽','Смешано'],a.dates.map(z=>[esc(z[0]),...z.slice(1,8).map(sign),z[8]?'Да':'Нет']))
   dest.scrollIntoView({block:'center'})
  })
  const rev=r.reverse.filter(z=>pick(z[0],z[1])&&(z[3]||z[5]||z[7]))
  $('studyBack').innerHTML='<p>Как часто событие встречалось до скачка за сутки (от 3 п. п.), постепенного роста за неделю (от 3 п. п. без скачка) и в остальные дни. Здесь смотрим сам товар или весь магазин для общих событий, независимо от выбора «Где смотрим». Доли по дням, без поправки. Малые числа ненадёжны.</p>'+
    (rev.length?table(['Событие','Дней до','Скачок','Постепенно','Остальные дни'],rev.map(([k,l,a,b,c,d,e,f])=>[esc(r.labels[k]),l,rate(a,b),rate(c,d),rate(e,f)])):'Нет полной недели данных для сравнения.')
 }
 $('studyKey').onchange=()=>{
  const key=$('studyKey').value
  if(key&&!r.rows.some(a=>a.key===key&&a.scope===$('studyScope').value))$('studyScope').value=r.rows.find(a=>a.key===key)?.scope||'sku'
  draw()
 }
 $('studyScope').onchange=$('studyLag').onchange=draw
 if(!r.rows.some(a=>a.scope==='sku')&&r.rows.some(a=>a.scope==='shop'))$('studyScope').value='shop'
 draw()
}

/* ── Удобства интерфейса (общие для программ Ozon) ──
   1) шапка длинной таблицы остаётся на экране при прокрутке страницы;
   2) длинное пояснение под заголовком карточки — первая фраза и «?» (по нажатию — весь текст). */
window.UIX_TABLES = ".scroll > table"; window.UIX_BARS = ".top, .picker"; window.UIX_FOLD = "#result article > p, #result p > small, #result .notice small, #studyBack > p";
(function () {
  const topH = () => {
    let h = 0;
    for (const el of document.querySelectorAll(window.UIX_BARS || ".top, header.top, .topbar")) {
      const cs = getComputedStyle(el), r = el.getBoundingClientRect();
      // закреплённая полоса считается, только когда она и правда прижата к верху экрана
      if ((cs.position === "sticky" || cs.position === "fixed") && r.height && r.top <= (parseFloat(cs.top) || 0) + 1) h = Math.max(h, r.bottom);
    }
    return Math.max(0, h);
  };
  let queued = false;
  function stick() {
    queued = false;
    const off = topH();
    for (const t of document.querySelectorAll(window.UIX_TABLES || "table.grid")) {
      const head = t.tHead;
      if (!head || !t.offsetParent) continue;
      const box = t.parentElement;      // таблица в своей прокрутке по высоте — там шапка уже своя
      if (box && box.clientHeight + 2 < t.offsetHeight && getComputedStyle(box).overflowY !== "visible") continue;
      const r = t.getBoundingClientRect(), hh = head.getBoundingClientRect().height;
      const tall = r.height > hh * 6 && r.height > 320;
      const y = tall ? Math.min(Math.max(0, off - r.top), r.height - hh * 3) : 0;
      if (y > 0) {
        head.classList.add("stuck");
        head.style.transform = "translateY(" + y + "px)";
      } else if (head.classList.contains("stuck")) {
        head.classList.remove("stuck");
        head.style.transform = "";
      }
    }
  }
  const later = () => { if (!queued) { queued = true; requestAnimationFrame(stick); } };
  addEventListener("scroll", later, { passive: true });
  addEventListener("resize", later);
  document.addEventListener("click", () => setTimeout(later, 50), true);

  const LIMIT = 120;
  function firstSentence(s) {
    const m = s.match(/^(.{20,}?[.!?])\s+(?=[А-ЯЁA-Z«(])/);
    return m && m[1].length < s.length - 15 ? m[1] : null;
  }
  function fold(p) {
    if (p.dataset.fold || p.id || p.children.length) return;
    const full = p.textContent.trim();
    if (full.length <= LIMIT) return;
    const first = firstSentence(full);
    if (!first) return;
    p.dataset.fold = "1";
    p.textContent = "";
    const short = document.createElement("span");
    short.textContent = first;
    const rest = document.createElement("span");
    rest.className = "fold-rest";
    rest.textContent = " " + full.slice(first.length).trim();
    rest.hidden = true;
    const q = document.createElement("button");
    q.type = "button";
    q.className = "fold-q";
    q.textContent = "?";
    q.title = "Подробнее";
    q.setAttribute("aria-expanded", "false");
    q.onclick = (e) => {
      e.preventDefault(); e.stopPropagation();
      rest.hidden = !rest.hidden;
      q.textContent = rest.hidden ? "?" : "×";
      q.title = rest.hidden ? "Подробнее" : "Свернуть";
      q.setAttribute("aria-expanded", String(!rest.hidden));
    };
    p.append(short, rest, " ", q);
  }
  function foldAll() { document.querySelectorAll(window.UIX_FOLD || "p.sub, .card-h p").forEach(fold); }
  let foldQueued = false;
  const foldLater = () => { if (!foldQueued) { foldQueued = true; setTimeout(() => { foldQueued = false; foldAll(); later(); }, 60); } };
  function start() { foldAll(); new MutationObserver(foldLater).observe(document.body, { childList: true, subtree: true }); }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
  window.uixFold = foldAll;
  window.uixStick = later;
})();
