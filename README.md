# Qchip Power Monitor

Windows 多通道光功率监视器。支持实时功率与峰值、dB 补偿、SQLite 日志、多通道曲线和 CSV 导出。

## 安装

使用、安装和更新均无需 GitHub 账号、令牌或 GitHub CLI。在 Windows x64 上安装仪器所需的 VISA 驱动和 WebView2。退出正在运行的旧版后，在 PowerShell 运行

```powershell
Invoke-RestMethod https://raw.githubusercontent.com/youchang0908/qchip-power-monitor/main/installer/bootstrap.ps1 | Invoke-Expression
```

也可从 [Releases](https://github.com/youchang0908/qchip-power-monitor/releases/latest) 下载 Windows ZIP，全部解压后双击 `Install.cmd`。

如果 v0.2.0 或 v0.3.0 提示安装 GitHub CLI，请用上面任一方法升级一次。从 v0.3.1 起，程序直接从公开发布页获取版本清单，下载后核对安装包大小和 SHA-256。

## 使用

- **设置 → 设备** 添加 USB 功率计。**显示与排序** 选择需要采样的设备。
- 已连接设备显示当前采集波长和探头范围，单位为 nm。点刷新图标可重新读取。输入目标值后点 **应用** 会立即写入该功率计并读回核对，关闭设置不会撤销。连接、重启和保存名称或补偿均不会写入波长。
- 改变波长后，该设备的峰值重新统计，Python 调用需重新获取设备对象。历史日志不记录波长，跨波长比较时请另记切换时间。
- **设置 → 日志** 开启记录，默认每台每 2 秒最多记录一笔有效读数。
- **设置 → 关于 → 检查更新** 可安装新版。重启会短暂停采，已有配置和日志继续使用。

## 在 Python 或 Jupyter 读取

保持软件运行，并在总览显示目标设备。在 **设置 → 关于 → 下载接口与示例** 获取 [power_monitor.py](notebook/power_monitor.py) 和 [示例 notebook](notebook/PowerMonitor.ipynb)，解压到同一目录。客户端只使用 Python 标准库，不会另开 VISA 会话。

```python
from power_monitor import connect

monitor = connect(timeout=3)
print(monitor.devices())
pm = monitor["output"]            # 换为总览里的唯一名称
watts = pm.readPowerMeter()       # 新样本，补偿前的 W
s = pm.read_sample()              # 再取一笔，比较同一时刻的两种口径
print(s["last_read_at"], s["raw_w"], s["power_w"])
```

用 `monitor.meter("output", field="power_w")` 直接读取已补偿的 W。每次调用都等新样本，独立于日志间隔。v0.3.0 只返回请求后才开始查询的有效值，v0.2.0 兼容模式等待两笔新增有效样本。超时抛出 `TimeoutError`。设备隐藏、断开或软件重启后，请重新连接并获取设备对象。

本机接口仅供同机使用。脚本按需读取，连续运行时可能跳过中间样本。需要全量记录时，请把日志间隔设为跟随采样。

## 开源与构建

项目源码和 Python 示例使用 [MIT 许可证](LICENSE)。[第三方组件](THIRD_PARTY_NOTICES.txt) 保留各自的许可。VISA 驱动和 WebView2 Runtime 由用户另行安装。

使用 Windows x64、Python 3.9 和 Node.js。在单独的源码副本里运行以下 PowerShell 命令，构建依赖仅装入项目环境。

```powershell
py -3.9 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-build.lock
npm ci
.\Build.ps1
.\.venv\Scripts\python.exe audit_release.py
.\.venv\Scripts\python.exe installer\package_zip.py
```

发布新版时，将 `release/desktop_<版本>/` 中的 Windows ZIP、Jupyter ZIP 和 `power-monitor.json` 一起上传到同一 GitHub 正式版。保留自动生成的文件名。
