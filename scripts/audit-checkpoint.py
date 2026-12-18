"""Read-only journal checkpoint. Keep the output in an independent trusted location."""
import argparse,json,sqlite3,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from security_r2 import journal_checkpoint
p=argparse.ArgumentParser();p.add_argument('database',type=Path);p.add_argument('--verify',type=Path);args=p.parse_args()
with sqlite3.connect(args.database.resolve().as_uri()+'?mode=ro',uri=True) as c:
    c.execute('BEGIN')
    expected=json.loads(args.verify.read_text(encoding='utf-8')) if args.verify else None
    actual=journal_checkpoint(c,expected['through'] if expected else None)
print(json.dumps(actual,sort_keys=True))
if expected is not None and actual!=expected:raise SystemExit('DIVERGÊNCIA: preserve a base e investigue.')
