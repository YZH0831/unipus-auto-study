# U校园自动化助手（unipus-auto-study）

![Python](https://img.shields.io/badge/python-3.10%2B-blue)
![License](https://img.shields.io/badge/license-MIT-green)
![Version](https://img.shields.io/badge/version-v1.2.2-orange)

> 用 **真实浏览器**（Playwright 驱动本机 Edge）完成 U校园（Unipus）课程的
> **学习时长、视频/音频、单元测试、口语录音**，带 **AI 版两遍满分答题**
> （交卷后解密判题接口拿标准答案）、**多策略选择器回退**、
> **环境自检 / DOM 探针 / 密钥图形设置 / 断点续跑**等工程配套。
> PC 端做不了的 `ai-spoken`（Talk with AI）走 `mobile/` **真机自动化**（ADB 驱动）；
> 双击桌面入口打开**本地控制面板**，不用记命令行。
> 提交成功必须有请求或页面变化证据，未答/未提交不记 `done`；浏览器主链路与
> 时长 WebSocket 通道均默认强制 TLS 校验证书（WebSocket 仅显式设置
> `UNIPUS_WS_INSECURE=1` 时可降级，会打印风险警告），账号密码用 DPAPI 加密存本机。

当前源码版本 **v1.2.2**（2026-12-14）｜平台 Windows 10/11｜许可 MIT
GitHub 仓库：https://github.com/YZH0831/unipus-auto-study

> **EN** · Automate Unipus (U校园) courses with a real browser (Playwright + Edge):
> study time, video/audio, unit quizzes and speaking recordings, with AI answering,
> resume-from-checkpoint, a local control panel and ADB-based mobile automation for
> PC-unsupported speaking tasks. Hardened submit-state checks, TLS verification and
> DPAPI-backed credentials. Windows, MIT.

## 更新说明

当前源码版本 **v1.2.2**（2026-12-14）。

- **v1.2.2**：修复 Runner 选单元时的 Ctrl+C 取消处理，强化本地题库与进度保存的一致性，遇到关键进度写入失败时保留任务结果并中止后续调度。

- **v1.2.1**：把单项任务判定与报告汇总抽成 `upc/study_results.py`，并拆开参数解析、进度准备与日志渲染；统一移动端三个入口的退出码与异常处理（失败即停、不再误报成功），修复任务名为空时日志切片报错；新增 `maintenance/` 维护规范与 `quality.py` 统一离线检查（297 个测试标识、13 组历史缺陷、114 个分发项），发布前门禁改为「resolve → 离线回归 → 归档校验」。运行依赖不变。
- **v1.2.0**：新增离线测试隔离体系与 CI 工作流；修复状态、配置、资源、控制面板、移动端及分发类共 13 组缺陷，累计 42 项新增回归检查。
- **v1.1.9**：PC 端不支持的 `ai-spoken` 标记为已看，不再反复重试；按页面校验 `courseId` 避免串题；新增运行状态记录防重复回放。
- **v1.1.8**：新增 `mobile/` 真机自动化，专治 PC 端做不了的 Talk with AI 1~4（电脑发声、手机麦克风收音）。
- **v1.1.7**：修复主观题上传卡住、下拉切换与角色选择误判。

完整历史见 [CHANGELOG.md](CHANGELOG.md)。

---

## 一、它解决什么问题

U校园最耗人的不是"学不会"，而是这三件事：

1. **学习时长必须真实累积**。平台按页面停留计时，挂着不动的窗口会被判无效，
   一个单元一堆 Micro/Tab/Task，挨个点够时间是纯体力活。
2. **单元测试要一道道点**。选择题、填空题、听力题混着来，还限时。
3. **口语跟读要一段段录**。流程繁琐，且分数依赖语音识别，机器帮不上忙。

主做法是：**真实浏览器 + 真实点击 + 真实停留**，把"人已经做过的事"自动化。
另有两个辅助通道会构造平台私有接口载荷：学习时长 WebSocket 心跳
（`upc/ws_duration.py`）与讨论页"标记已看"（`upc/mark_seen.py`）。它们默认同样
校验证书，但**不是零接口调用**，请按所在平台的使用条款自行评估。

## 二、功能

| 模块 | 能力 |
|---|---|
| 登录 | 手动登录一次后长期复用登录态；掉线自愈；账号密码用 DPAPI 加密存本机，不再明文写 `config.yaml` |
| 目录解析 | Unit → Section → Micro 三层树自动展开识别；多套选择器回退 |
| 刷时长 | 三种模式：总时长均分 / 单点固定 / 按平台剩余时长补足 |
| 视频音频 | 自动播放、解锁播放器控制、可选倍速、等播完再走、卡顿自愈 |
| 单元测试 | 本地题库 → 大模型 → 试答嗅探 → 兜底，**任何情况不留空**；答案按传入值填充并读回 DOM 核对，未答/未提交不计完成 |
| 口语录音 | 伪麦克风走完录音→提交流程（分数看平台，不保证） |
| 反风控 | 贝塞尔鼠标轨迹、随机延时、随机滚动、长暂停、节奏抖动 |
| 可观测 | 逐项日志、Markdown+JSON 报告、进度落盘可续跑、日志自动脱敏 |
| 未完成清单 | `--leftover` 只读扫一遍：把叶子分成「已完成 / 待做 / 只能 App / 需上传 / 题型不支持 / 已交卷（等老师评分）」，落盘 `output/leftover.md` |
| 上传作品题 | Unit project 这类「拖文件才算作答」的页面：大模型写作品 → 零依赖生成 PDF → 直接投递到隐藏 file 控件 → 再提交 |
| 工程化 | 环境自检 `doctor`、**DOM 探针** `probe`、密钥图形界面、密钥扫描、打包 |

## 三、安装

### 环境要求

| 项 | 要求 |
|---|---|
| 操作系统 | Windows 10 / 11（64 位） |
| Python | **3.10+**（安装时勾选 `Add python.exe to PATH`） |
| 浏览器 | Microsoft Edge（系统自带）或 Chrome。程序**不下载**额外浏览器，直接用你本机装的 |
| 网络 | 能访问 `u.unipus.cn` / `ucontent.unipus.cn` |

### 步骤

```
1. 把整个 unipus-auto-study 文件夹放到一个不会被误删的位置
2. 双击 setup.bat          ← 自动建 .venv + 装依赖 + 环境自检
3. 双击 start.bat          ← 打开菜单
```

国内镜像已内置三级回退（阿里云 → 腾讯云 → 官方 PyPI），无需手动配镜像。

## 四、第一次使用

```
① 双击 start.bat
② 选 [9] 编辑配置，把课程地址粘到 course.url
       （浏览器打开你的课程 → 复制地址栏 → 形如
        https://ucontent.unipus.cn/#/course/xxxx）
③ 选 [1] 试运行 —— 只扫描目录，验证能不能识别到 Unit/Task
④ 能识别了，再选 [2] 正式运行
```

首次运行会弹出浏览器窗口，**在里面登录一次**，之后靠 `state/storage_state.json` 复用。

## 五、配置要点

全部配置项见 `config.yaml`（每项都有中文注释）。最常改的四个：

```yaml
course:
  url: "https://ucontent.unipus.cn/#/course/你的课程id"   # ★ 必填

duration:
  mode: total          # total / per_item / remaining
  total_minutes: 60    # 本次一共刷多少分钟

quiz:
  strategy: hybrid     # hybrid / sniff / cache / llm

video:
  speed: 1.0           # 平台可能检测倍速，不确定就保持 1.0
```

### 时长三种模式怎么选

| 模式 | 含义 | 适合 |
|---|---|---|
| `total` | 总分钟数平均分给所有 目录×Tab×Task | 常规，可预测（推荐） |
| `per_item` | 每个 Task 固定停 N 秒 | 想精确控制单点节奏 |
| `remaining` | 读平台"还需学习 X 分钟"，刷到满足为止 | 只想把差的那点补齐 |

### 答题四种策略怎么选

| 策略 | 做法 | 风险 |
|---|---|---|
| `cache` | 只查本地题库 | 最保守，题库空时全走兜底 |
| `llm` | 直接问大模型 | 需 API Key，准确率取决于模型 |
| `sniff` | 先随便答→交卷→从返回数据里捞正确答案→重做 | **会消耗一次作答记录** |
| `hybrid` | cache → llm → 兜底 | 最实用，不消耗作答次数（默认） |

想用大模型：菜单按 `K`，图形界面里填 Key，点「测试连通性」再保存。
支持 DeepSeek / Kimi / 智谱 / 通义 / 本地 Ollama / 任意 OpenAI 兼容网关。

## 六、识别不到东西怎么办（重要）

U校园不同课程、不同学期的 DOM 结构会变。程序的应对是**多套选择器回退链**，
但总有踩不到的情况。这时候用 **DOM 探针**：

```
start.bat → 按 [P]
```

它会：
1. 打开浏览器，你手动进到课程学习页
2. 打印每组选择器命中了几个元素（一眼看出哪条链断了）
3. 列出所有 iframe、目录节点、Tab、Task 的真实 class 名
4. 结果存到 `output/probe_*.json` 和 `output/probe_*.html`

拿到这两个文件，改 `upc/selectors.py` 里对应的选择器列表即可——
**所有选择器都集中在那一个文件里，业务逻辑不用动**。

## 七、工程结构

```
unipus-auto-study/
├── main.py                 入口 / CLI
├── config.yaml             配置
├── upc/
│   ├── selectors.py        ★ 所有 DOM 选择器（校准只改这里）
│   ├── config.py           YAML 配置 + 默认值 + 校验
│   ├── browser.py          浏览器会话 / 登录态 / 健康探测
│   ├── login.py            登录 / 重登
│   ├── menu.py             目录树解析（Unit/Section/Micro）
│   ├── tabs.py             Tab / Task 枚举与点击
│   ├── dwell.py            ★ 刷时长计时引擎
│   ├── video.py            视频音频播放
│   ├── quiz.py             ★ 单元测试答题
│   ├── sniff.py            ★ 响应嗅探（试答提取答案）
│   ├── llm.py              大模型客户端
│   ├── speaking.py         口语录音
│   ├── humanize.py         拟人化
│   ├── popups.py           弹窗处理
│   ├── study_results.py    单项判定与整遍报告汇总（v1.2.1 拆出）
│   ├── atomic.py           状态文件原子写入
│   ├── runstate.py         断点续跑缓存（加锁 + 原子替换）
│   ├── report.py           报告
│   └── runner.py           总编排
├── tools/
│   ├── study_ai.py         AI 两遍刷课主流程
│   ├── ui_server.py        本地控制面板服务
│   ├── doctor.py           环境自检
│   ├── probe.py            ★ DOM 探针
│   ├── set_key_gui.py      密钥图形界面
│   ├── check_secrets.py    提交前密钥扫描
│   ├── package.py          打包
│   └── wb_helper.py        异常兜底唤起
├── mobile/                 真机自动化（ADB，PC 不支持的口语任务）
│   ├── auto_twai.py        Talk with AI 对话流程
│   ├── talk.py             发送 / 状态机 / 录音
│   ├── mobile_uia.py       UI 层级读取与点击
│   └── device_cli.py       统一退出码与异常处理
├── tests/
│   ├── offline/            离线回归套件（禁网络/子进程/仓库写入）
│   ├── test_*.py           历史缺陷回归与流程测试
│   └── smoke_browser.py    浏览器连通性冒烟测试
├── maintenance/
│   ├── quality.py          ★ 统一质量检查（契约/静态/隐私/分发）
│   ├── contracts.tsv       测试标识清单（297 项）
│   └── distribution.txt    分发白名单（114 项）
├── .github/workflows/      offline-tests.yml / release.yml
├── setup.bat / start.bat / run.bat
└── data/ state/ logs/ output/
```

## 八、自测

```bat
.venv\Scripts\python.exe tests\test_offline.py     :: 离线单测
.venv\Scripts\python.exe tests\smoke_browser.py    :: 浏览器冒烟
.venv\Scripts\python.exe tools\doctor.py           :: 环境自检
```

发布前的统一门禁（契约清单、静态分析、隐私扫描、分发白名单、离线回归一次跑完，
结果写入 `quality.json`；详见 [OFFLINE_TESTS.md](OFFLINE_TESTS.md)）：

```bat
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt -r requirements-quality.txt
.venv\Scripts\python.exe -B -X utf8 maintenance\quality.py
```

## 九、收尾流程（差几个叶子没做完时）

```
1. python tools/study_ai.py --book rw --leftover     ← 只读，不刷课
2. 看 output/leftover.md
   ├─ [待做]        程序就能做 → 按清单给的 --micro-from/--micro-to 跑
   ├─ [需上传作品]   已自动：直接正常跑即可（会自动写作品 + 生成 PDF 上传）
   ├─ [题型不支持]   老结论，题型可能已修好 → --retry-manual 重试一次
   └─ [只能 App]     PC 端平台就没开这个功能，只能手机 App 完成
3. 想解除「真播重做点不亮」的记账：--retry-burn-reset
```

命令行速查：

| 参数 | 作用 |
|---|---|
| `--leftover` | 只读：未完成清单 + 分类，落盘 `output/leftover.md` |
| `--plan` | 只读：本次将处理/跳过哪些叶子 |
| `--micro 13` / `--micro-from 2 --micro-to 95` | 只做指定节 |
| `--retry-manual` | 解除「三振出局」，让反复失败的题重试一次 |
| `--retry-burn-reset` | 清空「整节真播重做也点不亮」的本地记录 |
| `--reset-progress` | 清空全部本地缓存（平台改版后用） |

## 十、已知限制（诚实版）

1. **口语题拿不到分**。平台会把录音做语音识别跟原文比对，伪麦克风只能把流程走完。
2. **倍速可能被检测**。平台若判定非真实观看，学习时长可能不计。默认 1.0 最稳。
3. **`sniff` 策略会消耗一次作答**。第二次用正确答案重做，但痕迹留在平台记录里。
4. **选择器依赖页面结构**。平台改版就会失效，用 `probe` 重校准。这是这类工具的通病。
5. **不并发多账号**，无服务端调度。
6. **必须在可见窗口里跑**。最小化可能导致平台不计学习时长。
7. **上传的作品是模型代写的**。程序只保证"有文件、能过校验"，内容质量与是否被判雷同由你自己担。
8. **PC 端讨论区发不了帖**。实测「发表」按钮点了 0 个网络请求（JS 派发/真实点击/键盘逐字输入全试过），叶子能靠「标记已看」拿 pass，但所属节的圈永远不蓝——那几节只能去手机 App 手动发一帖。`--quiz-discussion` 开关已备好，平台修好后直接用。

## 十一、免责声明

本工具仅供**个人学习效率辅助**使用。使用前请确认不违反你所在学校的
课程考核规定与 U校园 用户协议。因使用本工具产生的一切后果由使用者自负。
作者不对账号状态、学习成绩、学术诚信认定承担任何责任。
