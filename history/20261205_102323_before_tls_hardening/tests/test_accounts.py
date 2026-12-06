"""Real HTTP sessions and real recommendation model; all writes use a temporary DB."""
import http.cookiejar
import json
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pytest
from sqlalchemy import select, update
from engine.auth import Accounts, AuthError, COOKIE, digest, sessions, accounts
from engine.data import load_dataset
from engine.security import LocalHTTPServer, RequestBudget
from engine.store import Store, personal_records
from engine.web import Cinema, CinemaHandler

PASSWORD = 'only-for-isolated-tests-2026'

class Client:
    def __init__(self, server, host='127.0.0.1'):
        self.base=f'http://{host}:{server.server_address[1]}'
        self.jar=http.cookiejar.CookieJar()
        self.opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),urllib.request.HTTPCookieProcessor(self.jar))
        self.csrf=None
        self.get('bootstrap')
    def call(self,path,body=None,extra=None):
        headers={'Origin':self.base}
        if body is not None: headers.update({'Content-Type':'application/json','X-CSRF-Token':self.csrf})
        headers.update(extra or {})
        request=urllib.request.Request(self.base+'/api/'+path,data=None if body is None else json.dumps(body).encode(),headers=headers)
        try: response=self.opener.open(request,timeout=20)
        except urllib.error.HTTPError as e: response=e
        with response:
            data=json.loads(response.read())
            if 'csrf_token' in data:self.csrf=data['csrf_token']
            return response.status,data,response.headers
    def get(self,path):
        status,data,_=self.call(path)
        assert status==200,(status,data)
        return data
    def post(self,path,body):
        status,data,_=self.call(path,body)
        assert status==200,(status,data)
        return data
    @property
    def token(self):return next(c.value for c in self.jar if c.name==COOKIE)

@pytest.fixture(scope='module')
def server(tmp_path_factory):
    directory=tmp_path_factory.mktemp('accounts')
    store=Store(f'sqlite:///{(directory / "test.sqlite").as_posix()}')
    store.import_dataset(load_dataset())
    app=Cinema(store)
    # Legacy records are fake fixtures, never copied from the user's database.
    app.personal_rating(483,4)
    store.set_favorite(483,True)
    class Quiet(CinemaHandler):
        def log_message(self,*args):pass
    service=LocalHTTPServer(('127.0.0.1',0),Quiet)
    service.cinema=app; service.auth=Accounts(store)
    worker=threading.Thread(target=service.serve_forever,daemon=True);worker.start()
    admin=Client(service)
    assert admin.get('bootstrap')['setup_required']
    assert admin.call('auth/register',{'username':'premature','password':PASSWORD})[0]==403
    admin.post('auth/setup',{'username':'host_admin','password':PASSWORD})
    for name in ['viewer_a','viewer_b']:
        Client(service).post('auth/register',{'username':name,'password':PASSWORD,'role':'admin'})
    yield service
    service.shutdown();service.server_close();worker.join(5);store.engine.dispose()

@pytest.fixture
def clients(server):
    server.cinema.request_budget=RequestBudget()
    result=[]
    for name in ['host_admin','viewer_a','viewer_b']:
        client=Client(server);client.post('auth/login',{'username':name,'password':PASSWORD});result.append(client)
    return result

def test_authentication_rotation_and_role_enforcement(server,clients):
    admin,a,b=clients
    anonymous=Client(server)
    boot=anonymous.get('bootstrap')
    assert set(boot)=={'csrf_token','account','setup_required','setup_allowed'}
    for path in ['history','favorites','catalog','recommendations','similar','admin/accounts','experiments']:
        assert anonymous.call(path)[0]==401
    old=anonymous.token
    status,data,headers=anonymous.call('auth/login',{'username':'viewer_a','password':PASSWORD})
    assert status==200 and old!=anonymous.token and server.auth.session(old) is None
    assert 'HttpOnly' in headers['Set-Cookie'] and 'SameSite=Strict' in headers['Set-Cookie']
    assert data['account']['role']=='member'
    for path in ['admin/accounts','experiments','analysis','training','export/comparison.csv','history?user=1']:
        assert a.call(path)[0]==403
    assert a.call('rating',{'user':1,'movie':1,'rating':5})[0]==403
    assert a.call('retrain',{})[0]==403
    assert Client(server).call('auth/setup',{'username':'second_admin','password':PASSWORD})[0]==400
    assert admin.get('admin/accounts')['accounts'][0]['role']=='admin'

def test_ratings_favorites_and_recommendation_cache_are_isolated(server,clients):
    _,a,b=clients
    aid=a.get('bootstrap')['account']['account_id'];bid=b.get('bootstrap')['account']['account_id']
    before=server.cinema.for_account(bid).predictions(0).copy()
    a.post('rating',{'movie':1,'rating':5,'account_id':bid})
    np.testing.assert_array_equal(before,server.cinema.for_account(bid).predictions(0))
    assert not np.array_equal(before,server.cinema.for_account(aid).predictions(0))
    b.post('rating',{'movie':1,'rating':1})
    assert a.get('movie?id=1')['own_rating']==5 and b.get('movie?id=1')['own_rating']==1
    a.post('favorite',{'movie':50,'liked':True,'account_id':bid})
    assert 50 in a.get('bootstrap')['favorite_ids'] and 50 not in b.get('bootstrap')['favorite_ids']
    b.post('favorite',{'movie':50,'liked':False})
    assert 50 in a.get('bootstrap')['favorite_ids']
    assert 1 not in [m['id'] for m in a.get('recommendations')['items']]
    # A fresh process context reconstructs the same isolated persisted state.
    restored=Cinema(server.cinema.store)
    assert restored.for_account(aid).personal().current[1]['rating']==5
    assert restored.for_account(bid).personal().current[1]['rating']==1

