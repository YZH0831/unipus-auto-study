# U校园助手离线回归测试

## 完整质量检查

在无私人数据的独立源码副本中使用仓库外的 Python 3.10+ 虚拟环境。准备环境需要软件包来源。检查本身在本机离线执行，不启动真实服务。完整检查命令如下。

```text
python -m pip install -r requirements-dev.txt -r requirements-quality.txt
python -B -X utf8 maintenance/quality.py
```

默认结果目录由程序在系统临时区创建并打印。可用 `--out ../quality-run-01` 指定仓库外尚不存在的目录。不要用优化模式。任一检查失败、证据不完整或测试未达到契约均返回非零。工具链中断时可能没有最终报告，不能使用旧结果代替。

- `quality.json` 记录每步退出码、执行统计、历史分组和关键模块分支。`offline.xml` 可定位失败。`coverage.json` 记录语句与分支明细。报告保存在源码树外，不分发个人文件。上传前复核日志和测试输出。
- `maintenance/contracts.tsv` 每行以制表符分隔编号和 JUnit 的 `classname::name`。短横线代表普通回归。清单是最低要求，允许新增测试，拒绝漏收和重复。仅接受确实缺少脱敏样本的原有一项跳过，拒绝其他跳过和预期失败。修订清单与测试需一起审查。
- `maintenance/distribution.txt` 是按相对路径排序的完整分发清单。核对只读列表和临时合成归档。每个成员需与来源字节一致，四个占位文件必须为空。新增运行文件时复核白名单、测试准备和清单。发布构建后执行 `python -B maintenance/quality.py --archive <ZIP文件>` 再验证实际归档。
- 分支覆盖率按 `upc`、`tools`、`mobile` 三个目录统计。分子是走过的分支，分母是可测分支。比较同一解释器、工具版本和源码范围。结合行为断言复核下降原因，不按固定百分比判定。移动脚本执行与源码相同的临时副本，保留独立文件目录，覆盖率记在源码下。
- 维护者同步更新 AGENTS.md 的风险清单和复核记录。原始断言、漏收检查、敏感值扫描和分发检查有单独的负例，调整工具后须重跑。开发依赖不加入应用运行依赖。

## 运行单独的测试

在独立开发副本和虚拟环境中安装开发依赖。安装可能下载软件包，执行测试无需网络。无需安装浏览器、连接设备或填写账号。

```text
python -m pip install -r requirements-dev.txt
pytest -q
```

| 目标 | 命令 |
|---|---|
| 列出独立检查 | `pytest --collect-only -q` |
| 重现所有未修复的失败 | `pytest -q --runxfail --tb=short` |
| 核对待修项目 | `pytest --collect-only -q -m known_defect`，没有标记时返回 5 |
| 只检查离线边界 | `pytest -q tests/offline/test_isolation.py` |
| 验证真实打包逻辑 | `pytest -q tests/offline/test_distribution.py` |

开发套件按函数收集旧版 t_* 与新 test_*。直接运行原来的 8 个脚本仍可做基础自检。unittest 兼容入口只覆盖原来的两个汇总类。完整回归以 pytest 为准。默认不收集真实浏览器 smoke_browser.py 和工具目录里的身份认证脚本。

## 如何读结果

- PASS 表示断言已执行且符合预期。SKIP 表示缺少明确标注的样本。历史现场样本仅从 `tests/fixtures/scoop_sanitized.json` 读取，缺失时跳过。不要复制私人页面数据。合成样本与现场样本分别计数。
- XFAIL 表示已复现的原有问题，未计入通过。标记仅允许 `ContractViolation`。其他异常、配置错误及标记用例意外通过都会阻止正常验收。诊断模式 `--runxfail` 将这些问题按普通失败展示。
- 修复时先选中目标用例并运行 `--runxfail`。确认修复后删除对应的 known 标记，保留正确行为断言。不要对新失败批量添加标记。保留正常对照以及同一问题的其他未修复分支。
- 离线 CI 覆盖 Windows、Ubuntu 的 Python 3.10 和 3.13，另加 Ubuntu 3.12。每个环境均运行完整质量检查，上传三份报告。发布工作流复用相同矩阵，按指定标签解析出的 SHA 测试，重新检出标签后核对 SHA，再构建并核对实际归档。未通过时不会进入发布步骤。

## 隔离范围

