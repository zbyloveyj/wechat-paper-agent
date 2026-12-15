# WeChat Paper Agent · 论文公众号编辑助手

从论文检索与全文证据出发，生成中文公众号 Markdown，并导出一篇一个文件、实际内嵌图片的 HTML。默认叙事为：基础信息表 → 总览 → 研究问题 → 设计与对照 → 结果 → 下一步验证 → 局限与启发。

**这是 AI 编辑与 Python 工具协作的半自动工作流。** 不是训练好的专用模型，也不是可以全自动筛出顶刊、识别所有 Figure 并保证科学结论正确的系统。

## 快速开始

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
python -m unittest -v test_agent.py test_export.py
```

离线测试不证明出版社联网下载、模型语义正确、PDF截图完整或公众号粘贴成功。证据检查验证引用编号存在，不验证每个结论由相应段落推出。发布前核对数值、统计边界、图文对应及原文和单图许可。
