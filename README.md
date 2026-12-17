# WorkBox 工作箱

WorkBox 是 Windows 上的项目工作箱。个人项目、材料和交付记录保存在本机，个人工作台无需账号。

[下载 Windows 安装版](https://github.com/232577/workbox/releases/latest) · [使用指南](https://workbox.ltxiangzi.dpdns.org/guide.html) · [更新记录](https://workbox.ltxiangzi.dpdns.org/releases.html)

![WorkBox 项目工作台，匿名示例](docs/images/project-table-export-20261112/workbench-light.png)

*项目表导出功能的匿名源码界面，摄于 2026-11-12；安装包内容以对应发布记录为准。*

- **收好材料**：拖入消息、文件或文件夹，复制校验后归入项目，保留原件。
- **找到当前文件**：按状态、类型、日期和批次筛选；旧稿单独保留。
- **核对交付**：查看项目进度，归档交付材料并导出记录。

## 安装与更新

支持 Windows 10 1809+ / Windows 11 x64，自带运行环境，未做商业代码签名。产品版本 **1.0.0**。各正式构建的安装包、来源及校验值见 [GitHub Releases](https://github.com/232577/workbox/releases/latest)。

升级前备份 data、工作目录、归档目录及已登记的历史文稿目录。可在「高级设置 → 检查更新」获取新版；无法内置更新时，参照[安装指南](https://workbox.ltxiangzi.dpdns.org/guide.html#installation)使用完整安装包。[更新恢复](docs/UPDATE-RECOVERY.md)

<details>
<summary>2026-12-17 r1 安装包与校验信息</summary>

[GitHub 备用下载](https://github.com/232577/workbox/releases/tag/v1.0.0.20261217.1)

- 完整安装包 `WorkBox-1.0.0-Setup-x64-20261217-r1.exe`，135,525,624 字节。
- 本次更新提供完整安装包，不提供增量包。修复同一账号在另一台电脑或网页办结后，部分已有匹配项目仍留在「待开发」或「待交付」的问题。核实后显示「网页已完成」，仍可在「全部」查看，不要求补文件，不新增本机交付记录，也不重复提交原站。
- SHA-256 `ebc78f021fb495f1eab5f4d73b1d6f682040243de1519ced3517296560b15edb`
- 来源提交 `6bdc4cfb4ee3110bce0f37c29c65d49300237a47`
- 来源及载荷校验信息见该 Release 的 `BUILD_PROVENANCE.json` 与 `PACKAGE_CONTENTS.sha256`。构建验证范围见发布说明。

</details>

<details>
<summary>参与开发</summary>

技术栈为 Python 3.11、PySide6、SQLite 和 PyInstaller。Git 只同步代码，不同步个人数据和材料；正式构建来自审查通过的 main。

桌面源码位于 [`workbox/`](workbox/)。按职责查看[代码地图](docs/PROJECT-TAKEOVER-2026-11-12.md#代码地图)，按[协作指南](CONTRIBUTING.md)和[项目约定](AGENTS.md)开展开发。构建使用 [`scripts/build.ps1`](scripts/build.ps1)，见[发布规程](docs/RELEASING.md)。

```powershell
.\.venv\Scripts\python.exe -m workbox --panel
.\.venv\Scripts\python.exe -m scripts.run_tests -q
node --test website/*.test.mjs
```

[验证范围](VERIFICATION.md) · [逐版说明](RELEASE_NOTES.md) · [历史公开说明存档](docs/releases/RELEASE-NOTES-ARCHIVE.md)

</details>

个人工作台在本机归档。团队交件会将你选定的文件发送到已配置的办公室服务。软件不读取聊天或监听剪贴板。[GPL-3.0-only 许可](LICENSE) · [第三方许可](THIRD_PARTY_NOTICES.md)
