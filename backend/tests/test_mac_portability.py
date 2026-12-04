from pathlib import Path
from types import SimpleNamespace

import psutil
from services import factory_resources as resources
from services import creator_connector as connector
from services import factory_media as media


def test_mac_memory_counts_only_owned_project_processes(monkeypatch,tmp_path):
    monkeypatch.setattr(resources,'ROOT',tmp_path)
    monkeypatch.setattr(resources.sys,'platform','darwin')
    uid=resources.os.getuid()
    def process(cwd,rss,owner=uid):
        return SimpleNamespace(uids=lambda:SimpleNamespace(real=owner),cwd=lambda:str(cwd),memory_info=lambda:SimpleNamespace(rss=rss))
    monkeypatch.setattr(psutil,'process_iter',lambda:iter([process(tmp_path,100),process(tmp_path/'backend',200),process(tmp_path.parent,999),process(tmp_path,900,uid+1)]))
    monkeypatch.setattr(psutil,'virtual_memory',lambda:SimpleNamespace(total=10000,available=7000))
    sample=resources._sample();assert sample['project']==300 and sample['processes']==2 and sample['stall'] is None


def test_mac_pid_identity_does_not_accept_unrelated_process(monkeypatch,tmp_path):
    monkeypatch.setattr(connector,'RUNTIME',tmp_path);monkeypatch.setattr(connector.sys,'platform','darwin')
    folder=tmp_path/'douyin';folder.mkdir();(folder/'daemon.pid').write_text('123')
    monkeypatch.setattr(connector.os,'kill',lambda *args:None)
    args=['python',str(Path(connector.__file__).resolve()),'--serve','--platform','douyin']
    monkeypatch.setattr(psutil,'Process',lambda pid:SimpleNamespace(status=lambda:'running',cmdline=lambda:args))
    assert connector._alive('douyin')
    args[:]=['python','unrelated.py'];assert not connector._alive('douyin')
    def gone(pid):raise psutil.NoSuchProcess(pid)
    monkeypatch.setattr(psutil,'Process',gone);assert not connector._alive('douyin')


def test_font_resolves_bundled_asset(monkeypatch,tmp_path):
    original=Path.is_file
    monkeypatch.setattr(media,'BACKEND',tmp_path)
    font=tmp_path/'storage/fonts/NotoSansCJK-Bold.ttc';font.parent.mkdir(parents=True);font.write_bytes(b'font')
    monkeypatch.setattr(Path,'is_file',lambda p:False if str(p).startswith('/usr/share/fonts/') else original(p))
    assert media._font_path('Bold')==font
