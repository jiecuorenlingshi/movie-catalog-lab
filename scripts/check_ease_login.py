import sys,threading,tempfile,secrets
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from engine.preview import demo_store
from engine.web import Cinema,Accounts,LocalHTTPServer,CinemaHandler
from playwright.sync_api import sync_playwright

class Quiet(CinemaHandler):
    def log_message(self,*args): pass

with tempfile.TemporaryDirectory() as tmp, LocalHTTPServer(('127.0.0.1',0),Quiet) as server, sync_playwright() as pl:
    store=demo_store(tmp)
    server.cinema=Cinema(store)
    server.auth=Accounts(store)
    server.allowed_hosts={'127.0.0.1','localhost'}
    server.behind_proxy=server.tls=False
    threading.Thread(target=server.serve_forever,daemon=True).start()
    url='http://127.0.0.1:'+str(server.server_port)
    browser=pl.chromium.launch(channel='msedge',headless=True)
    pw=secrets.token_urlsafe(24)
    def signin(name,register=False):
        p=browser.new_page()
        p.set_default_timeout(6500)
        p.on('pageerror',lambda e:print('page',e))
        p.on('response',lambda r:print(r.status,r.url) if r.status>=400 and '/api/' in r.url else None)
        p.goto(url,wait_until='domcontentloaded')
        p.wait_for_selector('#authUsername')
        if register: p.click('#authSwitch')
        p.fill('#authUsername',name)
        p.fill('#authPassword',pw)
        p.click('#authSubmit')
        p.wait_for_selector('#filmRail [data-movie]')
        print('signed in',name,p.inner_text('#currentMode'))
        return p
    def ranking():
        data=p.evaluate("state.recommendations")
        ids=[i['id'] for i in data['items']]
        print(data['ranking_model'],ids[:5],data['items'][0]['title'])
        return ids
    def rate(i,n):
        p.evaluate('(id)=>showMovie(id)',i)
        p.click(f'#ratingForm [data-rating="{n}"]')
        with p.expect_response(lambda r:'/api/recommendations?' in r.url) as event:
            p.click('#saveRating')
        assert event.value.ok
        first = event.value.json()['items'][0]['id']
        p.locator(f'#filmRail .film-card:first-child [data-movie="{first}"]').wait_for()
        p.keyboard.press('Escape')
        print(i,n)
        return ranking()
    try:
        signin('test_admin').close()
        signin('test_member',True).close()
        p=signin('test_member')
        i,j=ranking()[:2]
        a=rate(i,3)
        b=rate(i,5)
        c=rate(i,3)
        assert a==c and a!=b
        rate(i,5)
        d=rate(j,5)
        e=rate(j,2)
        assert d!=e and i not in e and j not in e
        p.close()
        p=signin('test_member')
        assert ranking()==e
        print('PASS')
    finally:
        browser.close()
        server.shutdown()
        store.engine.dispose()
