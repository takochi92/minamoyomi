"""公式への読みの失敗の中身を残す（2026-12-31 16:54 の回は、どう断られたかがログイン必要のログにしか無かった）"""
import json
import sys
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scraper import fetch as FE, run  # noqa: E402
from tools import delay_monitor as M  # noqa: E402


def http_error(status, body='<html><body><h1>Access Denied</h1> Reference #18.abc</body></html>', headers=None):
    r = requests.Response()
    r.status_code = status
    r._content = body.encode()
    r.headers.update(headers or {'Server': 'AkamaiGHost', 'Content-Type': 'text/html', 'Set-Cookie': 'x=1'})
    return requests.HTTPError(f'{status} Client Error', response=r)


def test_error_kinds():
    assert FE.error_kind(http_error(403)) == 'HTTP 403'
    assert FE.error_kind(requests.exceptions.ConnectTimeout('x')) == 'ConnectTimeout'
    assert FE.error_kind(requests.exceptions.ReadTimeout('x')) == 'ReadTimeout'
    assert FE.error_kind(requests.exceptions.SSLError('x')) == 'SSLError'
    assert FE.error_kind(requests.exceptions.ConnectionError("NameResolutionError: Failed to resolve 'www.boatrace.jp'")) == 'DNS'
    assert FE.error_kind(requests.exceptions.ConnectionError('[Errno 111] Connection refused')) == 'ConnectionRefused'
    assert FE.error_kind(requests.exceptions.ConnectionError("('Connection aborted.', ConnectionResetError(104))")) == 'ConnectionReset'
    assert FE.error_kind(ValueError('x')) == 'ValueError'


class FakeSession:
    def __init__(self, errors):
        self.errors, self.headers = list(errors), {}

    def get(self, url, params=None, timeout=None):
        e = self.errors.pop(0) if self.errors else None
        if e:
            raise e
        r = requests.Response()
        r.status_code = 200
        r._content = b'ok'
        return r


def test_fetcher_keeps_kinds_and_samples(monkeypatch):
    monkeypatch.setattr(FE, 'INTERVAL', 0)
    monkeypatch.setattr(FE.time, 'sleep', lambda s: None)
    f = FE.Fetcher(budget=60)
    f.s = FakeSession([http_error(403), http_error(403), requests.exceptions.ConnectionError('NameResolutionError x'), None])
    try:
        f.get('raceresult', rno=1, jcd='01', hd='20261231')
    except requests.HTTPError:
        pass
    assert f.get('beforeinfo', rno=1, jcd='01', hd='20261231') == 'ok'          # 1回目 DNS で失敗 → 2回目で読めた
    assert f.errors == 1 and dict(f.err_kinds) == {'HTTP 403': 2, 'DNS': 1}
    s0 = f.err_samples[0]
    assert s0['kind'] == 'HTTP 403' and s0['page'] == 'raceresult' and s0['try'] == 1 and s0['status'] == 403
    assert s0['headers'] == {'server': 'AkamaiGHost', 'content-type': 'text/html'}   # 決めたヘッダーだけ（Set-Cookie は残さない）
    assert s0['body'].startswith('Access Denied Reference #18.abc')
    assert len(f.err_samples) == 3 and f.err_samples[2]['kind'] == 'DNS' and 'status' not in f.err_samples[2]
    for e in [http_error(500)] * 10:
        f.note_error(e, 'odds3t', 0, 0.1)
    assert len(f.err_samples) == FE.Fetcher.SAMPLES                                # 中身は最初の5件まで


def test_monitor_record_and_monitor_text(tmp_path, monkeypatch):
    monkeypatch.setattr(run, 'MONITOR_DIR', tmp_path)
    f = FE.Fetcher(budget=60)
    f.count, f.errors = 94, 47
    f.note_error(http_error(403), 'raceresult', 0, 0.21)
    f.err_kinds['HTTP 403'] = 93
    f.err_kinds['DNS'] = 1
    run.monitor_record('fast', f)
    rec = json.loads((tmp_path / 'run-fast.json').read_text())
    assert rec['error_kinds'] == {'HTTP 403': 93, 'DNS': 1} and rec['error_samples'][0]['status'] == 403
    monkeypatch.setattr(M, 'MONITOR_DIR', tmp_path)
    got = M.run_record(env={})
    assert got['error_kinds'] == {'HTTP 403': 93, 'DNS': 1}
    text = M.error_text(got['error_kinds'], got['error_sample'])
    assert text.startswith('HTTP 403×93・DNS×1／例 raceresult HTTP 403 0.21秒 server=AkamaiGHost 本文「Access Denied')
    rep = M.evaluate(M.Local(tmp_path / 'site'), M.datetime.now(M.JST), run=got)
    c = next(x for x in rep['checks'] if x['id'] == 'fetch_errors')
    assert c['state'] == 'ng' and 'HTTP 403×93' in c['detail']
