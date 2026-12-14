# U校园自动化助手维护约定

## 先确认范围

- 对照桌面入口和目标仓库，记录版本、分支、HEAD、已暂存和未跟踪文件。保留现有修改，在独立开发副本中工作。提交前审查 `git diff`、`git diff --cached` 和 `git ls-files --others --exclude-standard`，按职责提交并记录恢复点。
- 重要修改先写可失败的验收条件。修复要有原问题复现、正常对照及修复后回归。新功能说明参数、默认行为、状态、失败退出和回滚。对等重构用相同样本比对返回值、异常、文件、日志及资源释放。
- 禁用或替换功能、改变公开行为、迁移用户数据、扩大平台操作权限、访问真实环境、推送、合并、打标签、上线或重建发布均需明确授权。先确认授权范围，分阶段工作到当前阶段为止。

## 找到实际入口

- 桌面批处理转交项目启动脚本和 `tools/ui_server.py`。面板可启动 `tools/study_ai.py` 子进程。AI 入口管理会话、逐遍执行和落盘，`upc/study_results.py` 只判定任务结果和汇总报告。
- `main.py` 单独处理列目录，其余主要执行交给 `upc/runner.py`。两条路径共用部分配置、日志、浏览器和 RunState，报告与中断处理有差异。保留 Windows 批处理入口及 Python 3.10 兼容性。
- `mobile/` 是独立脚本。`auto_twai.py` 复用 `talk.py`，通过 `mobile_uia.py` 读取界面。`device_cli.py` 管理退出约定。PC 不支持的任务不能据此认定已完成。

## 保护行为和数据

- 区分执行、外部确认、内部状态、持久化与报告。退出 0 和 done 计数均不证明每项成功。未知结果保留 unknown，已提交待评和失败分开。只读查询优先于重置。状态合并保留旧记录，写入失败要可见。保持幂等、额度限制、重试上限及 finally 清理。
- 保留 TLS 校验、DPAPI、日志脱敏、来源校验及分发白名单。禁止在提交、日志、样本、产物中放入真实凭据或用户数据。保护 config.yaml 及备份、state、logs、output、个人题库、字幕、音频、mobile/shots、浏览器配置和登录态。
- 只在没有私人文件的独立源码副本运行扫描和验证，虚拟环境放在仓库外。使用合成数据和临时目录，模拟浏览器、网络、设备、模型和密钥服务。不要放宽离线审计保护。

## 必须验证和复核

```text
python -m pip install -r requirements-dev.txt -r requirements-quality.txt
python -B -X utf8 maintenance/quality.py
```

- 完整说明见 [OFFLINE_TESTS.md](OFFLINE_TESTS.md)。以运行退出码与本次 quality.json 同时核对结果。只运行 pytest 或 package.py 不足以放行。报告本地、远程和未执行项。
- 新的重要测试在 `maintenance/contracts.tsv` 登记。更名须附旧标识与新标识的对应关系。分发变化逐项审查 `maintenance/distribution.txt` 和 ZIP 内容。禁止为消除失败批量改写快照、降低断言、增加跳过或关闭规则。
- 复核者按 [.github/pull_request_template.md](.github/pull_request_template.md) 对照原需求、完整 diff 和实际输出。单人工作需另做一次故障注入和独立差异复查。涉及授权或安全风险时记录待决项，不自行放行。

## 发布与债务

- 获得版本授权后核对 VERSION、upc/version.py、CHANGELOG.md 和发布说明。推送 v* 标签或手动指定标签会触发发布。发布前确认标签指向已审查提交，回归通过后复核归档。现有同名发布会被删除重建，需事先确认并保留恢复材料。旧标签缺少新检查工具时会被阻断。
- 风险复核清单包括 `_handle_quiz` 的长分支、任务打开失败仍可能返回 0、全局缓存、固定设备坐标和等待、历史网页样本缺失。改动相关路径时更新风险、复现方式和验证范围。跨仓库只复用经本项目验证的经验。
- AI 任务未完成时，计数和三振状态要在同一次替换中保存。停留后补写可能覆盖其他写入者的更新。用 `python -B -X utf8 -m pytest -q tests/offline/test_failure_progress.py` 复核中断、并发和写入故障。该测试只验证合成任务的本地进度，不证明平台结果。
- Runner 交互勾选时，Ctrl+C 应在调度前取消并返回 130。回车、all 和 EOF 沿用原有全选行为。用 `python -B -X utf8 -m pytest -q tests/offline/test_runner_pick.py` 复核两个入口、进度文件、报告与会话释放。测试在输入处注入中断，不模拟操作系统按键传递。
- 本地题库写入要锁内重读并原子替换。保存失败不能发布未落盘的缓存或改写已确认结果。用 `python -B -X utf8 -m pytest -q tests/offline/test_bank_storage.py` 复核损坏文件、同键冲突、取消及报告。仅覆盖合成数据和遵守同一文件锁的写入者。
- 打开任务失败且进度保存失败时，应先保留 open_failed 和 persistence_failed，再中止本轮及后续轮次。用 `python -B -X utf8 -m pytest -q tests/offline/test_open_progress.py` 复核拒写、连续失败阈值、停用续跑、取消和下一次独立运行。合成故障在本地注入。
- 历史现场只扫描普通文件名。先扫描再锁内重读，整批成功才报告导入数量。导入失败应在创建会话前停止，目录或节级记录写入失败时保留当前任务结果并停止后续调度。用 `python -B -X utf8 -m pytest -q tests/offline/test_progress_import.py tests/offline/test_runner_pick.py` 复核并发、取消、拒写及恢复。
