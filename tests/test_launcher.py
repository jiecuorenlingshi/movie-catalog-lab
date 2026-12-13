import json
import os
from pathlib import Path

from scripts import start_demo, start_proxy
from engine.web import configured_manifest_path, manifest_asset


def test_windows_batch_entries_are_ascii_crlf():
    root = Path(__file__).resolve().parents[1]
    for name in ["启动演示.cmd", "启动局域网多人版.cmd", "安装依赖.cmd", "训练与实验.cmd"]:
        content = (root / name).read_bytes()
        content.decode("ascii")
        assert b"\r\n" in content
        assert b"\n" not in content.replace(b"\r\n", b"")


def test_existing_server_does_not_reuse_foreign_or_invalid_state(tmp_path, monkeypatch):
    state = tmp_path / "state.json"
    monkeypatch.setattr(start_demo, "STATE", state)
    state.write_text(json.dumps({"project": "unrelated-project", "pid": os.getpid(), "port": 8501}))
    assert start_demo.existing_server() is None
    state.write_text("invalid JSON")
    assert start_demo.existing_server() is None


def test_pid_check_is_read_only_and_identifies_current_process():
    assert start_demo.process_alive(os.getpid())
    assert not start_demo.process_alive(-1)
    assert not start_demo.process_alive(2147483647)


def test_launcher_honors_external_agent_manifest(tmp_path, monkeypatch):
    manifest = tmp_path / "runtime" / "artifacts" / "latest.json"
    monkeypatch.setenv("AGENT_MANIFEST", str(manifest))
    assert start_demo.configured_manifest() == manifest


def test_web_resolves_external_manifest_assets(tmp_path, monkeypatch):
    runtime = tmp_path / "runtime"
    manifest = runtime / "artifacts" / "latest.json"
    monkeypatch.setenv("AGENT_MANIFEST", str(manifest))

    assert configured_manifest_path() == manifest.resolve()
    assert manifest_asset(manifest, "artifacts/run/model.npz") == (
        runtime / "artifacts" / "run" / "model.npz"
    ).resolve()


def test_launcher_reuses_only_current_backend(tmp_path, monkeypatch):
    state=tmp_path/'server.json'
    monkeypatch.setattr(start_demo,'STATE',state)
    monkeypatch.setattr(start_demo,'process_alive',lambda _:True)
    monkeypatch.setattr(start_demo,'healthy',lambda _:True)
    monkeypatch.setattr(start_demo,'port_open',lambda _:True)
    data={'project':str(start_demo.ROOT),'pid':123,'port':8501,
          'agent_pid':456,'agent_port':8511}
    state.write_text(json.dumps(data))
    assert start_demo.existing_server() is None
    data['source_version']=start_demo.source_version()
    state.write_text(json.dumps(data))
    assert start_demo.existing_server()['port']==8501
    assert start_demo.existing_server(lan=True) is None
    data['lan']=True
    state.write_text(json.dumps(data))
    assert start_demo.existing_server(lan=True)['port']==8501
    assert start_demo.existing_server() is None
    data['source_version']='outdated'
    state.write_text(json.dumps(data))
    assert start_demo.existing_server() is None


def test_public_launcher_loads_untracked_runtime_env_with_process_precedence(tmp_path, monkeypatch):
    runtime = tmp_path / "yingdeng-runtime.env"
    runtime.write_text(
        "# server-only settings\n"
        "AGENT_QWEN_CLOUD_API_KEY=file-secret\n"
        "MOVIE_AGENT_PUBLIC_ORIGIN='https://movie.example.org'\n"
        "invalid-name=ignored\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENT_QWEN_CLOUD_API_KEY", "process-secret")
    env = start_proxy.runtime_environment(runtime)
    assert env["AGENT_QWEN_CLOUD_API_KEY"] == "process-secret"
    assert env["MOVIE_AGENT_PUBLIC_ORIGIN"] == "https://movie.example.org"
    assert "invalid-name" not in env


def test_public_agent_origin_requires_canonical_https_origin():
    assert start_proxy.agent_origin({"MOVIE_AGENT_PUBLIC_ORIGIN": ""}) == ""
    assert start_proxy.agent_origin({
        "MOVIE_AGENT_PUBLIC_ORIGIN": "https://movie.example.org",
    }) == "https://movie.example.org"
    for invalid in ("http://movie.example.org", "https://movie.example.org/",
                    "https://movie.example.org/agent", "https://user@movie.example.org"):
        try:
            start_proxy.agent_origin({"MOVIE_AGENT_PUBLIC_ORIGIN": invalid})
        except ValueError:
            pass
        else:
            raise AssertionError(f"accepted invalid origin: {invalid}")
