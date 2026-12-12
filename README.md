# Qchip Power Monitor

Windows 多通道光功率监视器。支持实时功率与峰值、dB 补偿、SQLite 日志、多通道曲线和 CSV 导出。

## 安装

在 Windows x64 上安装仪器所需的 VISA 驱动和 WebView2。访问私有仓库时，先用 [GitHub CLI](https://cli.github.com/) 执行 `gh auth login`，登录有访问权的账号。然后在 PowerShell 运行

```powershell
gh api -H 'Accept: application/vnd.github.raw+json' repos/youchang0908/qchip-power-monitor/contents/installer/bootstrap.ps1 | Out-String | iex
```

也可从 [Releases](https://github.com/youchang0908/qchip-power-monitor/releases/latest) 下载 Windows ZIP，全部解压后双击 `Install.cmd`。

## 使用

- **设置 → 设备** 添加 USB 功率计。**显示与排序** 选择需要采样的设备。
- **设置 → 日志** 开启记录，默认每台每 2 秒最多记录一笔有效读数。
- **设置 → 关于 → 检查更新** 可安装新版。重启会短暂停采，已有配置和日志继续使用。
