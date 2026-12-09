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
const names={shop:'Магазин',sku:'Товар',group_key:'Группа',category:'Категория',color_index_eod:'Цвет индекса',price:'Цена продавца, ₽',delta:'Изменение цены, %',ratio:'Цена к первой продаже',age:'День партии',weekday:'День недели (пн = 0)',cancel:'Доля отмен',premium:'Доля Premium',bank:'Доля карт Ozon',lag:'Скидка вчера, %',recent:'Скидка магазина за 28 дней',curve:'Скидка по возрасту партии',idx_ozon_value_eod:'Индекс цены',ozon_actions:'Акции',stock_available:'Остаток, шт.',stock_clusters:'Кластеры с остатком',ads_expense:'Реклама, ₽',drr_total:'ДРР',position_category:'Позиция',hits_view:'Показы',conv_tocart:'Конверсия',shop_review_avg:'Рейтинг магазина',local_index:'Локальность'}
const events={seller_price:'смены цены',buyer_price:'смены цены покупателя',action_in:'входа в акцию',action_out:'выхода из акции',auto_action:'автоакции',price_index:'изменения индекса',cluster_in:'появления в кластере',cluster_out:'ухода из кластера',stock_low:'низкого остатка',ad_campaign:'смены кампании',ad_bid:'смены ставки',card_fail:'сбоя карточки',returns_unchecked:'непроверенных возвратов',cluster_refused:'отказа кластера',clearance:'распродажи',price_reason:'ручной смены цены',other:'ручного события'}
const label=k=>names[k]||'Дней после '+(events[k.slice(6)]||k.slice(6))
const options=(xs,title)=>[...new Set(xs)].map(x=>'<option value="'+esc(x)+'">'+esc(x||title)+'</option>').join('')
function report(d){
 if(!d.last){$('result').innerHTML='<article><h2>Первый расчёт</h2>Нажмите «Обучить сейчас» или «Демо», чтобы посмотреть пример на вымышленных заказах.</article>';return}
 const m=d.metrics
 $('result').innerHTML=(m.preliminary||demo?'<div class="notice"><strong>Предварительно — решения не принимать</strong><br>'+(demo?'Демо на вымышленных заказах. ':'')+'Дней с продажами — '+m.history+', нужно '+d.config.days+'. Выигрыш — '+fmt(m.gain)+'%, нужно '+d.config.gain+'%.</div>':'')+
 '<p>Модель показывает связи, а не причины. Расчёт от '+esc(d.last.started.slice(0,10))+'.</p>'+
 '<article><div class="row"><h2>Что важнее всего</h2><div class="row"><select aria-label="Магазин" id="shop">'+options(d.items.map(i=>i.shop))+'</select><select aria-label="Группа" id="grp"></select></div></div><p><small>Средний вклад по модулю, п. п.</small></p><div id="bars"></div></article><div id="details"></div>'+
 '<article><h2>Точность · все магазины</h2><small>'+m.test_from+' — '+m.test_to+' · '+m.days+' дн. с продажами · '+m.batches+' партий · '+fmt(m.units)+' шт.</small><div class="cards">'+
 [['Ошибка модели',m.mae],['По дню партии',m.curve],['Как вчера',m.lag]].map(([t,v])=>'<div>'+t+'<br><strong>'+fmt(v)+' п. п.</strong></div>').join('')+'</div><small>Меньше — лучше. Данные по дню партии есть для '+fmt(m.curve_coverage)+'% штук, за вчера — для '+fmt(m.lag_coverage)+'%. Для пропусков взята средняя скидка магазина за прошлые 28 дней, затем средняя по обучению.</small></article>'
 $('shop').onchange=()=>{
  $('grp').innerHTML=options(['',...d.items.filter(i=>i.shop===$('shop').value).map(i=>i.grp)],'Все группы')
  $('grp').onchange()
 }
 $('grp').onchange=()=>{
  const rows=d.items.filter(i=>i.shop===$('shop').value&&i.grp===$('grp').value)
  $('bars').innerHTML=rows.slice(0,10).map(i=>'<div class="factor"><div class="row"><span>'+esc(label(i.feature))+' <small>'+esc(i.direction)+'</small></span><b>'+fmt(i.magnitude)+'</b></div><div class="track"><div style="width:'+100*i.magnitude/rows[0].magnitude+'%"></div></div></div>').join('')||'Нет заметных вкладов'
  if(typeof details==='function')details(d,rows)
 }
 $('shop').onchange()
}
async function load(){
 clearTimeout(timer)
 try{
 const d=data=await api(demo?'demo':'state')
 $('version').textContent='v'+d.version
 $('status').textContent=(demo?'Демо · вымышленные заказы · ':'')+(d.busy?'Идёт расчёт…':d.status)
 $('run').disabled=$('demo').disabled=d.busy
 $('demo').textContent=demo?'Мои данные':'Демо'
 if(!form.dataset.loaded){for(const [k,v] of Object.entries(d.config))form.elements[k].value=v; form.dataset.loaded=1}
 $('runs').innerHTML=d.runs.map(r=>'<div class="entry">'+esc(r.started.slice(0,16).replace('T',' '))+' · '+({auto:'По расписанию',manual:'Вручную',demo:'Демо'})[r.source]+' · <b>'+({running:'В работе',ok:'Готово',error:'Ошибка'})[r.status]+'</b><br><small>'+esc(r.error||((r.rows??'—')+' строк · '+(r.features??'—')+' признаков · '+(r.duration??'—')+' с'))+'</small></div>').join('')||'Запусков пока нет'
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
form.onsubmit=async e=>{e.preventDefault();if(await post('config',Object.fromEntries(new FormData(form))))document.querySelector('output').textContent='Сохранено'}
load()
