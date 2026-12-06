"""Real SQLite transactions, competing connections and actual process death.

This bridges selected TLA+ transitions to implementation behavior; it is NOT a
formal refinement proof of the Python implementation.
"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import func, select, insert

from engine.personal import PersonalLibrary
from engine.store import Store, import_receipts, personal_records
from engine.data import load_dataset
from engine.web import Cinema


@pytest.fixture
def cinema(tmp_path):
    store = Store("sqlite:///" + (tmp_path / "protocol.sqlite").as_posix())
    store.import_dataset(load_dataset())
    yield Cinema(store)
    store.engine.dispose()


def preview(app):
    return app.preview_import({"filename":"a.json", "content":json.dumps([
        {"title":"Toy Story", "year":1995, "rating":5},
        {"title":"Casablanca", "year":1942, "rating":4}])})


def receipts(app):
    with app.store.engine.connect() as conn:
        return conn.scalar(select(func.count()).select_from(import_receipts))


def test_concurrent_commit_and_restart_replay(cinema):
    p = preview(cinema)
    body = {"token":p["token"]}
    gate = threading.Barrier(2)
    def submit():
        gate.wait()
        return cinema.commit_import(body)
    with ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(submit) for _ in range(2)]
        results = [f.result() for f in futures]
    assert all(r["added"] == 2 for r in results)
    before = cinema.library.records()
    assert len(before) == 2 and receipts(cinema) == 1
    from engine.web import Cinema
    restarted = Cinema(cinema.store)
    assert restarted.csrf_token != cinema.csrf_token
    assert restarted.commit_import(body)["added"] == 2
    assert restarted.library.records() == before
    with pytest.raises(ValueError, match="已经完成"):
        restarted.commit_import({**body,"choices":{"1":50}})


def test_unissued_expired_and_restart_pending_are_rejected(cinema):
    with pytest.raises(ValueError):
        cinema.commit_import({"token":"x" * 32})
    p = preview(cinema)
    started, data = cinema.previews[p["token"]]
    cinema.previews[p["token"]] = (started - 1801, data)
    with pytest.raises(ValueError, match="过期"):
        cinema.commit_import({"token":p["token"]})
    p2 = preview(cinema)
    from engine.web import Cinema
    with pytest.raises(ValueError):
        Cinema(cinema.store).commit_import({"token":p2["token"]})
    assert not cinema.library.records() and receipts(cinema) == 0


def test_batch_failure_rolls_back_receipt_and_can_retry(cinema):
    p = preview(cinema)
    original = cinema.library._merge
    def fail_after_writes(conn, incoming):
        original(conn, incoming)
        raise RuntimeError("simulated failure before commit")
    cinema.library._merge = fail_after_writes
    with pytest.raises(RuntimeError):
        cinema.commit_import({"token":p["token"]})
    assert not cinema.library.records() and receipts(cinema) == 0
    cinema.library._merge = original
    assert cinema.commit_import({"token":p["token"]})["added"] == 2


def test_expiry_rechecked_inside_transaction_and_preview_cannot_be_mutated(cinema):
    p = preview(cinema)
    p["rows"][0]["rating"] = 1  # return value must not alias the sealed preview
    original = cinema.library.commit_import
    def expire_before_lock(token, choices, incoming, still_valid):
        when, data = cinema.previews[p["token"]]
        cinema.previews[p["token"]] = (when - 1801, data)
        return original(token, choices, incoming, still_valid)
    cinema.library.commit_import = expire_before_lock
    with pytest.raises(ValueError):
        cinema.commit_import({"token":p["token"]})
    assert not cinema.library.records() and receipts(cinema) == 0
    assert cinema.previews[p["token"]][1]["rows"][0]["rating"] == 5


def record(title):
    return dict(douban_id=None,movie_id=None,title=title,original_title="",year=2026,
                genres=[],status="watched",rating=4,marked_at="2026-11-29",source="test")


def test_database_unique_receipt_serializes_independent_connections(tmp_path):
    store = Store("sqlite:///" + (tmp_path / "concurrent.sqlite").as_posix())
    libs = [PersonalLibrary(store.engine), PersonalLibrary(store.engine)]
    gate = threading.Barrier(2)
    def commit(lib):
        gate.wait()
        return lib.commit_import("a"*64, "b"*64, [record("A"),record("B")], lambda:True)
    try:
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(commit, libs))
        assert results == [{"added":2,"updated":0,"unchanged":0,"older":0}] * 2
        assert len(libs[0].records()) == 2
    finally:
        store.engine.dispose()


@pytest.mark.parametrize("crash_point", ["before", "after"])
def test_real_process_crash_preserves_atomicity(tmp_path, crash_point):
    url = "sqlite:///" + (tmp_path / "crash.sqlite").as_posix()
    # Execute the REAL transaction function. os._exit bypasses Python cleanup.
    program = '''
import os, sys
from engine.store import Store
from engine.personal import PersonalLibrary
store=Store(sys.argv[1]); lib=PersonalLibrary(store.engine)
row=dict(douban_id=None,movie_id=None,title='crash-test',original_title='',year=2026,genres=[],status='watched',rating=4,marked_at='',source='test')
original=lib._merge
def interrupted(conn,incoming):
    original(conn,incoming)
    os._exit(71)
if sys.argv[2]=='before': lib._merge=interrupted
lib.commit_import('a'*64,'b'*64,[row],lambda:True)
os._exit(72)
'''
    process = subprocess.run([sys.executable,"-c",program,url,crash_point],
                             cwd=Path(__file__).resolve().parents[1],capture_output=True,timeout=30)
    assert process.returncode == (71 if crash_point == "before" else 72), process.stderr
    store = Store(url)
    try:
        lib = PersonalLibrary(store.engine)
        if crash_point == "before":
            assert lib.records() == [] and lib.receipt("a"*64,"b"*64) is None
        else:
            assert len(lib.records()) == 1
            before = lib.records()
            assert lib.commit_import("a"*64,"b"*64,[record("wrong")],lambda:False)["added"] == 1
            assert lib.records() == before  # no callback/merge on replay
    finally:
        store.engine.dispose()
