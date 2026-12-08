# 发布验收与边界

具体版本的自动化结果以 [Actions](https://github.com/miraclestar-w/SeedHarbor/actions/workflows/checks.yml) 和 Release 附件报告为准。测试任务与平台矩阵由 [checks.yml](../.github/workflows/checks.yml) 定义；行为断言在 [tests/](../tests/)，不在本文重复维护清单。

自动化通过不代表任意 NAS 文件系统、权限配置或历史数据规模均已验证。平台跳过项不算验收通过；演示截图使用虚构任务和目录，不是设备实测或性能测量。

仍需在实际设备验证：

- 具体 NAS、Windows 文件主机与 SMB 的路径映射、权限和删除语义。
- 系统文件对话框、局域网权限提示、缩放及不同历史数据规模的升级。
- 应用尚无 Apple Developer ID 签名 / 公证或 Windows 发布者签名；系统可能阻止打开。
- Windows ARM、32 位系统和旧 macOS 不属于首批原生支持目标。

首次使用请采用独立测试目录与可丢弃文件。具体步骤见 [发布入口](RELEASING.md)。反馈附系统、应用和下载器版本及脱敏诊断；结果不确定时先核对，不要重复执行。
