from pathlib import Path
from PyInstaller.utils.hooks import collect_submodules,copy_metadata
root=Path(SPECPATH).parent
a=Analysis([str(root/'desktop.py')],pathex=[str(root)],binaries=[],
    datas=[(str(root/'dist'/name),'dist') for name in ('index.html','app.js','app.css')]+[(str(root/'packaging/qchip.ico'),'packaging')]
        +[(str(root/'notebook'/name),'notebook') for name in ('power_monitor.py','PowerMonitor.ipynb')]
        +[(str(root/name),'.') for name in ('LICENSE','THIRD_PARTY_NOTICES.txt')]
        +copy_metadata('PyVISA')+copy_metadata('PyVISA-py')+copy_metadata('pywebview'),
    hiddenimports=collect_submodules('pyvisa',filter=lambda n:'.testsuite' not in n)+collect_submodules('pyvisa_py',filter=lambda n:'.testsuite' not in n)
        +['serial','pystray._win32','webview.platforms.winforms','webview.platforms.edgechromium'],
    hookspath=[],hooksconfig={},runtime_hooks=[],excludes=['tkinter','matplotlib','numpy','pytest','PyQt5','PyQt6','PySide2','PySide6','cefpython3'],noarchive=False)
pyz=PYZ(a.pure)
exe=EXE(pyz,a.scripts,a.binaries,a.datas,[],name='Qchip Power Monitor',debug=False,bootloader_ignore_signals=False,strip=False,upx=False,console=False,
    disable_windowed_traceback=False,icon=str(root/'packaging/qchip.ico'))
