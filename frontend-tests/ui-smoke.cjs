/* Browser tests against explicit HTTP fixtures. Fixtures are never shipped by Go. */
const {chromium} = require('playwright');
const http = require('node:http');
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const ROOT = path.resolve(__dirname,'..');
let requests=0, failCreate=false, throttle=false, healthDown=false;
let bookings=[
  {id:1,resource_id:'meeting-room-a',user_id:'member:1',slot_start:'2026-12-30T10:00:00Z',status:'active',created_at:'2026-12-21T08:00:00Z'},
  {id:2,resource_id:'workplace-01',user_id:'member:2',slot_start:'2026-12-30T11:00:00Z',status:'active',created_at:'2026-12-21T07:00:00Z'},
  {id:3,resource_id:'equipment-01',user_id:'member:1',slot_start:'2026-12-30T12:00:00Z',status:'cancelled',created_at:'2026-12-21T06:00:00Z'},
];
const reads=new Set();
const fixture=http.createServer(async(req,res)=>{
  const url=new URL(req.url,'http://127.0.0.1');
  const files={'/':'index.html','/ui/app.js':'app.js','/ui/style.css':'style.css'};
  if(files[url.pathname]){
    res.setHeader('Content-Security-Policy',"default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; base-uri 'none'; frame-ancestors 'none'; form-action 'none'");
    res.setHeader('Content-Type',url.pathname.endsWith('.js')?'text/javascript':url.pathname.endsWith('.css')?'text/css':'text/html');
    return res.end(fs.readFileSync(path.join(ROOT,'frontend',files[url.pathname])));
  }
  requests++;
  const respond=(code,body,headers={})=>{res.writeHead(code,{'Content-Type':'application/json',...headers});res.end(JSON.stringify(body));};
  if(throttle)return respond(429,{error:'rate limited'});
  const token=(req.headers.authorization||'').replace('Bearer ','');
  const role=token==='a'.repeat(64)?'admin':token==='b'.repeat(64)?'member':token==='c'.repeat(64)?'viewer':null;
  if(!role)return respond(401,{error:'invalid token'});
  let raw='';for await(const chunk of req)raw+=chunk;
  const body=raw?JSON.parse(raw):{};
  if(url.pathname==='/session')return respond(200,{id:role==='admin'?'admin:bootstrap':'member:1',role});
  if(url.pathname==='/health')return respond(healthDown?503:200,{postgres:healthDown?'down':'ok',redis:'ok',rabbitmq:'ok'});
  if(url.pathname==='/users'&&req.method==='POST'){
    if(role!=='admin')return respond(403,{error:'forbidden'});
    return respond(201,{id:'member:new',name:body.name,role:body.role,token:'b'.repeat(64)});
  }
  if(url.pathname==='/bookings'&&req.method==='GET')return respond(200,{items:role==='member'?bookings.filter(b=>b.user_id==='member:1'):bookings,limit:50});
  if(url.pathname==='/bookings'&&req.method==='POST'){
    if(role==='viewer')return respond(403,{error:'forbidden'});
    if(failCreate){failCreate=false;return respond(409,{error:'слот уже занят'});}
    assert.ok(body.resource_id);assert.ok(body.slot_start);assert.equal(body.user_id,undefined);
    const b={id:4,resource_id:body.resource_id,slot_start:body.slot_start,user_id:'admin:bootstrap',status:'active',created_at:new Date().toISOString()};
    bookings.unshift(b);return respond(201,b);
  }
  const id=Number(url.pathname.split('/')[2]);const b=bookings.find(x=>x.id===id);
  if(b&&req.method==='GET'){const cache=reads.has(id)?'HIT':'MISS';reads.add(id);return respond(200,b,{'X-Cache':cache});}
  if(b&&req.method==='DELETE'){if(role==='viewer')return respond(403,{error:'forbidden'});b.status='cancelled';return respond(200,b);}
  respond(404,{error:'not found'});
});

