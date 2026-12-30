"""Monthly public results, merged independently of frozen prediction records."""
from __future__ import annotations
import gzip,json,re
from pathlib import Path
from .database_sources import BASE

HISTORY=Path(__file__).resolve().parent.parent/'history'


def months(as_of,history=HISTORY,archive=None):
    archive=archive or BASE/'races'
    return sorted({p.name[:6] for folder in (history,archive) for p in folder.glob('*.jsonl.gz') if re.fullmatch(r'\d{6}',p.name[:6]) and p.name[:6]<=as_of[:6]},reverse=True)


def month_records(month,as_of,history=HISTORY,archive=None):
    if not re.fullmatch(r'\d{6}',month):raise ValueError('Invalid result month')
    archive=archive or BASE/'races';records={}
    for folder in (history,archive):
        path=folder/(month+'.jsonl.gz')
        if not path.exists():continue
        with gzip.open(path,'rt',encoding='utf-8') as f:
            rows=[r for r in map(json.loads,f) if r[0]<as_of]
            if folder==archive:
                days={r[0] for r in rows}
                records={k:v for k,v in records.items() if k[0] not in days}
            for row in rows:
                if row[0]>=as_of:continue
                key=tuple(row[:3]);old=records.get(key)
                if old is None or len(row)>=len(old):records[key]=row
    return [records[k] for k in sorted(records,reverse=True)]


def _replace(path,write):
    """置き換えで書く（2026-12-30）。生成の再利用データ（build_cache）は出力をハードリンクで持つので、その場で書き換えない"""
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_name(path.name+'.tmp')
    with tmp.open('wb') as f:
        write(f)
    tmp.replace(path)
    return path


def write_month(output,month,as_of):
    """1か月分の公開の結果（data/database/races/YYYYMM.json）。生成の再利用データは月ごと（変わった月だけ作り直す）"""
    path=Path(output)/'data'/'database'/'races'/(month+'.json')
    _replace(path,lambda f:f.write(json.dumps(month_records(month,as_of),ensure_ascii=False,separators=(',',':')).encode('utf-8')))
    return 'data/database/races/'+month+'.json'


def write_players(output,base=None):
    """選手の全出走結果（scraper/database/player_history/*.json.gz → data/players/*.json）"""
    import shutil
    base=Path(base or BASE)/'player_history';dest=Path(output)/'data'/'players';rows=[]
    for source in sorted(base.glob('*.json.gz')):
        def copy(f,source=source):
            with gzip.open(source,'rb') as src:
                shutil.copyfileobj(src,f)
        _replace(dest/source.stem,copy);rows.append('data/players/'+source.stem)
    return rows


def write_assets(output,as_of):
    for month in months(as_of):
        write_month(output,month,as_of)