def test_record_id_guessing_never_matches_or_deletes_other_owner(server,clients):
    _,a,b=clients
    a.post('rating',{'movie':56,'rating':4})
    aid=a.get('bootstrap')['account']['account_id']
    record=next(r for r in server.cinema.for_account(aid).library.records() if r['movie_id']==56)
    assert b.call('personal/remove',{'record_id':record['record_id']})[0]==400
    assert b.call('personal/match',{'record_id':record['record_id'],'movie':89})[0]==400
    assert a.get('movie?id=56')['own_rating']==4

def test_previews_receipts_and_retry_are_owner_bound(server,clients):
    _,a,b=clients
    p=a.post('import/preview',{'filename':'diary.json','content':json.dumps([{'title':'Alien','year':1979,'rating':5}])})
    assert b.call('import/commit',{'token':p['token']})[0]==400
    result=a.post('import/commit',{'token':p['token']})
    assert a.post('import/commit',{'token':p['token']})==result
    assert b.call('import/commit',{'token':p['token']})[0]==400
    assert a.call('import/commit',{'token':p['token'],'choices':{'1':1}})[0]==400
    bp=b.post('import/preview',{'filename':'diary.csv','content':'title,year,rating\nAlien,1979,1'})
    b.post('import/commit',{'token':bp['token']})
    movie=p['rows'][0]['movie_id']
    assert movie is not None
    assert a.get(f'movie?id={movie}')['own_rating']==5 and b.get(f'movie?id={movie}')['own_rating']==1

def test_csrf_logout_expiry_disable_reenable(server,clients):
    admin,a,b=clients
    assert b.call('favorite',{'movie':89,'liked':True},{'X-CSRF-Token':a.csrf})[0]==403
    old=a.token;a.post('auth/logout',{})
    assert server.auth.session(old) is None and a.call('history')[0]==401
    a.get('bootstrap');a.post('auth/login',{'username':'viewer_a','password':PASSWORD})
    old=a.token
    with server.cinema.store.engine.begin() as conn:
        conn.execute(update(sessions).where(sessions.c.token_hash==digest(old)).values(expires=time.time()-1))
    assert a.call('favorites')[0]==401
    bid=b.get('bootstrap')['account']['account_id'];old=b.token
    admin.post('admin/active',{'account_id':bid,'active':False})
    assert b.call('history')[0]==401 and server.auth.session(old) is None
    assert b.call('favorite',{'movie':89,'liked':True})[0]==401
    blocked=Client(server)
    assert blocked.call('auth/login',{'username':'viewer_b','password':PASSWORD})[0]==401
    admin.post('admin/active',{'account_id':bid,'active':True})
    assert server.auth.session(old) is None
    blocked.post('auth/login',{'username':'viewer_b','password':PASSWORD})

def test_legacy_claim_is_explicit_local_admin_once_and_non_destructive(server,clients):
    admin,a,b=clients
    actor=admin.get('bootstrap')['account']
    assert a.call('admin/claim',{})[0]==403
    with pytest.raises(AuthError):server.auth.claim_legacy(actor,local=False)
    before=server.cinema.library.records()
    admin.post('admin/claim',{})
    assert admin.get('movie?id=483')['own_rating']==4
    assert a.get('movie?id=483')['own_rating'] is None and b.get('movie?id=483')['own_rating'] is None
    assert 483 in admin.get('bootstrap')['favorite_ids']
    assert server.cinema.library.records()==before
    assert admin.call('admin/claim',{})[0]==400
    assert admin.get('admin/accounts')['legacy']['claimed']

def test_concurrent_people_write_same_movie_without_overwriting(clients):
    _,a,b=clients
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures=[pool.submit(client.post,'rating',{'movie':89,'rating':score}) for client,score in [(a,5),(b,2)]]
        for future in futures:assert future.result()['saved']
    assert a.get('movie?id=89')['own_rating']==5 and b.get('movie?id=89')['own_rating']==2

def test_no_plaintext_password_or_session_token_in_database(server,clients):
    _,a,_=clients
    with server.cinema.store.engine.connect() as conn:
        rows=list(conn.execute(select(accounts)).mappings())
        assert all(r['password_hash'].startswith('scrypt$131072$8$1$') and PASSWORD not in r['password_hash'] for r in rows)
        assert len({r['password_hash'] for r in rows})==3
        assert conn.scalar(select(sessions.c.token_hash).where(sessions.c.token_hash==digest(a.token)))==digest(a.token)

def test_remote_cannot_initialize_first_admin(tmp_path):
    store=Store(f'sqlite:///{(tmp_path / "remote.sqlite").as_posix()}')
    auth=Accounts(store)
    with pytest.raises(AuthError):auth.create('attacker',PASSWORD,setup=True,local=False)
    assert not auth.initialized()
    store.engine.dispose()
