"""Collection persistence, exact exploration seeds, and honest external destinations."""
import json
import sqlite3
import threading
import urllib.request
import urllib.error
from http.server import ThreadingHTTPServer

import pytest

from engine.data import DATA, ARTIFACTS
from engine.store import Store
from engine.web import Cinema, CinemaHandler, WEB
from engine.watch import load_sources, watch_options

pytestmark = pytest.mark.skipif(not (ARTIFACTS / "latest.json").exists(), reason="Prepared local model required")


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    target=tmp_path_factory.mktemp('cinema')/'collection.sqlite'
    with sqlite3.connect(DATA/'catalog.sqlite') as source, sqlite3.connect(target) as dest:
        source.backup(dest)
    cinema=Cinema(Store('sqlite:///'+target.as_posix()))
    yield cinema
    cinema.store.engine.dispose()


def test_likes_survive_reopen_and_do_not_change_ratings(app):
    before=app.store.summary()
    diary=app.library.records()
    app.set_favorite({'movie':513,'liked':True})
    original=next(r for r in app.store.favorites() if r['movie_id']==513)
    app.set_favorite({'movie':513,'liked':True})
    assert next(r for r in app.store.favorites() if r['movie_id']==513)==original
    second=Store(app.store.url)
    try:
        assert 513 in [r['movie_id'] for r in second.favorites()]
        second.set_favorite(513,False)
        assert 513 not in app.favorites()['ids']
        second.set_favorite(513,True)
    finally:
        second.engine.dispose()
    assert app.store.summary()==before
    assert app.library.records()==diary


def test_favorite_seed_is_preserved_even_when_not_the_first_recommendation(app):
    for seed in [513,1,50,1682]:
        app.set_favorite({'movie':seed,'liked':True})
        response=app.similar(seed,0)
        assert response['seed']['id']==seed
        ids=[m['id'] for m in response['items']]
        assert seed not in ids and len(ids)==len(set(ids))
        assert all(m['similarity']>0 and m['common_users']>=3 for m in response['items'])
    assert app.similar(513,0)['items']


def test_watch_pages_match_catalog_versions_and_fallbacks_are_separate(app,tmp_path):
    sources=load_sources(WEB/'assets/watch-sources.json')
    assert len(sources)>=15
    for key,entries in sources.items():
        film=app.film(int(key))
        assert str(entries[0].get('catalog_year',entries[0]['year']))==film['year']
        if 'catalog_year' in entries[0]:assert entries[0]['identity_note']
        assert film['watch']['direct'][0]['kind']=='title'
    unknown=next(i for i in app.films if str(i) not in sources)
    result=app.film(unknown)['watch']
    assert not result['direct']
    assert all(item['kind']=='search' for item in result['search'])
    encoded=watch_options({'id':9999,'title':'A&B #1 / 名称','year':1994},{})
    assert 'A%26B%20%231%20%2F%20' in encoded['search'][0]['url']
    bad=tmp_path/'bad.json'
    bad.write_text(json.dumps({'1':[{'url':'https://www.bilibili.com.evil.example/movie'}]}))
    with pytest.raises(ValueError):load_sources(bad)


def test_favorite_http_validation_and_readback(app):
    server=ThreadingHTTPServer(('127.0.0.1',0),CinemaHandler);server.cinema=app
    worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start()
    base=f'http://127.0.0.1:{server.server_address[1]}'
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    def call(path,body=None,origin=None):
        headers={'Content-Type':'application/json','Origin':origin or base,'X-CSRF-Token':app.csrf_token}
        req=urllib.request.Request(base+path,data=json.dumps(body).encode() if body is not None else None,headers=headers)
        with opener.open(req,timeout=15) as res:return json.load(res)
    try:
        for body in [{'movie':0,'liked':True},{'movie':True,'liked':True},{'movie':1,'liked':'false'},{'movie':1,'liked':1}]:
            with pytest.raises(urllib.error.HTTPError) as error:call('/api/favorite',body)
            assert error.value.code==400
        with pytest.raises(urllib.error.HTTPError) as error:call('/api/favorite',{'movie':1,'liked':False},'https://unrelated.example')
        assert error.value.code==403
        assert 1 in call('/api/favorite',{'movie':1,'liked':True})['ids']
        assert 1 in call('/api/favorites')['ids']
        assert 1 not in call('/api/favorite',{'movie':1,'liked':False})['ids']
        boot=call('/api/bootstrap')
        assert 'spatial-explore' in boot['features'] and 1 not in boot['favorite_ids']
    finally:
        server.shutdown();server.server_close();worker.join(timeout=3)
