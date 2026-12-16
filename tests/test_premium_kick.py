from datetime import datetime, timezone
from pathlib import Path

from tools.premium_kick import cutoff, decide, window

ROOT = Path(__file__).resolve().parents[1]


def utc(text):
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc)


def run(status, created):
    return {'status': status, 'created_at': created}


def test_window_is_after_midnight_and_the_morning_in_jst():
    assert not window(utc('2026-12-15T15:20:00'))    # 0:20 JST：前日の結果がまだ入りきらない
    assert window(utc('2026-12-15T15:30:00'))        # 0:30 JST
    assert window(utc('2026-12-15T16:59:00'))        # 1:59 JST
    assert not window(utc('2026-12-15T17:00:00'))    # 2:00 JST：update-races も止まっている
    assert window(utc('2026-12-15T22:00:00'))        # 7:00 JST
    assert window(utc('2026-12-16T02:59:00'))        # 11:59 JST
    assert not window(utc('2026-12-16T03:00:00'))    # 12:00 JST


def test_cutoff_is_yesterday_in_jst():
    assert cutoff(utc('2026-12-15T15:30:00')) == '20261215'   # 12/16 0:30 JST → 12/15 分
    assert cutoff(utc('2026-12-15T22:00:00')) == '20261215'   # 12/16 7:00 JST


def test_dispatch_once_until_published():
    now = utc('2026-12-15T15:35:00')                           # 12/16 0:35 JST
    assert decide(now, False, []) == 'dispatch'
    assert decide(now, True, []) == 'skip-published'
    assert decide(now, False, [run('completed', '2026-12-15T12:41:00Z')]) == 'dispatch'
    # 待ち・実行中・直前の起動には重ねない（そろわず「待ち」で終わった回は、25分あけてまた起動）
    assert decide(now, False, [run('queued', '2026-12-15T15:34:00Z')]) == 'skip-busy'
    assert decide(now, False, [run('in_progress', '2026-12-15T15:00:00Z')]) == 'skip-busy'
    assert decide(now, False, [run('completed', '2026-12-15T15:15:00Z')]) == 'skip-recent'
    assert decide(now, False, [run('completed', '2026-12-15T15:05:00Z')]) == 'dispatch'
    assert decide(utc('2026-12-16T05:00:00'), False, []) == 'skip-hours'


def test_workflows_are_wired():
    update = (ROOT / '.github/workflows/update.yml').read_text(encoding='utf-8')
    kick = update[update.index('python tools/premium_kick.py') - 400:update.index('python tools/premium_kick.py')]
    assert 'continue-on-error: true' in kick                      # 失敗しても更新は止めない
    assert update.index('tools/premium_kick.py') < update.index('python tools/update_chain.py')
    assert 'actions: write' in update
    nightly = (ROOT / '.github/workflows/premium-nightly.yml').read_text(encoding='utf-8')
    assert 'auto:' in nightly and 'AUTO: ${{ github.event.inputs.auto }}' in nightly
    assert '"$AUTO" = true ] && [ "$now" -ge 1130 ]' in nightly    # 自動起動の知らせは朝の終わりだけ
    assert 'key: premium-published-${{ steps.day.outputs.cutoff }}' in nightly   # 反映ずみの印（premium_kick が見る）
