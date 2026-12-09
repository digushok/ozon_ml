const $=id=>document.getElementById(id)
const esc=x=>String(x??'—').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;')
let demo=false,timer,data
const form=document.querySelector('form')
async function api(path,obj){
 const r=await fetch('/api/'+path,obj?{method:'POST',headers:{'X-Ozon-ML':'1'},body:JSON.stringify(obj)}:{})
 const value=await r.json()
 if(!r.ok)throw Error(value.error||'Ошибка запроса')
 return value
}
const fmt=x=>Number(x).toLocaleString('ru',{maximumFractionDigits:2})
const names={shop:'Магазин',sku:'Товар',group_key:'Группа',category:'Категория',color_index_eod:'Цвет индекса',price:'Последняя известная цена, ₽',delta:'Изменение цены, %',ratio:'Цена к первой продаже',age:'День партии',weekday:'День недели (пн = 0)',cancel:'Доля отмен ранее',premium:'Доля Premium ранее',bank:'Доля карт Ozon ранее',lag:'Скидка вчера, %',recent:'Скидка магазина за 28 дней',curve:'Скидка по возрасту партии',idx_ozon_value_eod:'Индекс цены',idx_external_value_eod:'Индекс к другим площадкам',comp_ozon_gap:'Цена к мин. конкуренту на Ozon, %',comp_external_gap:'Цена к мин. конкуренту на других площадках, %',comp_ozon_change:'Мин. цена конкурента на Ozon за сутки, %',comp_external_change:'Мин. цена конкурента на других площадках за сутки, %',ozon_actions:'Акции',stock_available:'Остаток, шт.',stock_clusters:'Кластеры с остатком',ads_expense:'Реклама, ₽',drr_total:'ДРР',position_category:'Позиция',hits_view:'Показы',conv_tocart:'Конверсия',shop_review_avg:'Рейтинг магазина',local_index:'Локальность'}
const events={seller_price:'смены цены',buyer_price:'смены цены покупателя',action_in:'входа в акцию',action_out:'выхода из акции',auto_action:'автоакции',price_index:'изменения индекса',cluster_in:'появления в кластере',cluster_out:'ухода из кластера',stock_low:'низкого остатка',ad_campaign:'смены кампании',ad_bid:'смены ставки',card_fail:'сбоя карточки',returns_unchecked:'непроверенных возвратов',cluster_refused:'отказа кластера',clearance:'распродажи',price_reason:'ручной смены цены',other:'ручного события'}
const label=k=>names[k]||(k.startsWith('effect_')?'Прошлый эффект после ':'Дней после ')+(events[k.split('_').slice(1).join('_')]||k.split('_').slice(1).join('_'))
const options=(xs,title)=>[...new Set(xs)].map(x=>'<option value="'+esc(x)+'">'+esc(x||title)+'</option>').join('')
function report(d){
 if(!d.last){$('result').innerHTML='<article><h2>Первый расчёт</h2>Нажмите «Обучить сейчас» или «Демо», чтобы посмотреть пример на вымышленных заказах.</article>';return}
 const m=d.metrics
 $('result').innerHTML=(m.preliminary||demo||d.stale?'<div class="notice"><strong>Предварительно — решения не принимать</strong><br>'+(demo?'Демо на вымышленных заказах. ':'')+(d.stale?'Расчёт устарел. ':'')+'Дней с продажами — '+m.history+', нужно '+d.config.days+'. Выигрыш — '+fmt(m.gain)+'%, нужно '+d.config.gain+'%.</div>':'')+
 '<p>Модель показывает связи, а не причины. Расчёт от '+esc(d.last.started.slice(0,10))+'.</p>'+
 '<article><div class="row"><h2>Что важнее всего</h2><div class="row"><select aria-label="Магазин" id="shop">'+options(d.items.map(i=>i.shop))+'</select><select aria-label="Группа" id="grp"></select></div></div><p><small>Средний вклад по модулю, п. п.</small></p><div id="bars"></div></article><div id="details"></div>'+
 '<article><h2>Точность · все магазины</h2><small>'+m.test_from+' — '+m.test_to+' · '+m.days+' дн. с продажами · '+m.batches+' партий · '+fmt(m.units)+' шт.</small><div class="cards">'+
 [['Ошибка модели',m.mae],['По дню партии',m.curve],['Как вчера',m.lag]].map(([t,v])=>'<div>'+t+'<br><strong>'+fmt(v)+' п. п.</strong></div>').join('')+'</div><small>Меньше — лучше. Данные по дню партии есть для '+fmt(m.curve_coverage)+'% штук, за вчера — для '+fmt(m.lag_coverage)+'%. Для пропусков взята средняя скидка магазина за прошлые 28 дней, затем средняя по обучению.</small></article>'
 if(!demo && d.last.top10){
  const run=d.last
  const lines=['Аналитика Ozon '+d.version+' · '+run.started,
   m.test_from+' — '+m.test_to+' · '+m.units+' шт.',
   m.preliminary||d.stale?'Предварительно — решения не принимать':'Пороги пройдены',
   run.warning,'Ошибка модели '+fmt(m.mae)+' п. п.','По дню партии '+fmt(m.curve)+' п. п.',
   'Как вчера '+fmt(m.lag)+' п. п.','Выигрыш '+fmt(m.gain)+'%',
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
 $('shop').onchange=()=>{
  $('grp').innerHTML=options(['',...d.items.filter(i=>i.shop===$('shop').value).map(i=>i.grp)],'Все группы')
  $('grp').onchange()
 }
 $('grp').onchange=()=>{
  const rows=d.items.filter(i=>i.shop===$('shop').value&&i.grp===$('grp').value)
  $('bars').innerHTML=rows.slice(0,10).map(i=>'<div class="factor"><div class="row"><span>'+esc(label(i.feature))+' <small>'+esc(i.direction)+'</small></span><b>'+fmt(i.magnitude)+'</b></div><div class="track"><div style="width:'+100*i.magnitude/rows[0].magnitude+'%"></div></div></div>').join('')||'Нет заметных вкладов'
  renderDetails(d,rows)
 }
 $('shop').onchange()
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
 report(d)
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
function renderDetails(d,rows){
 const shop=$('shop').value, group=$('grp').value
 const bins=d.bins.filter(b=>b.shop===shop&&b.grp===group)
 const changes=d.changes.filter(b=>b.shop===shop&&(!group||b.grp===group))
 const predictions=d.predictions.filter(p=>p.shop===shop&&(!group||p.grp===group))
 const skus=[...changes,...predictions].map(p=>p.sku).sort()
 $('details').innerHTML='<article><div class="row"><h2>Как скидка зависит от фактора</h2><select id="feature" aria-label="Фактор">'+
 rows.filter(i=>bins.some(b=>b.feature===i.feature)).map(i=>'<option value="'+esc(i.feature)+'">'+esc(label(i.feature))+'</option>').join('')+
 '</select></div><p><small>Слева от нуля фактор снижает оценку модели, справа — повышает. Рядом указана фактическая скидка.</small></p><div id="chart"></div></article>'+
 '<article><div class="row"><h2>Почему изменилась скидка вчера</h2><select aria-label="Товар" id="sku">'+options(skus)+'</select></div><div id="change"></div><div id="future"></div></article>'
 $('feature').onchange=()=>{
  const points=bins.filter(b=>b.feature===$('feature').value)
  const max=Math.max(...points.map(p=>Math.abs(p.effect)),0.001)
  $('chart').innerHTML=points.map(p=>{
   const width=Math.abs(p.effect)*50/max
   return '<div class="bin"><span>'+esc(p.label)+'<br><small>'+fmt(p.units)+' шт.</small></span><div class="axis"><i style="background:'+(p.effect<0?'#c2683c':'#109576')+';left:'+(p.effect<0?50-width:50)+'%;width:'+width+'%"></i></div><span>'+signed(p.effect)+' п. п.<br><small>Факт '+fmt(p.discount)+'%</small></span></div>'
  }).join('')||'Нет значений за период проверки'
 }
 $('sku').onchange=()=>{
  const a=changes.filter(c=>c.sku===$('sku').value),r=a[0]
  $('change').innerHTML=!r?'<p>Нет продаж с известной оплатой за оба дня.</p>':
  '<p>'+esc(r.day)+' к предыдущему дню · факт <b>'+signed(r.actual)+' п. п.</b></p><p>Модель объясняет '+signed(r.estimated)+' п. п. Остаток '+signed(r.actual-r.estimated)+' п. п.</p>'+
  a.filter(c=>Math.abs(c.effect)>=0.005).map(c=>'<div class="entry row"><span>'+esc(label(c.feature))+'<br><small>'+esc(c.old_value)+' → '+esc(c.new_value)+'</small></span><b>'+signed(c.effect)+' п. п.</b></div>').join('')
  const future=predictions.filter(p=>p.sku===$('sku').value)
  $('future').innerHTML=future.length?'<h2>Ожидаемая скидка</h2><div class="cards">'+future.map(p=>'<div>'+esc(p.date_msk)+'<br><strong>'+fmt(p.discount_pct)+'%</strong></div>').join('')+'</div><small>При последней известной цене продавца. На второй день вместо вчерашней скидки используется прогноз на первый. Точность этих прогнозов отдельно не проверялась.</small>':''
 }
 $('feature').onchange()
 $('sku').onchange()
}
