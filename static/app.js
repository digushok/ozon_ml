const $=id=>document.getElementById(id)
const esc=x=>String(x??'—').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;')
let demo=false,timer,data,rendered
const form=document.querySelector('form')
async function api(path,obj){
 const r=await fetch('/api/'+path,obj?{method:'POST',headers:{'X-Ozon-ML':'1'},body:JSON.stringify(obj)}:{})
 const value=await r.json()
 if(!r.ok)throw Error(value.error||'Ошибка запроса')
 return value
}
const fmt=x=>Number(x).toLocaleString('ru',{maximumFractionDigits:2})
const names={shop:'Магазин',sku:'Товар',group_key:'Группа',category:'Категория',color_index_eod:'Цвет индекса',price:'Последняя известная цена, ₽',delta:'Изменение цены, %',ratio:'Цена к первой продаже',age:'День партии',since_first:'Дней с первой продажи',weekday:'День недели (пн = 0)',cancel:'Доля отмен ранее',premium:'Доля Premium ранее',bank:'Доля карт Ozon ранее',lag:'Скидка вчера, %',recent:'Скидка магазина за 28 дней',curve:'Скидка по возрасту партии',idx_ozon_value_eod:'Индекс цены',idx_external_value_eod:'Индекс к другим площадкам',comp_ozon_gap:'Цена к мин. конкуренту на Ozon, %',comp_external_gap:'Цена к мин. конкуренту на других площадках, %',comp_ozon_change:'Мин. цена конкурента на Ozon за сутки, %',comp_external_change:'Мин. цена конкурента на других площадках за сутки, %',ozon_actions:'Акции',stock_available:'Остаток, шт.',stock_clusters:'Кластеры с остатком',ads_expense:'Реклама, ₽',drr_total:'ДРР',position_category:'Позиция',hits_view:'Показы',conv_tocart:'Конверсия',shop_review_avg:'Рейтинг магазина',content_rating:'Контент-рейтинг карточки',product_rating:'Оценка товара',product_reviews:'Отзывов на товар',product_reviews_new:'Новых отзывов за день',local_index:'Локальность',before_action:'До старта акции (1 = да)',presale_days:'Дней продаж до акции',action_days:'Дней подряд в акции',boost:'Буст акции, %',action_share:'Доля продаж по акции ранее',multi:'Доля заказов из нескольких товаров ранее',month_day:'День месяца',curve_jump:'Скачок кривой партии за сутки, п. п.',lag_gap:'Скидка вчера минус кривая вчера, п. п.',old_ratio:'Цена к зачёркнутой',min_ratio:'Цена к минимальной',ads_expense_cpc:'Реклама за клики, ₽',ads_expense_cpo:'Реклама за заказы, ₽',auto_action_enabled_eod:'Автоакции включены',curve_prev:'Кривая партии вчера'}
const events={seller_price:'смены цены',buyer_price:'смены цены покупателя',action_in:'входа в акцию',action_out:'выхода из акции',auto_action:'автоакции',price_index:'изменения индекса',cluster_in:'появления в кластере',cluster_out:'ухода из кластера',stock_low:'низкого остатка',ad_campaign:'смены кампании',ad_bid:'смены ставки',card_fail:'сбоя карточки',returns_unchecked:'непроверенных возвратов',cluster_refused:'отказа кластера',clearance:'распродажи',price_reason:'ручной смены цены',other:'ручного события'}
const label=k=>names[k]||(k.startsWith('effect_')?'Прошлый эффект после ':'Дней после ')+(events[k.split('_').slice(1).join('_')]||k.split('_').slice(1).join('_'))
const shopName=s=>data?.shops?.[s]||s
const shopOptions=xs=>[...new Set(xs)].map(x=>'<option value="'+esc(x)+'">'+esc(shopName(x))+'</option>').join('')
const options=(xs,title)=>[...new Set(xs)].map(x=>'<option value="'+esc(x)+'">'+esc(x||title)+'</option>').join('')
function report(d){
 if(!d.last){$('result').innerHTML='<article><h2>Первый расчёт</h2>Нажмите «Обучить сейчас» или «Демо», чтобы посмотреть пример на вымышленных заказах.</article>';return}
 const m=d.metrics
 $('result').innerHTML=(m.preliminary||demo||d.stale?'<div class="notice"><strong>Предварительно — решения не принимать</strong><br>'+(demo?'Демо на вымышленных заказах. ':'')+(d.stale?'Расчёт устарел. ':'')+'Дней с продажами — '+m.history+', нужно '+d.config.days+'. Выигрыш — '+fmt(m.gain)+'%, нужно '+d.config.gain+'%.</div>':'')+
 '<p>Модель показывает связи, а не причины. Расчёт от '+esc(d.last.started.slice(0,10))+'.</p>'+
 '<article><div class="row"><h2>Что важнее всего</h2><div class="row"><select aria-label="Магазин" id="shop">'+shopOptions(d.catalog.map(i=>i.shop))+'</select><button id="pick" aria-expanded="false"></button></div></div>'+
 '<div id="panel" class="panel" hidden><input id="find" type="search" placeholder="Найти группу, SKU, артикул или название" aria-label="Поиск"><div id="list" class="list"></div><div class="row"><button id="clearSel">Сбросить выбор</button><button id="closeSel" class="primary">Готово</button></div></div>'+
 '<div id="chips" class="chips"></div><p><small id="scope"></small></p><div id="bars"></div></article><div id="details"></div>'+
 '<article><h2>Точность · все магазины</h2><small>'+m.test_from+' — '+m.test_to+' · '+m.days+' дн. с продажами · '+m.batches+' партий · '+fmt(m.units)+' шт.</small><div class="cards">'+
 [['Ошибка модели',m.mae],['По дню партии',m.curve],['Как вчера',m.lag]].map(([t,v])=>'<div>'+t+'<br><strong>'+fmt(v)+' п. п.</strong></div>').join('')+'</div>'+
 (m.no_lag!=null?'<p><small>Смещение модели '+signed(m.bias)+' п. п. Без «Скидки вчера» ошибка '+fmt(m.no_lag)+' п. п., без признаков уровня магазина — '+fmt(m.no_shop)+' п. п.</small></p>':'')+
 (m.mae_level!=null?'<p><small>Цель «скидка дня» — ошибка '+fmt(m.mae_level)+' п. п., цель «изменение за сутки» — '+fmt(m.mae_change)+' п. п. Цель меняется в настройках.</small></p>':'')+
 (d.segments?.length?'<details><summary>Точность по срезам</summary><div class="seg"><b>Срез</b><b>Штук</b><b>Модель</b><b>Как вчера</b><b>По дню партии</b><b>Смещение</b>'+d.segments.map(g=>'<span>'+esc(g.segment)+'</span><span>'+fmt(g.units)+'</span><span>'+fmt(g.mae)+'</span><span>'+fmt(g.lag)+'</span><span>'+fmt(g.curve)+'</span><span>'+signed(g.bias)+'</span>').join('')+'</div><small>Ошибка в п. п., меньше — лучше. Смещение: плюс — модель завышает скидку.</small></details>':'')+'<small>Меньше — лучше. Данные по дню партии есть для '+fmt(m.curve_coverage)+'% штук, за вчера — для '+fmt(m.lag_coverage)+'%. Для пропусков взята средняя скидка магазина за прошлые 28 дней, затем средняя по обучению.</small></article>'
 if(!demo && d.last.top10){
  const run=d.last
  const lines=['Аналитика Ozon '+d.version+' · '+run.started,
   m.test_from+' — '+m.test_to+' · '+m.units+' шт.',
   m.preliminary||d.stale?'Предварительно — решения не принимать':'Пороги пройдены',
   run.warning,'Ошибка модели '+fmt(m.mae)+' п. п.','По дню партии '+fmt(m.curve)+' п. п.',
   'Как вчера '+fmt(m.lag)+' п. п.','Выигрыш '+fmt(m.gain)+'%',
   m.mae_level!=null?'Цель «скидка дня» '+fmt(m.mae_level)+' п. п. · цель «изменение за сутки» '+fmt(m.mae_change)+' п. п.':'',
   m.bias!=null?'Смещение прогноза '+fmt(m.bias)+' п. п.':'',
   'Расчёт '+(run.duration??'—')+' с · пик памяти процесса '+(run.peak_mib??'—')+' МиБ',
   'Топ-10 по всем магазинам, средний абсолютный вклад в п. п.',
   ...Object.entries(JSON.parse(run.top10)).map(([k,v],i)=>(i+1)+'. '+label(k)+' — '+fmt(v))]
  const summary=lines.filter(Boolean).join('\n')
  $('result').insertAdjacentHTML('beforeend','<article><details><summary>Отчёт по всем магазинам</summary><pre style="white-space:pre-wrap"></pre></details><button id="copyReport">Скопировать отчёт</button></article>')
  const pre=$('result').querySelector('pre')
  pre.textContent=summary
  $('copyReport').onclick=async()=>{
   try{await navigator.clipboard.writeText(summary);$('copyReport').textContent='Скопировано'}
   catch{pre.parentElement.open=true;$('copyReport').textContent='Выделите и скопируйте текст выше'}
  }
 }
 setupSelection(d)
}
async function load(){
 clearTimeout(timer)
 try{
 const d=data=await api(demo?'demo':'state')
 $('version').textContent='v'+d.version
 $('status').textContent=(demo?'Демо · вымышленные заказы · ':'')+(d.busy?'Идёт расчёт… · ':'')+d.status
 $('run').disabled=$('demo').disabled=d.busy
 $('demo').textContent=demo?'Мои данные':'Демо'
 if(!form.dataset.loaded){for(const [k,v] of Object.entries(d.config))form.elements[k].value=v; form.dataset.loaded=1}
 $('runs').innerHTML=d.runs.map(r=>'<div class="entry">'+esc(r.started.slice(0,16).replace('T',' '))+' · '+({auto:'По расписанию',manual:'Вручную',demo:'Демо'})[r.source]+' · <b>'+({running:'В работе',ok:'Готово',error:'Ошибка'})[r.status]+'</b><br><small>'+esc(r.error||((r.rows??'—')+' строк · '+(r.features??'—')+' признаков · '+(r.duration??'—')+' с'))+(r.peak_mib?' · пик '+fmt(r.peak_mib)+' МиБ':'')+'</small>'+(r.warning?'<p>'+esc(r.warning)+'</p>':'')+'</div>').join('')||'Запусков пока нет'
 const key=(demo?'demo':'real')+':'+(d.last?.id??'')+':'+(d.stale?1:0)
 if(key!==rendered){rendered=key;report(d)}
 if(d.runs[0]?.status==='error' && (d.runs[0].source==='demo')===demo)$('error').textContent='Последний расчёт не удался. См. журнал.'
 if(d.busy)timer=setTimeout(load,1800)
 }catch(e){$('error').textContent=e.message}
}
async function post(path,obj){
 $('error').textContent=''
 try{await api(path,obj);await load();return true}catch(e){$('error').textContent=e.message}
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
const view=()=>store[demo?'demo':'real']??={groups:[],skus:[],feature:null,sku:null,report:null}
const remember=()=>localStorage.setItem('ozonml-ui',JSON.stringify(store))
let token=0,pending,current=null,drawChange=()=>{}
function setupSelection(d){
 const ui=view()
 const shops=[...new Set(d.catalog.map(i=>i.shop))]
 if(!shops.length){$('bars').textContent='Нет строк проверки. Обучите модель заново.';return}
 if(!shops.includes(ui.shop))Object.assign(ui,{shop:shops[0],groups:[],skus:[]})
 $('shop').value=ui.shop
 $('shop').onchange=()=>{Object.assign(ui,{shop:$('shop').value,groups:[],skus:[]});remember();drawList();refresh()}
 $('pick').onclick=()=>{const open=$('panel').hidden;$('panel').hidden=!open;$('pick').setAttribute('aria-expanded',open);if(open)$('find').focus()}
 $('closeSel').onclick=()=>{$('panel').hidden=true;$('pick').setAttribute('aria-expanded',false)}
 $('clearSel').onclick=()=>{ui.groups=[];ui.skus=[];remember();drawList();refresh()}
 $('find').oninput=drawList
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
const product=i=>[i.sku,i.offer_id,i.name].filter(Boolean).join(' · ')
function drawList(){
 const ui=view(),q=$('find').value.trim().toLowerCase()
 const items=data.catalog.filter(i=>i.shop===ui.shop)
 const groups=[...new Set(items.map(i=>i.grp))]
 $('list').innerHTML=groups.map(g=>{
  const own=items.filter(i=>i.grp===g)
  const hitGroup=!q||g.toLowerCase().includes(q)
  const shown=hitGroup?own:own.filter(i=>product(i).toLowerCase().includes(q))
  if(!shown.length)return ''
  const units=own.reduce((a,i)=>a+i.units,0)
  return '<div class="grp">'+(g?'<label><input type="checkbox" data-kind="g" value="'+esc(g)+'"'+(ui.groups.includes(g)?' checked':'')+'> <b>'+esc(g)+'</b> <small>'+own.length+' тов. · '+fmt(units)+' шт.</small></label>':'<small>Без группы</small>')+
  shown.map(i=>'<label class="sku"><input type="checkbox" data-kind="s" value="'+esc(i.sku)+'"'+(ui.skus.includes(i.sku)?' checked':'')+'> '+esc(product(i))+' <small>'+fmt(i.units)+' шт.</small></label>').join('')+'</div>'
 }).join('')||'<p>Ничего не найдено</p>'
 drawChips()
}
function drawChips(){
 const ui=view(),n=ui.groups.length+ui.skus.length
 $('pick').textContent=n?'Выбрано: '+(ui.groups.length?ui.groups.length+' гр.':'')+(ui.groups.length&&ui.skus.length?', ':'')+(ui.skus.length?ui.skus.length+' тов.':'')+' ▾':'Все группы и товары ▾'
 const names=Object.fromEntries(data.catalog.filter(i=>i.shop===ui.shop).map(i=>[i.sku,product(i)]))
 $('chips').innerHTML=ui.groups.map(g=>'<button class="chip" data-kind="g" data-v="'+esc(g)+'" title="Убрать">Группа: '+esc(g)+' ×</button>').join('')+
  ui.skus.map(k=>'<button class="chip" data-kind="s" data-v="'+esc(k)+'" title="Убрать">Товар: '+esc(names[k]||k)+' ×</button>').join('')
}
async function refresh(){
 const ui=view(),mine=++token
 $('scope').textContent='Считаю…'
 try{
  const r=await api('explore',{demo,shop:ui.shop,groups:ui.groups,skus:ui.skus,feature:ui.feature})
  if(mine!==token)return
  current=r
  const n=ui.groups.length+ui.skus.length
  $('scope').textContent=(n?'Выбранные группы и товары':'Весь магазин «'+shopName(ui.shop)+'»')+' · '+fmt(r.units)+' шт. за период проверки · средний вклад по модулю, п. п.'
  const used=r.items.filter(i=>i.magnitude>0),unused=r.items.filter(i=>!(i.magnitude>0))
  $('bars').innerHTML=used.slice(0,10).map(i=>'<div class="factor"><div class="row"><span>'+esc(label(i.feature))+' <small>'+esc(i.direction)+(i.filled<99.5?' · заполнено '+fmt(i.filled)+'%':'')+'</small></span><b>'+fmt(i.magnitude)+'</b></div><div class="track"><div style="width:'+100*i.magnitude/used[0].magnitude+'%"></div></div></div>').join('')+(unused.length?'<details><summary>Не используются моделью: '+unused.length+'</summary><small>'+unused.map(i=>esc(label(i.feature))+' — заполнено '+fmt(i.filled)+'%').join(' · ')+'</small><p><small>Модель не нашла в этих факторах ничего, чего нет в остальных, или значения пустые и не меняются.</small></p></details>':'')||'Нет продаж в выбранном за период проверки'
  renderDetails(r)
 }catch(e){if(mine===token)$('scope').textContent=e.message}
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
  '<article><h2>Скачать отчёт</h2><p><small>По группам и товарам, выбранным выше. Если ничего не выбрано — по всему магазину. Файл CSV открывается в Excel.</small></p>'+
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
  $('download').onclick=downloadReport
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
async function downloadReport(){
 const ui=view(),features=chosenFeatures()
 $('dlstate').textContent='Готовлю…'
 try{
  const r=await fetch('/api/report',{method:'POST',headers:{'X-Ozon-ML':'1'},body:JSON.stringify({demo,shop:ui.shop,groups:ui.groups,skus:ui.skus,features,
   labels:Object.fromEntries(current.items.map(i=>[i.feature,label(i.feature)])),separate:$('separate').checked,together:$('together').checked})})
  if(!r.ok)throw Error((await r.json()).error||'Ошибка запроса')
  const a=document.createElement('a')
  a.href=URL.createObjectURL(await r.blob())
  const lat={А:'A',В:'B',Е:'E',К:'K',М:'M',Н:'H',О:'O',Р:'P',С:'C',Т:'T',Х:'X'}
  a.download='ozon_ml_'+[...shopName(ui.shop)].map(c=>/[\w-]/.test(c)?c:lat[c.toUpperCase()]||'_').join('')+'_'+data.last.started.slice(0,10)+'.csv'
  document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(a.href),1000)
  $('dlstate').textContent=''
 }catch(e){$('dlstate').textContent=e.message}
}
