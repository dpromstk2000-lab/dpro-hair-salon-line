"""Read-only, local Chromium QA. No request is sent to Worker, Supabase or LINE."""
import http.server, threading, pathlib, json, re, subprocess, hashlib
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright
import fitz
from collections import Counter
ROOT=pathlib.Path.cwd(); OUT=ROOT/'hair-r13-qa-output'; OUT.mkdir(exist_ok=True)
BASE='51b893184d17db17ccf275643166d6df9bd06463'
ROLES={'owner':'owner.html','ipad':'owner-ipad.html','staff':'staff.html','member':'member.html','booking':'index.html'}
EXPECTED={'owner':31,'ipad':9,'staff':8,'member':6,'booking':6}
report={'mode':'offline actual HTML / Chromium; no live API; no production writes','checks':[],'blocked_requests':[],'failures':[]}
class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self,*_):pass
server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Quiet);port=server.server_address[1];threading.Thread(target=server.serve_forever,daemon=True).start(); origin=f'http://127.0.0.1:{port}'
def check(label,fn):
    try: fn();report['checks'].append(label);print('PASS',label,flush=True)
    except Exception as e:report['failures'].append({'test':label,'error':str(e)});print('FAIL',label,str(e),flush=True)
def integrity():
    for p in ['config.js','public-demo/config.js','hair-calendar.js','public-demo/hair-calendar.js','CONTENT_PACKAGE.json','public-demo/CONTENT_PACKAGE.json']:
        old=subprocess.check_output(['git','show',f'{BASE}:{p}']);assert old==(ROOT/p).read_bytes(),p
    for d in ['', 'public-demo/']:
        for f in ROLES.values():
            path=d+f;old=subprocess.check_output(['git','show',f'{BASE}:{path}']).decode();new=(ROOT/path).read_text();pattern=r'<script\b(?![^>]*\bsrc=)[^>]*>([\s\S]*?)</script>'
            assert re.findall(pattern,old)==re.findall(pattern,new),path
