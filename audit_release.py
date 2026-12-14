import hashlib
import json
from pathlib import Path
import types
import struct
import pefile
from PyInstaller.archive.readers import CArchiveReader
from model import VERSION
root=Path(__file__).resolve().parent;target=root/'release'/f'desktop_{VERSION}'
manifest=json.loads((target/'SOURCE_MANIFEST.json').read_text(encoding='utf-8'))
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
for row in manifest['files']:
    assert (target/row['path']).stat().st_size==row['bytes'] and sha(target/row['path'])==row['sha256']
archive=CArchiveReader(str(target/'Qchip Power Monitor.exe'));pyz=archive.open_embedded_archive('PYZ.pyz')
def normal(code):return code.replace(co_filename='',co_consts=tuple(normal(c) if isinstance(c,types.CodeType) else c for c in code.co_consts))
modules = ['model','service','power_log','desktop_window','updates']
for name in modules:
    p=target/'source'/(name+'.py');assert normal(pyz.extract(name))==normal(compile(p.read_bytes(),str(p),'exec')),name
for name in ['index.html','app.js','app.css']:assert archive.extract('dist\\'+name)==(target/'source/dist'/name).read_bytes()
for name in ['power_monitor.py','PowerMonitor.ipynb']:assert archive.extract('notebook\\'+name)==(target/'source/notebook'/name).read_bytes()
for name in ['LICENSE','THIRD_PARTY_NOTICES.txt']:assert archive.extract(name)==(target/'source'/name).read_bytes()
assert archive.extract('packaging\\qchip.ico')==(target/'source/packaging/qchip.ico').read_bytes()
ico=(target/'source/packaging/qchip.ico').read_bytes()
count=struct.unpack_from('<H',ico,4)[0];expected=[]
for i in range(count):
    length,offset=struct.unpack_from('<II',ico,6+16*i+8)
    expected.append(hashlib.sha256(ico[offset:offset+length]).hexdigest())
pe=pefile.PE(str(target/'Qchip Power Monitor.exe'));actual=[]
for item in pe.DIRECTORY_ENTRY_RESOURCE.entries:
    if item.id==3:
        for icon in item.directory.entries:
            for language in icon.directory.entries:
                data=language.data.struct
                actual.append(hashlib.sha256(pe.get_data(data.OffsetToData,data.Size)).hexdigest())
assert len(expected)==9 and sorted(actual)==sorted(expected)
pe.close()
assert 'PowerMeter' not in pyz.toc and 'hardware_control' not in pyz.toc
result={'passed':True,'exe_sha256':sha(target/'Qchip Power Monitor.exe'),'frozen_source_items':len(manifest['files']),'actual_packaged_modules_matched':modules,'assets_match':True,'tray_icon_matches_frozen_source':True,'exe_native_icon_frames_match_mac_ico':9,'original_notebook_or_PowerMeter_module_imported':False,'instrument_calls':0}
evidence = root / 'evidence' / f'ui_{VERSION}'
evidence.mkdir(parents=True,exist_ok=True)
(evidence/'frozen_audit.json').write_text(json.dumps(result,indent=2),encoding='utf-8');print(json.dumps(result))
