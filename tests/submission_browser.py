"""Submission states with a controlled challenge and API; no public Issues are created."""
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
API = 'https://hkust-feiyue-submissions.futseyi.workers.dev/submit'
SCRIPT = 'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit'
MOCK = """window.qaAuto=true;window.qaRenders=0;window.qaExecutes=0;
window.turnstile={render:(host,options)=>{window.qaOptions=options;window.qaRenders++;host.replaceChildren();if(options['response-field']!==false){const x=document.createElement('input');x.name='cf-turnstile-response';host.append(x);}return 'qa';},
execute:()=>{window.qaExecutes++;if(window.qaAuto)setTimeout(()=>window.qaOptions.callback('qa-token'),0);},remove:()=>{}};"""


def fill(page):
    for name, value in {'author':'QA author','year':'2026','field':'Computing','destination':'QA destination','body':'## Journey\n\nIndependent submission fixture.'}.items():
        page.locator('#'+name).fill(value)
    page.locator('[name=campus][value=gz]').check()
    for name, value in {'term':'fall','degree':'MPhil','category':'research'}.items():
        page.locator('#'+name+'-trigger').click()
        page.locator('#'+name+'-options [data-value='+value+']').click()


def check_submission(playwright, base):
    output = ROOT / 'output/playwright'
    output.mkdir(parents=True, exist_ok=True)
    for engine in (playwright.chromium, playwright.webkit):
        browser = engine.launch()
        for width in (320, 1440):
            context = browser.new_context(viewport={'width':width,'height':900}, reduced_motion='reduce')
            context.add_init_script("localStorage.setItem('hkust-theme','" + ('dark' if width == 320 else 'light') + "')")
            page = context.new_page()
            errors, submissions, pending = [], [], []
            mode = 'success'
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.route('**/assets/js/submission-config.js*', lambda route: route.fulfill(content_type='application/javascript',body=f"window.HKUST_SUBMISSION_CONFIG={{enabled:true,apiEndpoint:'{API}',turnstileSiteKey:'qa'}};"))
            page.route(SCRIPT, lambda route: route.fulfill(content_type='application/javascript',body=MOCK))
            def accept(route):
                payload = route.request.post_data_json
                result = subprocess.check_output(['node','--input-type=module','-e',"import {validate} from './worker/src/index.js';console.log(Boolean(validate(JSON.parse(process.argv[1]))));",json.dumps(payload)],cwd=ROOT,text=True)
                assert result.strip() == 'true'
                assert 'cf-turnstile-response' not in payload
                submissions.append(payload)
                if mode == 'hold':
                    pending.append(route)
                    return
                if mode == 'abort':
                    route.abort()
                    return
                if mode == 'validation':
                    response, status = {'ok':False,'message':'请修改标出的投稿内容。','validation':{'field':'destination','code':'length','limit':5,'count':14}}, 400
                elif mode == 'service':
                    response, status = {'ok':False,'message':'投稿服务尚未开放。'}, 503
                else:
                    response, status = {'ok':True,'issueUrl':'https://github.com/HKUST-Feiyue/HKUST-Feiyue/issues/57'}, 201
                route.fulfill(status=status,content_type='application/json',headers={'Access-Control-Allow-Origin':base},body=json.dumps(response))
            page.route(API, accept)
            page.goto(base+'/submit.html?lang=zh-CN',wait_until='networkidle')
            page.wait_for_function("typeof window.qaRenders==='number'")
            assert page.evaluate('window.qaRenders') == 0
            assert page.locator('#submit-button').is_enabled()
            page.locator('#submit-button').click()
            assert page.locator('#submission-errors').is_visible()
            assert page.locator('#submission-errors a').first.evaluate(r"""el=>{
                const rgb=value=>value.match(/[\d.]+/g).slice(0,3).map(Number);
                const luminance=values=>values.map(x=>{x/=255;return x<=.04045?x/12.92:((x+.055)/1.055)**2.4;}).reduce((sum,x,i)=>sum+x*[.2126,.7152,.0722][i],0);
                const a=luminance(rgb(getComputedStyle(el).color)),b=luminance(rgb(getComputedStyle(el.closest('.page')).backgroundColor));
                return (Math.max(a,b)+.05)/(Math.min(a,b)+.05)>=4.5;
            }""")

            if engine.name == 'chromium': page.locator('#submission-errors').screenshot(path=str(output / f'submission-errors-{width}.png'))
            assert page.locator('#submission-errors').evaluate('el=>document.activeElement===el')
            assert page.locator('#author').get_attribute('aria-invalid') == 'true'
            assert page.evaluate('window.qaRenders') == 0
            page.locator('#submission-errors a').first.click()
            assert page.locator('#author').evaluate('el=>document.activeElement===el')
            fill(page)
            assert page.locator('#submission-errors').is_hidden()
            # Long drafts must produce an actionable message without truncation.
            page.locator('#body').evaluate("el=>{el.value='x'.repeat(8001);el.dispatchEvent(new Event('input',{bubbles:true}));}")
            page.locator('.markdown-preview-toggle').click()
            page.locator('#submit-button').click()
            assert page.locator('#body').is_visible()
            assert '8001' in page.locator('#body-error').inner_text()
            assert page.locator('#body-error').evaluate('el=>{const r=el.getBoundingClientRect();return r.top>=0 && r.bottom<=innerHeight;}')
            assert page.locator('#body').evaluate('el=>document.activeElement===el')
            page.locator('#body').fill('## Journey\n\nIndependent submission fixture.')
            page.evaluate('window.qaAuto=false')
            page.locator('#submit-button').click()
            page.wait_for_function("document.querySelector('form').dataset.phase==='verifying'")
            assert page.locator('#dynamic-fields').evaluate('el=>el.inert')
            assert page.evaluate("({execution:qaOptions.execution,appearance:qaOptions.appearance,response:qaOptions['response-field'],size:qaOptions.size})") == {'execution':'execute','appearance':'interaction-only','response':False,'size':'compact' if width==320 else 'normal'}
            assert page.evaluate("qaOptions.language") == 'zh-CN'
            assert submissions == []
            page.locator('.language-toggle').click()
            page.evaluate("document.querySelector('form').dispatchEvent(new Event('submit',{cancelable:true,bubbles:true}))")
            assert page.evaluate('window.qaExecutes') == 1
            page.evaluate('qaOptions["error-callback"]()')
            page.wait_for_function("document.querySelector('form').dataset.phase==='error'")
            assert page.locator('#body').input_value().startswith('## Journey')
            assert page.locator('#submit-button').is_enabled()
            page.locator('#submit-button').click()
            page.evaluate('qaOptions["expired-callback"]()')
            assert page.locator('#submission-status').is_visible()
            page.evaluate('window.qaAuto=true')
            mode = 'validation'
            page.locator('#submit-button').click()
            page.wait_for_function("document.querySelector('#destination').getAttribute('aria-invalid')==='true'")
            assert '5' in page.locator('#destination-error').inner_text()
            assert page.locator('#destination').evaluate('el=>document.activeElement===el')
            page.locator('#destination').fill('QA')
            mode = 'service'
            page.locator('#submit-button').click()
            page.wait_for_function("document.querySelector('form').dataset.phase==='error'")
            assert page.locator('#submission-receipt').is_hidden()
            assert page.locator('#body').input_value().startswith('## Journey')
            mode = 'abort'
            page.locator('#submit-button').click()
            page.wait_for_function("document.querySelector('form').dataset.phase==='unknown'")
            assert page.locator('#submission-status a').count() == 1
            assert page.locator('#submission-receipt').is_hidden()
            assert page.evaluate("JSON.parse(sessionStorage.getItem('hkust-draft-v2')).body").startswith('## Journey')
            mode = 'hold'
            page.locator('#submit-button').click()
            page.wait_for_function("document.querySelector('form').dataset.phase==='submitting'")
            page.wait_for_timeout(100)
            assert len(pending) == 1
            count = len(submissions)
            page.evaluate("document.querySelector('form').dispatchEvent(new Event('submit',{cancelable:true,bubbles:true}))")
            assert len(submissions) == count
            pending[0].fulfill(status=201,content_type='application/json',headers={'Access-Control-Allow-Origin':base},body=json.dumps({'ok':True,'issueUrl':'https://github.com/HKUST-Feiyue/HKUST-Feiyue/issues/57'}))
            page.locator('#submission-receipt').wait_for(state='visible')
            assert page.locator('#submission-form').is_hidden()
            if engine.name == 'chromium': page.locator('#submission-receipt').screenshot(path=str(output / f'submission-receipt-{width}.png'))
            assert page.locator('#receipt-title').inner_text() == 'Submission received'
            assert page.locator('#receipt-title').evaluate('el=>document.activeElement===el')
            assert page.locator('#submission-record').get_attribute('href').endswith('/issues/57')
            assert page.evaluate("sessionStorage.getItem('hkust-draft-v2')") is None
            page.locator('.language-toggle').click()
            page.locator('.language-toggle').click()
            assert page.locator('#receipt-title').inner_text() == '投稿已收到'
            assert page.locator('body').evaluate('el=>el.scrollWidth<=innerWidth')
            page.unroute(SCRIPT)
            page.route(SCRIPT, lambda route: route.abort())
            page.goto(base+'/submit.html?lang=en',wait_until='networkidle')
            fill(page)
            count = len(submissions)
            page.locator('#submit-button').click()
            page.wait_for_function("document.querySelector('form').dataset.phase==='error'")
            assert page.locator('#submission-status').is_visible()
            assert page.locator('#submit-button').is_enabled()
            assert page.locator('#body').input_value().startswith('## Journey')
            assert len(submissions) == count
            assert errors == [], errors
            context.close()
            print(f'Submission flow passed: {engine.name}, {width}px')
        browser.close()


if __name__ == '__main__':
    from functools import partial
    from http.server import ThreadingHTTPServer
    from threading import Thread
    from playwright.sync_api import sync_playwright
    from browser_fixture import browser_site
    from browser_smoke import Handler
    with browser_site(ROOT) as root:
        server=ThreadingHTTPServer(('127.0.0.1',0),partial(Handler,directory=str(root/'_site')))
        Thread(target=server.serve_forever,daemon=True).start()
        try:
            with sync_playwright() as playwright:
                check_submission(playwright,f'http://127.0.0.1:{server.server_port}')
        finally:
            server.shutdown();server.server_close()