check('business scripts and config unchanged',integrity)
with sync_playwright() as p:
    browser=p.chromium.launch()
    def make(width,height,touch=False):
        c=browser.new_context(viewport={'width':width,'height':height},has_touch=touch,is_mobile=touch,device_scale_factor=1,locale='ja-JP')
        def gate(route):
            req=route.request; u=urlsplit(req.url)
            if req.url.startswith(origin+'/') and req.method in ('GET','HEAD'):
                route.continue_()
            else:
                report['blocked_requests'].append({'method':req.method,'host':u.hostname,'path':u.path});route.abort()
        c.route('**/*',gate);return c,c.new_page()
    def goto(page,path):page.goto(origin+'/'+path,wait_until='domcontentloaded',timeout=20000)
    for prefix in ('','public-demo/'):
        for role,file in ROLES.items():
            def entry(role=role,file=file,prefix=prefix):
                c,page=make(1280,900)
                try:
                    goto(page,prefix+file+('?demo=1' if prefix else ''))
                    if role=='owner':
                        page.locator('#hairSupportDashboard a').first.wait_for();assert page.locator('#hairSupportDashboard a').count()==3
                        page.locator('#hairSupportSidebar').click()
                    else:page.get_by_role('button',name='操作サポート',exact=True).click()
                    dlg=page.locator('dialog.hair-support-r13-dialog');dlg.wait_for();assert dlg.locator('a').count()==3
                    for i,a in enumerate(dlg.locator('a').all()):
                        href=a.get_attribute('href');assert a.get_attribute('target')=='_blank';assert ('role='+role in href) if i!=1 else ('public-demo/owner.html?demo=1&tutorial=restart' in href)
                    with page.expect_popup() as pp:dlg.locator('a[data-support=guide]').click()
                    child=pp.value;child.locator('#article h2').wait_for();assert child.locator(f'[data-role="{role}"]').get_attribute('aria-pressed')=='true';child.close();assert page.locator('dialog[open]').count()==1
                    dlg.get_by_role('button',name='閉じる').click();assert page.locator('dialog[open]').count()==0
                finally:c.close()
            check('entry '+prefix+role,entry)
    for width,height in [(1440,900),(768,1024),(390,844),(320,568)]:
        def guide(width=width,height=height):
            c,page=make(width,height,width<=390)
            try:
                goto(page,'hair-operation-guide-r11.html?role=owner&demo=1');page.locator('#article h2').wait_for();assert page.locator('#roles button').count()==5
                for role,count in EXPECTED.items():
                    page.locator(f'#roles [data-role={role}]').click();assert page.locator('#topics button').count()==count
                    ids=page.locator('#topics button').evaluate_all('(els)=>els.map(e=>e.dataset.id)')
                    for i,id in enumerate(ids):
                        if width<=700:page.locator('#select').select_option(id)
                        else:page.locator(f'#topics [data-id="{id}"]').click()
                        assert page.locator('#select').input_value()==id;assert page.locator(f'#topics [data-id="{id}"]').get_attribute('aria-current')=='true';assert page.locator('#article ol li').count()>=2
                    assert page.locator('#article').evaluate('(e)=>e.scrollWidth<=e.clientWidth+2');assert page.locator('#article').get_by_text('困ったとき・よくある質問',exact=True).count()==1
                page.screenshot(path=str(OUT/f'guide-{width}.png'),full_page=True)
            finally:c.close()
        check(f'guide all 60 topics width {width}',guide)
    def print_all():
        c,page=make(1280,900)
        try:
            goto(page,'hair-support-print.html?role=owner');page.locator('.print-choice').first.wait_for();assert page.locator('.print-choice').count()==5
            page.evaluate('window.__prints=0;window.print=()=>{window.__prints++}')
            for role,count in EXPECTED.items():
                card=page.locator(f'.print-choice[data-role={role}]')
                for i,kind in [(0,'quick'),(1,'detail')]:
                    card.locator('button').nth(i).click();assert page.locator('#manual').is_visible();headings=page.locator('#manual h3').all_text_contents()
                    assert len(headings)==count if kind=='detail' else len(headings)>0
                    page.locator('#print').click();path=OUT/f'{role}-{kind}.pdf';page.pdf(path=str(path),prefer_css_page_size=True,print_background=True)
                    with fitz.open(path) as doc:
                        if kind=='quick':assert len(doc)==1,(role,len(doc))
                        for pg in doc:assert abs(pg.rect.width-595.3)<2 and abs(pg.rect.height-841.9)<2 and len(pg.get_text())>20
                        text=''.join(x.get_text() for x in doc);norm=lambda x:re.sub(r'\s+','',x)
                        assert all(norm(h) in norm(text) for h in headings),(role,kind)
            assert page.evaluate('window.__prints')==10
        finally:c.close()
    check('10 print choices, all headings and 5 A4 one-page quick manuals',print_all)
    for width,height in [(1440,900),(768,1024),(390,844),(320,568)]:
        def tutorial(width=width,height=height):
            c,page=make(width,height,width<=390)
            try:
                goto(page,'public-demo/owner.html?demo=1&tutorial=restart');page.wait_for_function('window.DPRO_TUTORIAL_HAIR?.getState().open===true',timeout=15000)
                for i in range(10):
                    page.wait_for_function(f'window.DPRO_TUTORIAL_HAIR.inspect().index==={i} && document.querySelector(".dpro-tutorial-card__progress")?.textContent.includes("{i+1} / 10")');page.wait_for_timeout(300)
                    st=page.evaluate('DPRO_TUTORIAL_HAIR.inspect()');assert st['targetFound'],(i,st)
                    cr=st['cardRect'];assert cr and cr['left']>=-1 and cr['top']>=-1 and cr['right']<=width+2 and cr['bottom']<=height+2,(i,cr)
                    hr=st['highlightRect'];assert hr,(i,'no visible highlight')
                    overlap=max(0,min(cr['right'],hr['right'])-max(cr['left'],hr['left']))*max(0,min(cr['bottom'],hr['bottom'])-max(cr['top'],hr['top']));assert overlap<20,(i,overlap)
                    page.screenshot(path=str(OUT/f'tutorial-{width}-{i+1:02}.png'))
                    if i==0:
                        h=page.locator('[data-drag-handle]');h.focus();before=page.evaluate('DPRO_TUTORIAL_HAIR.inspect().cardRect');page.keyboard.press('ArrowDown');page.keyboard.press('ArrowUp');after=page.evaluate('DPRO_TUTORIAL_HAIR.inspect().cardRect');assert after['left']>=-1 and after['top']>=-1
                        if width>=768:
                            box=h.bounding_box();assert box
                            page.mouse.move(box['x']+box['width']/2,box['y']+box['height']/2);page.mouse.down();page.mouse.move(box['x']+box['width']/2+40,box['y']+box['height']/2+40,steps=5);page.mouse.up();assert page.evaluate('DPRO_TUTORIAL_HAIR.inspect().cardRect')
                    nextbtn=page.locator('[data-role=next]');nextbtn.click()
                page.wait_for_function('DPRO_TUTORIAL_HAIR.getState().open===false');assert page.evaluate('DPRO_TUTORIAL_HAIR.getState().progress.status')=='completed'
                page.evaluate('DPRO_TUTORIAL_HAIR.start()');page.wait_for_function('DPRO_TUTORIAL_HAIR.getState().open===true');page.keyboard.press('Escape');page.wait_for_function('DPRO_TUTORIAL_HAIR.getState().open===false')
            finally:c.close()
        check(f'tutorial 10 steps, placement, keyboard, completion width {width}',tutorial)
    def legacy():
        c,page=make(1280,900)
        try:
            goto(page,'owner.html?tutorial=restart');page.wait_for_url('**/public-demo/owner.html?demo=1&tutorial=restart');page.wait_for_function('DPRO_TUTORIAL_HAIR.getState().open===true')
        finally:c.close()
    check('legacy tutorial URL uses public-demo only',legacy)
    browser.close()
# All external traffic is blocked before send; attempted writes are a separate safety failure.
mut=[r for r in report['blocked_requests'] if r['method'] not in ('GET','HEAD','OPTIONS')];check('zero attempted business write requests',lambda: (_ for _ in ()).throw(AssertionError(mut)) if mut else None)
report['passed']=len(report['checks']);report['failed']=len(report['failures']);(OUT/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2));print(json.dumps({k:report[k] for k in ('passed','failed','failures')},ensure_ascii=False,indent=2));server.shutdown();assert not report['failures'],'QA failed. Do not merge.'
