# Foldback（折返）

> Windows 本地优先（Local-First）的文件自动整理器——面向下载目录与桌面的开源轻量化 Hazel 替代方案，内置 **Dry-Run 无损预演** 与 **SQLite 事务级一键「后悔药」**。

![Foldback Dry-Run 预演视图](article/images/01_dryrun_preview.png)

## 为什么做 Foldback？

自动整理工具让人不敢打开的真正原因，从来不是规则不够多，而是**害怕一次误操作把几百个文件挪丢、覆盖，而且无法一键复原**。

Foldback 围绕四个底线设计：

- **零第三方依赖**：仅使用 Python 3.10+ 标准库（`http.server`、`sqlite3`、`pathlib`、`shutil`、`hashlib`），无需 `pip install`，不装 Electron，500 文件压测峰值堆内存仅 **2.05 MB**。
- **100% 本地运行，永不静默删除**：无账号、无联网、无遥测；对吃灰安装包与重复副本仅移入隔离目录，绝不自动调用删除。
- **先预演（Dry-Run），后执行**：执行前逐条展示 `原文件名 → 目标归档路径` Diff、规则命中统计与防覆盖重命名提示，自动跳过浏览器 `.crdownload` / `.part` 及 Office `~$` 锁定文件。
- **SQLite WAL 事务级「后悔药」**：每次整理自动记录源/目标路径、文件头 SHA-256 指纹与本次新建目录清单，随时可按批次逆序无损还原并自动清理新建空目录。

## 快速开始

确保本机已安装 Python 3.10+（Windows 推荐从官方商店或 python.org 安装）：

```bash
git clone https://github.com/Gek1t/foldback.git
cd foldback
python foldback_app.py
```

Windows 用户也可以直接双击根目录下的 `start.bat`，启动后会自动在默认浏览器打开本地控制台 `http://127.0.0.1:18420`。

常用启动参数：

```bash
python foldback_app.py --port 18420 --data-dir ./my_data --no-browser
```

## 内置规则与模板变量

支持类 Hazel 的 `ALL / ANY` 多条件组合规则，路径模板支持以下动态变量（基于文件真实修改时间）：

- `{year}` / `{month}` / `{day}` / `{date}`（如 `2026-12-23`）
- `{name}`（完整文件名）/ `{stem}`（主名）/ `{ext}`（含点后缀）/ `{ext_upper}`（大写后缀，如 `PDF`）

默认开箱即用 6 条高频规则：

1. **重复下载副本隔离**：识别 `xxx(1).pdf` 等重复副本并移入 `_疑似重复副本/`
2. **微信图片与截图按日期规范命名**：识别微信/QQ/Snipaste/系统截图，按真实日期归档至 `图片与截图/{year}-{month}/`
3. **超 14 天吃灰安装包移入待清理区**：`.exe/.msi/.iso` 超过 14 天未修改自动归拢
4. **文档、论文与课件按年月分类归档**：`.pdf/.docx/.pptx/.xlsx/.md` 按年月与格式折叠
5. **压缩包集中收纳**：`.zip/.rar/.7z/.tar/.gz` 归档至 `压缩包归档/`
6. **常规音视频与图片兜底归档**

## 实测基准（500 文件隔离沙箱）

运行内置单元测试与基准压测：

```bash
python tests/test_and_bench.py
```

在 Windows 11 NTFS 本机环境实测（500 个混杂文件，含 20 个锁定/下载中临时文件、1 处已有同名目标文件冲突）：

| 实测项 | 结果 |
| :--- | :--- |
| Dry-Run 扫描 500 个顶层文件 | **182.6 ms**（热缓存交互下 ~68 ms） |
| 安全归档 450 个命中文件（含建 47 个目录 + 写 SQLite WAL） | **577.7 ms** |
| 一键「后悔药」撤回 450 个文件 + 自动清理 47 个空目录 | **349.2 ms** |
| 全量 500 文件 SHA-256 字节级校验 | **100% 一致（0 覆盖、0 丢失）** |
| Python 峰值堆内存占用 | **2.05 MB** |
| SQLite 审计数据库体积 | **220.0 KB** |

## 开源协议

MIT License.