每个用例使用单独的工作目录、临时目录和模拟主目录。进程内审计钩子阻止常见网络、子进程及仓库写操作，限制读取个人目录和其他测试的文件。测试替换浏览器、DPAPI、模型、设备和音频依赖。即使业务代码捕获了越界异常，测试清理阶段仍检查越界记录。仓库写入保护也适用于临时目录和测试报告，CI 将报告写入运行器的临时目录。

审计钩子不覆盖任意原生调用、所有第三方插件的早期初始化、已打开的句柄或任意系统元数据读取。CI 禁用外部 pytest 插件自动加载。按相同方式复核时设置环境变量 `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`。如需运行不受信任的代码，应另用系统级隔离环境。

## 阶段 2 回归记录

以下 13 组的 50 项历史失败已移除预期失败标记。正确行为断言继续运行。新增测试覆盖写入失败、并发访问、配置隔离、请求来源校验、取消及资源清理。离线结果只说明合成输入下的程序行为。

- 命令行 0 表示流程结束，任务结果以报告的 tasks 为准。历史 done 字段仍为本遍处理量。unknown 表示未获确认，submitted_subjective 表示收到成功回执后待评，incomplete 表示未完成。aborted 记录提前停止，persistence_failed 记录该项进度未能保存。取消返回 130。
- 已有 config.yaml 进入运行校验。会话模式无需在文件中填写账号。自定义配置保持原文件内容，使用独立的会话文件，不读取默认凭据槽。旧的共用会话不自动迁移。请妥善保管自定义配置中原有的明文信息。
- 移动端未拿到预期界面反馈、设备读取失败或部分操作失败时返回非零。录音失败最多重试一次。单段返回待录音状态只说明界面发生变化，整项完成还要求最终确认。
- 只读查询不会修改进度，但仍可能生成日志、会话文件和明确请求的清单。构建前用 `python tools/package.py --list` 只列文件。离线测试不能代替真实系统验收。

| 编号 | 预期行为 | 首查位置 |
|---|---|---|
| F01 | 未完成、缺少成功证据或课程身份不明时不确认结果 | tools/study_ai.py、upc/upload.py、upc/mark_seen.py |
| F02 | 保存一类进度不破坏另一类数据 | upc/runstate.py、upc/runner.py |
| F03 | 自定义配置不修改默认配置 | tools/api_run.py |
| F04 | 预览及清单查询不写业务进度 | tools/study_ai.py |
| F05 | 无标签页时参数匹配且只处理一次 | upc/runner.py |
| F06 | 失败如实上报，旧进程不能污染新任务 | upc/report.py、tools/ui_server.py |
| F07 | 设备不可用或无确认时不报成功，重试有界 | mobile/ |
| F08 | 列清单不写文件，解压后可编辑页面规则 | tools/package.py |
| F09 | 虚构敏感值要被识别，输出不显示原值 | tools/check_secrets.py、upc/logutil.py、tools/ui_server.py |
| F10 | 状态保留旧记录，禁用时不写，未知与失败有别 | upc/runstate.py、upc/page_rules.py、tools/study_ai.py |
| F11 | 相邻的六个合成控件都能被独立识别 | upc/scoop.py |
| F12 | 初始化失败也需释放已创建的驱动 | upc/browser.py |
| F13 | 刷新进程失败不能用旧会话确认恢复 | tools/study_ai.py |

## 单独运行静态检查

在独立开发环境中安装 `python -m pip install -r requirements-quality.txt`。以下命令从仓库根目录运行，无需账号、配置文件或设备。测试与运行环境均无需安装这组工具。

```text
ruff check .
ruff check --extend-select F401,F841 main.py upc/runner.py tools/study_ai.py tools/package.py upc/study_results.py mobile tests/offline/test_study_results.py tests/offline/test_ai.py tests/offline/test_distribution.py tests/offline/test_mobile.py tests/test_voice_score_report.py tests/test_manual_fixes.py maintenance tests/offline/test_quality.py
mypy
mypy --strict upc/study_results.py mobile/device_cli.py
```

默认 Ruff 规则见 `ruff.toml`，覆盖未定义名称、可变默认值、循环变量捕获等问题。未使用导入和局部变量先检查上述文件，逐步扩大范围。`mypy.ini` 先检查七个模块，跳过导入依赖的内部实现，严格模式仅检查两个新模块。通过这些检查仍需运行离线回归。
