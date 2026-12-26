"""Run with Python and Playwright. All requests terminate in the route fixture."""
from playwright.sync_api import sync_playwright
from pathlib import Path
from urllib.parse import urlparse,parse_qs
root=Path(__file__).resolve().parents[1]/'phone-ui'
with sync_playwright() as pw:
 b=pw.chromium.launch(channel='chrome',args=['--mute-audio'])
 p=b.new_page(viewport={'width':390,'height':844},service_workers='block')
 err=[];masks=[];active=False;bad=False
 p.on('pageerror',lambda e:err.append(str(e)))
 def route(r):
  global active,bad
  req=r.request
  url=urlparse(req.url)
  assert url.hostname=='glove.invalid',req.url
  fn=url.path.rsplit('/',1)[-1]
  if fn in ('software.html','software.js','software-audio.js','software.css'):
   r.fulfill(path=str(root/fn));return
  if fn in ('state','status'):
   ids=[1,2,3,4,5] if not bad else [1,2,3,4,5,6]
   axes=[dict(id=i,position=400+i,position_valid=True,sample_age_ms=10,calibration_valid=True,min=100,max=900,allowed_min=80,allowed_max=920) for i in ids]
   r.fulfill(json=dict(axes=len(ids),first_id=1,piano_ids=ids,model='SC09',mode='train',mask=0,active=active,encoder_range=1023,feedback=axes,elapsed_ms=0,tempo=100))
  elif fn=='library':r.fulfill(json=dict(ready=True,slots=[],count=0,free=3000))
  elif fn=='train':
   masks.append(int(parse_qs(req.post_data)['mask'][0]));active=True;r.fulfill(json={'ok':True})
  else:
   if fn=='stop':active=False
   r.fulfill(json={'ok':True})
 p.route('**/*',route);p.goto('http://glove.invalid/software.html')
 p.set_default_timeout(2500)
 p.wait_for_function('document.querySelector("#meter-value-5")?.innerText==="405"')
 assert p.locator('.position-meter').count()==5
 assert p.locator('.finger-name small').all_text_contents()==['ID1','ID2','ID3','ID4','ID5']
 print(p.locator('.finger-name').all_text_contents(),p.locator('.meter-value').all_text_contents())
 assert p.locator('.meter-value').all_text_contents()==[str(401+i) for i in range(5)]
 p.evaluate("document.querySelector('#sound').checked=false")
 for i in [0,4,1,2,3,0,4,1,2,3]:
  p.click('#finger-'+str(i))
 p.click('#stop')
 assert masks==[1,17,19,23,31,30,14,12,8,0],masks
 print('masks',masks)
 for width in (320,390,460,768,1440):
  p.set_viewport_size({'width':width,'height':844})
  assert p.evaluate('document.body.scrollWidth')<=width
 p.click('#finger-0')
 p.wait_for_function("document.querySelector('#finger-0').getAttribute('aria-pressed')==='true'")
 bad=True
 p.wait_for_function("document.querySelector('#finger-0').disabled")
 assert '不匹配' in p.inner_text('#connection')
 p.reload();p.wait_for_timeout(550)
 assert p.locator('#finger-4').is_disabled()
 assert '不匹配' in p.inner_text('#connection')
 assert len(masks)==11 and masks[-1]==1
 print('PASS: mobile five-key feedback, mask order, old-layout rejection during training and after reload')
 print('pageerrors',err)
 assert not err
 b.close()
