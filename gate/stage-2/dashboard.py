"""Run against a disposable server. Store screenshots outside the checkout."""
import secrets
import sys
from pathlib import Path
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright, expect
from checks import Fleet

url, directory = sys.argv[1:]
out = Path(directory)
out.mkdir(exist_ok=True, parents=True)
fleet = Fleet(url)
ecos = ['plain','wren','heron','crane']
def populate():
    fleet.reset(14)
    packages = []
    for i, eco in enumerate(ecos):
        pkg = dict(ecosystem=eco, package='pkg', version='1.0.0')
        packages.append(pkg)
        fleet.call('/releases','feed',dict(day=0,**pkg),201)
        fleet.call('/advisories','feed',dict(day=0,ecosystem=eco,package='pkg',
                   advisory_id=f'a{i}',ranges=[dict(introduced=None,fixed=None)],
                   severity=95 if i<2 else 10,likelihood=50),201)
    for i in range(14):
        fleet.call(f'/deployments/d{i:03}/scans','scanner',dict(day=0,packages=packages))
    fleet.call('/advisories/a0/exploited','feed',dict(day=8))

def check(browser, width, height):
    populate()
    context = browser.new_context(viewport=dict(width=width,height=height), service_workers='block')
    bad = []
    def guard(route):
        target = urlsplit(route.request.url)
        if (target.scheme,target.netloc) != (urlsplit(url).scheme,urlsplit(url).netloc):
            bad.append(target.hostname)
            route.abort()
        else:
            route.continue_()
    context.route('**/*',guard)
    page = context.new_page()
    page.on('pageerror',lambda err: bad.append(type(err).__name__))
    tid = page.get_by_test_id
    token = tid('dashboard-token')
    select = tid('exposures-ecosystem')
    err = tid('dashboard-error')
    def snap(name):
        assert not bad, bad
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), (width,name)
        page.screenshot(path=out/f'{width}-{name}.png',mask=[token])
    def hidden():
        expect(page.locator('[data-testid^="summary-"]:visible,[data-testid^="exposure-"]:visible')).to_have_count(0)
    def verify(eco):
        expect(err).to_be_hidden()
        expect(select).to_have_value(eco)
        assert token.input_value()==fleet.tokens['ops']
        for name, n in fleet.call('/summary','ops').json().items():
            field = tid('summary-'+name.replace('_','-'))
            expect(field).to_be_visible()
            expect(field).to_have_text(str(n))
        rows = fleet.call('/exposures?limit=50'+('&ecosystem='+eco if eco else ''),'ops').json()['exposures']
        want = []
        for r in rows:
            prefix = f"exposure-{r['deployment_id']}/{r['advisory_id']}"
            state = 'exploited' if r['exploited'] else 'overdue' if r['overdue'] else 'open'
            want.append([prefix,r['ecosystem']+' '+r['package'],r['version'],str(r['fix_by']),state])
        box = tid('exposures')
        expect(box.locator(':scope > *')).to_have_count(len(want))
        if want:
            expect(tid(want[0][0])).to_be_visible()
        got = box.evaluate("""b => Array.from(b.children, row => {
          const id=row.dataset.testid;
          return [id,...['package','version','due','state'].map(s =>
            Array.from(row.querySelectorAll('[data-testid]')).find(n=>n.dataset.testid===id+'-'+s)?.innerText.trim())]
        })""")
        assert got==want, (eco,len(got),len(want),got[:1],want[:1])
    assert page.goto(url+'/dashboard').status==200
    expect(token).to_be_visible()
    assert token.evaluate("e=>e.tagName==='INPUT' && ['text','password'].includes(e.type)")
    for name in ['dashboard-open','dashboard-refresh']:
        assert tid(name).evaluate("e=>e.tagName==='BUTTON'")
    hidden()
    expect(err).to_be_hidden()
    snap('initial')
    def open_with(value):
        token.fill(value)
        tid('dashboard-open').click()
    for value in ('', 'unknown', fleet.tokens['feed'], fleet.tokens['scanner'], fleet.tokens['team']):
        open_with(value)
        expect(err).to_be_visible()
        assert err.inner_text().strip()
        hidden()
    expect(err).to_be_visible()
    assert err.inner_text().strip()
    hidden()
    snap('error')
    pending = []
    def pause(route):
        pending.append(route)
    page.route(url+'/summary', pause, times=1)
    open_with(fleet.tokens['ops'])
    expect(page.get_by_role('status').filter(has_text='Loading')).to_be_visible()
    hidden()
    snap('loading')
    assert pending
    pending[0].continue_()
    verify('')
    assert select.evaluate("e=>e.tagName==='SELECT' && JSON.stringify([...e.options].map(o=>o.value).sort())")=='["","crane","heron","plain","wren"]'
    snap('open')
    for eco in ecos+['','heron']:
        select.select_option(eco)
        verify(eco)
        snap(eco or 'all')
    fleet.call('/advisories/a2/exploited','feed',dict(day=9))
    tid('dashboard-refresh').click()
    expect(tid('summary-day')).to_have_text('9')
    verify('heron')
    snap('refreshed')
    fleet.tokens['ops'] = secrets.token_hex(16)
    fleet.reset()
    tid('dashboard-refresh').click()
    expect(err).to_be_visible()
    hidden()
    snap('revoked')
    fleet.reset()
    open_with(fleet.tokens['ops'])
    expect(tid('summary-open-exposures')).to_have_text('0')
    verify(select.input_value())
    snap('empty')
    context.close()
    assert not bad, bad
    print(width, 'dashboard states and ordered rows passed')

with sync_playwright() as pw:
    browser = pw.chromium.launch(headless=True)
    for size in [(390,844),(1440,900)]:
        check(browser,*size)
    browser.close()
