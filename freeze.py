import json
import hashlib
from pathlib import Path
import shutil
from model import VERSION
root=Path(__file__).resolve().parent
target=root/'release'/f'desktop_{VERSION}';assert not target.exists()
source=target/'source';source.mkdir(parents=True)
for name in ['model.py','service.py','power_log.py','desktop.py','desktop_window.py','updates.py','LICENSE','THIRD_PARTY_NOTICES.txt']:shutil.copy2(root/name,source/name)
for name in ['frontend','dist','packaging']:shutil.copytree(root/name,source/name,ignore=shutil.ignore_patterns('__pycache__'))
(source/'notebook').mkdir()
for name in ['power_monitor.py','PowerMonitor.ipynb']:shutil.copy2(root/'notebook'/name,source/'notebook'/name)
spec=(root/'packaging/PowerMonitor.spec').read_text(encoding='utf-8').replace('root=Path(SPECPATH).parent',"root=Path(SPECPATH)/'source'")
(target/'PowerMonitor.spec').write_text(spec,encoding='utf-8')
rows=[{'path':p.relative_to(target).as_posix(),'bytes':p.stat().st_size,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()} for p in sorted(source.rglob('*')) if p.is_file()]
(target/'SOURCE_MANIFEST.json').write_text(json.dumps({'version':VERSION,'files':rows},indent=2),encoding='utf-8')
print('Independent source frozen; runtime profiles excluded')
