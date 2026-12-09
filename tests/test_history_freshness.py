import gzip
import json
from datetime import datetime
from pathlib import Path

import pytest

from scraper import history

ROOT = Path(__file__).resolve().parents[1]


def _month(path, days):
    with gzip.open(path, 'wt', encoding='utf-8') as f:
        for d in days:
            f.write(json.dumps([d, '01', 1]) + '\n')


def test_check_fresh_fails_when_history_stops_growing(tmp_path, monkeypatch):
    monkeypatch.setattr(history, 'HIST', tmp_path)
    today = datetime(2026, 12, 9, tzinfo=history.JST)
    with pytest.raises(SystemExit, match='stale'):
        history.check_fresh(3, today)  # nothing saved
    _month(tmp_path / '202611.jsonl.gz', ['20261115', '20261116'])
    _month(tmp_path / '202612.jsonl.gz', [])
    with pytest.raises(SystemExit, match='20261116'):
        history.check_fresh(3, today)  # the 2026-11 silent 403 stall
    _month(tmp_path / '202612.jsonl.gz', ['20261207', '20261208'])
    assert history.check_fresh(3, today) == '20261208'


def test_daily_history_run_catches_up_gaps_and_checks_freshness_last():
    # Read as text: CI does not install PyYAML.
    text = (ROOT / '.github/workflows/history.yml').read_text(encoding='utf-8')
    runs = [line.split('run:', 1)[1].strip() for line in text.splitlines()
            if line.strip().startswith(('run:', '- run:'))]
    fetch = next(r for r in runs if 'scraper.history --days' in r)
    # A 3-day window never refills a longer outage; saved days are skipped, so 35 is cheap.
    assert "|| '35'" in fetch
    assert 'scraper.history --check-fresh' in runs[-1]
    assert text.index('git commit') < text.index('scraper.history --check-fresh')
