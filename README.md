# 研迹 Paper Radar · 文献追踪与公众号编辑

设一次研究方向，之后按北京时间滚动查询 Europe PMC 和 Crossref。打开本机工作台查看增量结果、追溯检索式、读摘要、添加笔记和对比候选。选定有全文的论文后，继续生成带主图的公众号图文。

## 启动工作台

请使用 Python 3.10 或更新版本。Windows 双击 `Start-Radar.cmd`，其他系统在项目目录执行以下命令。

```sh
python radar.py serve --open
```

默认地址为 [本机工作台](http://127.0.0.1:8765/)。核心检索和工作台只用标准库。安装可选的 [MCP 扩展](MCP.md) 后，还能作为 MCP 客户端和服务端使用。

1. 初次运行默认追踪虚拟细胞、生物基础模型、精神疾病与脑影像。点“追踪设置”修改主题、补充检索词、期刊清单、回看天数和时间。点“保存并立即追踪”开始首轮。
2. “文献动态”分开显示期刊候选、重点期刊与预印本。卡片展示主题和命中词。“检索记录”展示每组请求的日期、检索式、失败或截断状态。期刊清单可以改，入选只代表刊名匹配。
3. 勾选 1–5 篇对比摘要、关键词、来源与笔记，导出调研 Markdown。收藏和阅读状态跨日期保留。“导出日报”下载最近一次检索快照。过往选题可按每行一个 DOI 导入排除清单。
4. 在详情里加入写作队列。有 PMC 编号时可准备全文与图片，材料保存在 `.radar/reading/PMC编号/`。后续将此目录传入下方的 `agent.py write`。写作和发布均需单独触发。

## 时间、主题与覆盖范围

- 每日默认北京时间 08:00（UTC+8），近 3 天包括今天与前两天。程序会从今天和上次成功日期计算补查区间。超出当前窗口的补查记录保存在“全部文献”。日期不完整的记录不会用推测日期补入。
- **本机服务运行时**自动检查时间。关闭浏览器不影响进程，停止进程或电脑关机期间无法执行。重新启动会在到点后补查。单独下载本仓库不会创建系统计划任务。若已配置其他调度器，令其调用 `python radar.py due`，并在修改运行时间后同步调整外部唤醒时间。
- 内置词表把常见中文方向展开成多条英文检索词。生物基础模型和精神影像还要满足语境规则。其他主题可补充英文短语，以免直接查询中文时漏检。库内重复出现的关键词会作为建议显示，点击可纳入追踪。
- Europe PMC 每主题最多读取 250 条，遇到上限明确标记。Crossref 用有限组标题词按相关性抽样，每组取前 35 条。数据库会延迟收录，正式首发日期和论文类型仍需对照期刊官网。空结果仅反映本轮检索范围。
- 个人数据保存在 `.radar/`，可用 `PAPER_RADAR_HOME` 指向其他私有目录。备份前先关闭服务。使用检索时会把查询词和日期发送给所选数据源。追踪不会上传笔记和全文给大模型。

| 命令 | 用途 |
| --- | --- |
| `python radar.py sync` | 立即重检，忽略当天已执行标记 |
| `python radar.py due` | 只在到点且需要执行时运行 |
| `python radar.py status` | 查看主题、数据源和最近一次检索 |
| `python radar.py configure my.local.json` | 从本地 JSON 导入设置，结构参考 topics.json |
| `python radar.py exclude past.txt` | 导入历史 DOI，一行一个 |
| `python radar.py prepare 12` | 按本机文献 ID 准备全文 |
| `python radar.py client-config` | 生成当前机器的 MCP 客户端配置 |

日报位于 `.radar/reports/latest.md`，按日期保留每日最后一次快照。检索未完成时请查看日志。命令退出码 0 表示正常或按规则跳过，1 表示失败，2 表示部分完成。

## 公众号编辑

从论文检索与全文证据出发，生成中文公众号 Markdown，并导出一篇一个文件、实际内嵌图片的 HTML。默认叙事为：基础信息表 → 总览 → 研究问题 → 设计与对照 → 结果 → 下一步验证 → 局限与启发。

追踪可以自动运行。正文由 AI 与编辑协作完成，需人工核对主图、具体数值、证据和版权。

### 手工单篇检索

Python 3.10+；核心检索、写作、导出和测试只用标准库。

```powershell
python agent.py search '"foundation model"' --days 3 --limit 10
python agent.py prepare PMC实际编号 --out output
```

从候选中选择真实 PMC 编号，替换上述占位文字。`--days 3` 表示中国时区今天及此前两天。候选按 Europe PMC 首次发表日期排序，仅覆盖该库已收录记录；不是全网检索或顶刊保证。论文的正式首发日期、期刊及旧文重复仍需 AI/人工核对。

`prepare` 生成 `source.xml`、`paper.json` 与 `prompt.txt`，尝试获取明确标记的 OA PDF 和配图。获取不到会记录问题，不把只有摘要的记录当成全文。

### 写作方式一：使用当前 AI

将 `prompt.txt` 交给 AI，根据全文和图注生成要求格式的 `draft.json`，然后运行：

```powershell
python agent.py write output/PMC实际编号 --draft draft.json
```

写作原则见 [AGENT_PROMPT.md](AGENT_PROMPT.md)。所有主图需进入正文；每节先说明问题和设计，再讲结果及后续验证。未知信息不补写，动物、观察性与临床证据分开。

### 写作方式二：调用模型接口

```powershell
$env:PAPER_API_KEY = '你的密钥'
$env:PAPER_MODEL = '支持Chat Completions和JSON输出的模型名'
# 可选：$env:PAPER_API_BASE = 'https://兼容服务/v1'
python agent.py write output/PMC实际编号 --style 我的旧文.txt
```

密钥只从环境读取，不保存。论文和你指定的风格样例会发往所配置的服务。没有样例时只应用默认结构，不声称复刻个人风格。生成内容保留 `article.evidence.md` 供核对，正文为 `article.md`。

### Figure 截图

```powershell
python -m pip install "pymupdf>=1.26.7,<2"
python agent.py crop output/PMC实际编号 --pdf 原文.pdf --plan crops.json
```

`crops.json` 中页码从1开始，矩形单位为PDF point：

```json
[{"figure_id":"F1","page":3,"rect":[35,45,285,300]}]
```

坐标需要 AI/人工查看PDF后指定。半栏图只裁相应栏；保留所有面板、坐标与图例，排除旁栏正文。跨页图本体与图注要分开定位。程序检查范围合法，**不会自动判断是否混入正文或截掉图例**。生成后必须目视核查。

`paper.json` 中 `figures` 为主图清单；如其中混入补充图，应核实后设置 `"main": false`。未引用全部主图会拒绝输出。

### 一篇一个文件

```powershell
python export_post.py output/PMC实际编号/article.md final/01_我的推文.html
```

将各篇导出到同一个 `final` 文件夹。每个HTML独立内嵌配图，不依赖旁边的图片目录；有复制标题与正文按钮。支持的是本工具生成的Markdown子集（标题、表格、段落、独立图片和HTTPS链接），不是通用Markdown引擎。

**HTML离线显示图片，不等于公众号后台一定接受粘贴图片。** 微信可能过滤base64或本地图片；后台粘贴未实测，必要时仍需上传图片。mdnice正文可使用 `write --image-base https://你的图床/文章目录` 替换前缀，本工具不自动上传图床或发布。

## 文件与职责

| 文件 | 职责 |
|---|---|
| `agent.py` | 检索、JATS解析、OA附件匹配、证据输入、模型调用、Markdown、PDF裁图 |
| `export_post.py` | 单篇独立HTML与富文本复制 |
| `AGENT_PROMPT.md` | AI编辑的工作约束与叙事要求 |
| `ARCHITECTURE.md` | 设计、状态文件、验证与局限 |
| `test_agent.py` / `test_export.py` | 离线流程与边界测试 |

不包含历史批次的硬编码脚本、真实论文、生成推文、个人写作样例、下载依赖或密钥。

## 验证

```powershell
python -m unittest discover -v
node --check web/app.js
```

离线测试不证明出版社联网下载、模型语义正确、PDF截图完整或公众号粘贴成功。证据检查验证引用编号存在，不验证每个结论由相应段落推出。发布前核对数值、统计边界、图文对应及原文和单图许可。
