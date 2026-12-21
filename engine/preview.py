"""Loopback-only, read-only demo with an isolated copy of public research tables."""
import argparse
import sqlite3
import tempfile
from pathlib import Path

from .data import DATA
from .store import Store
from .web import Cinema, CinemaHandler, LocalHTTPServer


class ReadOnly(CinemaHandler):
    def do_POST(self):
        self.payload(405, {"error": "只读演示不保存修改"})


def demo_store(folder):
    path = Path(folder) / "demo.sqlite"
    store = Store("sqlite:///" + path.as_posix())
    with sqlite3.connect(path) as db:
        db.execute("ATTACH DATABASE ? AS research", (str(DATA / "catalog.sqlite"),))
        for table in ("users movies ratings genres movie_genres data_splits model_runs movie_stats "
                      "movie_similarities user_similarities ease_relations user_profiles tag_sources tag_items tag_assignments").split():
            db.execute(f"INSERT INTO main.{table} SELECT * FROM research.{table}")
    db.close()
    return store


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8513)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        store = demo_store(folder)
        try:
            with LocalHTTPServer(("127.0.0.1", args.port), ReadOnly) as server:
                server.cinema = Cinema(store)
                server.allowed_hosts = {"127.0.0.1", "localhost"}
                server.behind_proxy = server.tls = False
                server.serve_forever()
        finally:
            store.engine.dispose()
