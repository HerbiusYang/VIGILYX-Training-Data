# VIGILYX-Training Data

[GitHub](https://github.com/HerbiusYang/VIGILYX-Training-Data) · [MIT License](LICENSE) · [语料格式](realistic-email-threat-corpus/references/schema.md)

用于邮件安全检测、分类与防御训练的语料项目，包含 JSON 语料、本地查看器，以及指导智能体检索、改编和验收邮件的 Skill。覆盖个人消费者与工作场景中的钓鱼、身份冒用、BPC（业务流程篡改）和 BEC（商业邮件诈骗），并支持正常对照与证据不足时的独立复核。

默认以中国大陆、自然中文和人民币场景为主。根据真实活动、业务流程或已披露风险机制改编的邮件，不代表实际截获的原始邮件；既有记录也不因收录在本项目中就自动符合最新规则。

## 语料类别

| 类别 | 覆盖内容 |
| --- | --- |
| 钓鱼 | 个人消费和工作场景中的欺骗性邮件 |
| 身份冒用 | 冒用个人、组织、品牌或平台身份的邮件 |
| BPC（业务流程篡改） | 涉及修改业务流程、状态或授权的可疑邮件 |
| BEC（商业邮件诈骗） | 商业邮件往来中的欺诈请求 |
| 正常对照 | 合法业务往来、消费者通知和其他正常邮件 |

正式语料使用 `malicious`（恶意）和 `benign`（正常）两种标签。证据不足的记录进入独立复核队列。

## 邮件主题与通信主体

项目的场景文档按金融、财务、购物、工作、教育、媒体、个人和公共服务组织题材。

| 主题 | 场景示例 |
| --- | --- |
| 金融与财务 | 银行通知、付款变更、验收尾款、保险理赔 |
| 电商与个人消费 | 订单、退换货、提货授权、抽奖中奖与领奖 |
| 工作与协作 | 账号权限、会议与培训、招聘和薪资通知 |
| 教育与媒体 | 校务通知、家校沟通、媒体订阅与内容分级 |
| 公共服务 | 国补发放、退税申报、补件和进度通知 |
| 成人内容与适龄性 | 成人内容、成人推广、适龄性判断、骚扰与私密影像举报 |

通信主体示例包括银行与支付机构、保险机构、企业与云服务商、商家与平台、学校、公共服务机构、媒体和个人。成人内容与适龄性属于辅助检测主题，可独立于恶意或正常标签记录。题材口径见[选题规则](realistic-email-threat-corpus/references/topic-selection.md)、[场景说明](realistic-email-threat-corpus/references/scenario-playbook.md)和[分类与复核说明](realistic-email-threat-corpus/references/classification-quality.md)。

## 已发布的语料统计

提交 `8460a74` 的语料快照共包含 **22,555 条**样本，分为训练集 19,067 条、测试集 1,687 条和验证集 1,801 条。其中恶意样本 12,652 条，正常样本 9,903 条。中文 22,316 条，英文 121 条，中英双语 118 条。来源类型包括 22,180 条 `source-adapted`（来源改编）、1 条 `redacted-source`（脱敏来源）和 374 条历史 `synthetic`（合成样本）。

## 仓库内容

- **JSON 语料**包含[训练集](data/corpus.json)、[测试集](data/test.json)和[验证集](data/validation.json)。
- **本地查看器**支持搜索样本、查看证据与来源、做盲测和导出分类输入。
- **配套文档和脚本**包含[数据格式](realistic-email-threat-corpus/references/schema.md)、[分类与复核说明](realistic-email-threat-corpus/references/classification-quality.md)，以及渲染、校验和回归测试脚本。

```text
VIGILYX-Training Data/
├── README.md
├── LICENSE
├── data/
│   ├── corpus.json                     # 训练集，UTF-8 JSON 数组
│   ├── test.json                       # 测试集
│   └── validation.json                 # 验证集
├── corpus_viewer.py                    # 本地邮件语料工作台
├── corpus_catalog.py                   # 全库索引与按需读取
├── corpus_detail.py                    # 邮件、证据与来源展示
└── realistic-email-threat-corpus/
    ├── SKILL.md                        # 生成与维护入口
    ├── references/                     # 选题、来源、盲审与数据格式
    └── scripts/                        # 校验、渲染、重复正文检查及回归测试
```

下列命令均在项目根目录 `VIGILYX-Training Data` 中运行。

## 下载完整语料

`data/corpus.json` 通过 Git LFS 分发。安装 [Git LFS](https://git-lfs.com/) 后，克隆仓库并在项目根目录运行：

```bash
git lfs install --local
git lfs pull
```

`git lfs pull` 会把完整训练集写到 `data/corpus.json`。测试集与验证集随普通 Git 克隆下载。

## 查看语料

需要 Python 3.9 或更新版本，以及桌面图形环境和 `tkinter`。macOS 上使用 Tk 8.6 或更新版本。无需安装额外的 Python 包。

```bash
python3 corpus_viewer.py
python3 corpus_viewer.py ./另一份语料.json --page-size 75
```

默认打开项目内的 `data/corpus.json`，路径相对于脚本定位，从其他目录启动也能找到语料。启动时先显示最新追加的 50 条，再在后台建立全库索引；“最新加入”按 JSON 数组中的追加顺序，与邮件发送时间无关。打开其他文件可用右上角“打开文件…”，语料更新后点击“重新载入”。

- **找样本**：按主题、发件人、正文、往来或样本编号搜索，组合标签、领域、难度和语言筛选。筛选项括号内是全库数量，列表顶部显示当前结果数。
- **审证据**：切换当前邮件、往来历史、标注与证据、来源与改编、原始 JSON。在标注或来源页点击“查看原文”，定位到对应引文。存在配对时可查看两条样本的输入差异。
- **做盲测**：开启后隐藏标签、标签筛选、标注、来源和原始 JSON。先读邮件和往来，再对当前样本点击“揭晓答案”。
- **取分类输入**：在“样本操作”中复制或导出分类输入 JSON，也可单独导出完整记录。邮件和来源中的网址仅作为文本显示。

快捷键：`⌘F`（Windows／Linux 为 `Ctrl+F`）聚焦搜索，`⌘O` 打开文件，`⌘R` 重新载入，`⌘[` / `⌘]` 翻页。选中样本后按 Enter 可聚焦正文。

只检查 JSON 语法、不打开图形界面：

```bash
python3 -m json.tool data/corpus.json > /dev/null
```

记录格式见 [schema.md](realistic-email-threat-corpus/references/schema.md)。分类器只接收 `input`；`target` 保存标签和证据，`provenance` 保存来源及改编说明，均不作为分类输入。

## 使用 Skill 生成或续写

让具备网络搜索和文件操作能力的智能体读取 [SKILL.md](realistic-email-threat-corpus/SKILL.md)，再说明数量、标签范围和输出路径。例如：

> 按 realistic-email-threat-corpus/SKILL.md 生成一批新邮件检测语料，交付到 new_records.json。先查近期时事和邮件安全事件，说明实际覆盖、可信材料和盲审结果。

具体选题、来源和盲审提示由 [Skill](realistic-email-threat-corpus/SKILL.md) 统一维护。

标签依据当前输入中可见的行为与业务基准。中奖、截止期限、链接、陌生品牌或新地址本身不决定恶意；证据不足的记录进入独立复核队列，不混入正式训练数组。详见 [分类与复核](realistic-email-threat-corpus/references/classification-quality.md)。

## 校验

检查主语料的格式、标签、证据引用与配对一致性：

```bash
python3 realistic-email-threat-corpus/scripts/validate_records.py data/corpus.json --labels malicious,benign
```

将待验收的新批次另存为 `new_records.json` 后，执行新记录检查：

```bash
python3 realistic-email-threat-corpus/scripts/validate_records.py new_records.json \
  --strict --require-cn-context --require-grounding --require-raw-urls --require-render --require-current-year
```

只有明确要求整批详细正文时才加 `--require-detailed`；`--balanced` 用于要求标签均衡的批次，不是默认要求。`--require-raw-urls` 检查新记录没有沿用整条 URL 占位符，不要求每封邮件都含链接。校验器不会访问邮件链接或核实来源网页。

运行校验器回归测试：

```bash
python3 -m unittest discover -s . -p 'test_*.py'
python3 -m unittest discover -s realistic-email-threat-corpus/scripts -p 'test_*.py'
```

校验错误使程序以状态码 1 退出。逐条查看警告中的记录和字段，结合可信材料与收件时可见的证据完成盲审。

## 许可

项目采用 [MIT License](LICENSE)。引用的第三方资料及其中的品牌、原文和其他内容，其权益不会因本项目采用 MIT 而自动转为 MIT 授权。