(async()=>{
  await new Promise(resolve=>fixture.listen(0,'127.0.0.1',resolve));
  const base='http://127.0.0.1:'+fixture.address().port;
  const browser=await chromium.launch({executablePath:process.env.CHROMIUM_PATH||undefined,headless:true,args:['--no-sandbox']});
  const context=await browser.newContext({viewport:{width:1440,height:1000},timezoneId:'Europe/Moscow'});
  const page=await context.newPage();const errors=[];
  page.on('pageerror',error=>errors.push(error.message));
  const login=async(token)=>{await page.fill('#token',token);await page.locator('#login-form button').click();await page.locator('#authenticated').waitFor({state:'visible'});await page.waitForFunction(()=>document.querySelectorAll('#booking-rows tr').length>0);};
  try{
    await page.goto(base);await page.locator('#login-form').waitFor();
    assert.equal(requests,0,'login page must not probe API');
    await login('a'.repeat(64));
    assert.equal(await page.locator('#booking-rows tr').count(),3);
    assert.equal(await page.locator('#active-count').textContent(),'2');
    const beforeIdle=requests;await page.waitForTimeout(1200);assert.equal(requests,beforeIdle,'no automatic polling');
    assert.equal(await page.evaluate(()=>localStorage.length+sessionStorage.length),0,'no saved token');
    if(process.env.SCREENSHOT)await page.screenshot({path:process.env.SCREENSHOT,fullPage:true});
    await page.fill('#resource','<img src=x onerror=alert(1)>');
    const tomorrow=await page.evaluate(()=>{const d=new Date(Date.now()+86400000);return `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`;});
    await page.fill('#day',tomorrow);await page.selectOption('#hour','14');await page.click('#create-button');
    await page.waitForFunction(()=>document.querySelectorAll('#booking-rows tr').length===4);
    assert.equal(await page.locator('#booking-rows img').count(),0,'resource must be rendered as text');
    assert.ok((await page.locator('#booking-rows').textContent()).includes('<img src=x onerror=alert(1)>'));
    await page.getByRole('button',{name:'Открыть бронь 4',exact:true}).click();
    await page.locator('#detail-dialog').waitFor({state:'visible'});
    assert.ok((await page.locator('#cache-result').textContent()).startsWith('MISS'));
    await page.click('#read-again');await page.waitForFunction(()=>document.querySelector('#cache-result').textContent.startsWith('HIT'));
    await page.click('#cancel-booking');await page.click('#confirm-cancel');
    await page.locator('#detail-dialog').waitFor({state:'hidden'});
    assert.equal(await page.locator('#cancelled-count').textContent(),'2');
    failCreate=true;await page.click('#create-button');await page.waitForFunction(()=>document.querySelector('#notice').textContent.includes('уже забронирован'));
    assert.equal(await page.locator('#booking-rows tr').count(),4,'conflict must not add a row');
    const beforeFilter=requests;await page.fill('#search','no-matching-resource');
    assert.equal(await page.locator('#booking-rows tr').count(),0);assert.equal(requests,beforeFilter);
    await page.fill('#search','');
    await page.locator('[data-view="system"]').click();healthDown=true;await page.click('#check-health');
    await page.waitForFunction(()=>document.querySelector('[data-health="postgres"]').textContent==='Недоступен');
    assert.equal(await page.locator('[data-health="redis"]').textContent(),'Доступен');
    await page.locator('#users-nav').click();await page.fill('#username','masha');await page.locator('#user-form button').click();
    await page.locator('#token-dialog').waitFor({state:'visible'});assert.equal(await page.inputValue('#new-token'),'b'.repeat(64));
    await page.locator('[data-close="token-dialog"]').click();assert.equal(await page.inputValue('#new-token'),'');
    await page.click('#logout');await login('c'.repeat(64));
    assert.equal(await page.locator('#booking-form').isVisible(),false);assert.equal(await page.locator('#users-nav').isVisible(),false);
    await page.getByRole('button',{name:'Открыть бронь 1',exact:true}).click();await page.locator('#detail-dialog').waitFor({state:'visible'});
    assert.equal(await page.locator('#cancel-booking').isVisible(),false);
    await page.locator('[data-close="detail-dialog"]').click();
    await page.setViewportSize({width:390,height:844});
    assert.equal(await page.locator('#logout').isVisible(),true,'mobile logout must remain available');
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'no whole-page horizontal overflow');
    await page.click('#logout');await login('b'.repeat(64));
    assert.equal(await page.locator('#booking-rows tr').count(),2);
    throttle=true;await page.click('#refresh');await page.waitForFunction(()=>document.querySelector('#notice').textContent.includes('лимит WAF'));
    assert.equal(await page.locator('#refresh').isDisabled(),true);
    assert.deepEqual(errors,[]);
    console.log('PASS browser: admin login/list/create/cancel; MISS→HIT; conflict; XSS-safe text; filtering without requests; degraded health; user token lifecycle; viewer controls; member scope; mobile layout/logout; 429 cooldown; no token storage; no polling; no JS errors');
  }finally{await browser.close();fixture.close();}
})().catch(error=>{console.error(error);fixture.close();process.exitCode=1;});
