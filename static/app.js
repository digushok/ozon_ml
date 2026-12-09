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
function report(d){
 $('result').innerHTML=d.last?'<article><h2>Данные готовы</h2>'+d.last.rows+' строк · '+d.last.features+' признаков</article>':'<article><h2>Первый расчёт</h2>Запустите расчёт или откройте демо на вымышленных заказах.</article>'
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
