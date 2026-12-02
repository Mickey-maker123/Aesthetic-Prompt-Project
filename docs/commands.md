# 本地命令指南

命令在项目根目录运行，或在子命令前加 `--root "项目根目录"`。--input/--text-file 为实际 JSON/文本文件路径，建议绝对路径或项目根目录相对路径。所有 JSON 输入先按 templates 和数据契约填写真实 ID，模板本身不是可导入知识。

## 读取与收图

```console
python scripts/lab.py status
python scripts/lab.py scan
python scripts/lab.py import --image "原图路径" --prompt "可选原提示词文件"
python scripts/lab.py record --input work/observation.json
python scripts/lab.py validate
```

record 输入：kind、text、source、sample_ids、scope；observation 加 viewed_sha256。correction 加 supersedes_event；proposal_decision 加 proposal_id 和 decision=deferred/rejected。没有提示词时省略 --prompt。source 是真实描述，不是伪造消息 ID。

## 问卷

快速准备一页：`python scripts/lab.py questionnaire-prepare --input work/page.json --expect-revision 0`。输入同 create，增加 source，每题增加 observation（实际看过后的简短观察），无需预先调用 record 或填写 observation_event_id。整页观察与题卡一次事务写入；追加下一页时使用同一 id 与最新 expect-revision。失败不会留下半页观察或题卡，CLI 成功后自动 checkpoint。

选项可附 rule_hint（id、principle、conditions、visual_actions、not_implied、combinations），供用户选择后按条件合并；不是出题时就确认偏好。没有可靠概括就不填，留待完成后结合反馈提炼。原图、内容指纹、真实观察与授权检查全部保留。

整批连续问卷：创建 JSON 可包含 `sample_ids`（本批全部样本 ID），`questions` 先放已看过的首屏。用户填写时继续准备后续题卡，在同一问卷追加，页面会自动接续。未准备完的图片计入总数，不会误报完成。

```console
python scripts/lab.py questionnaire-append --id questionnaire-001 --input work/next-page.json --expect-revision 2
python scripts/lab.py questionnaire-review --id questionnaire-001
```

追加输入为 `{"questions": [...]}`，每题仍须真实观察事件和内容指纹，不能重复图片、题号或短编号。版本以当前读取值为准。review 用于历史完成问卷补整理和中断恢复；整批正常答完会自动整理。完成页可审阅完整正文后逐项采用或暂缓，未点击采用不会更新长期模块。status 和 checkpoint 保留待准备、待整理、待确认、原话待提炼事项。

```console
python scripts/lab.py questionnaire-create --input work/questionnaire.json
python scripts/lab.py questionnaire-view --id questionnaire-001
python scripts/lab.py questionnaire-render --id questionnaire-001
python scripts/lab.py questionnaire-answer --id questionnaire-001 --input work/answers.json --expect-revision 1
python scripts/lab.py questionnaire-view --id questionnaire-001 --all
python scripts/lab.py questionnaire-control --id questionnaire-001 --action pause --expect-revision 2 --text "先停一下" --source "当前用户请求"
python scripts/lab.py questionnaire-control --id questionnaire-001 --action resume --expect-revision 3 --text "继续看图" --source "当前用户请求"
python scripts/lab.py questionnaire-revise --id questionnaire-001 --question question-01 --input work/question-v2.json --expect-revision 4
```

每次写操作后先读返回的最新 revision；示例数字仅演示，不能照抄旧版本。end 表示用户结束剩余题，和 pause 不同。view 是只读查看下一页，不自动恢复暂停。render 生成本地只读 HTML 题卡，无服务器、没有假提交按钮；图片从当前索引读取，原图缺失明确提示。回答回到聊天，answer 成功后才算落盘。

## 候选和正式档案

```console
python scripts/lab.py candidate-save --input work/candidate.json --expect-revision 0
python scripts/lab.py profiles --query "空间 投影" --limit 3
python scripts/lab.py proposal-save --input work/proposal.json
python scripts/lab.py check-proposal state/proposals/proposal-001.json
python scripts/lab.py approve state/proposals/proposal-001.json --text-file work/user-approval.txt --source "当前对话：用户同意此具体范围"
python scripts/lab.py apply state/proposals/proposal-001.json --approval-event evt-返回的真实ID
```

approve 不能自行填写“用户同意”；只有真实同意或范围完全一致的既有授权才能调用。check-proposal 不等于用户批准。没有旧档案时 profiles 返回空，助手先从图片引导。query 为空列少数 active 档案；文字命中不代表视觉相似。

## 设置、创作和恢复

```console
python scripts/lab.py configure --input work/settings.json --expect-revision 0 --text "选标准模式" --source "当前用户选择"
python scripts/lab.py session-save --input work/session.json --expect-revision 0
python scripts/lab.py session-complete --id task-001 --expect-revision 1 --result sessions/task-001/result.png --text "这次结果完成了" --source "实际用户确认"
python scripts/lab.py checkpoint
python scripts/lab.py recover
```

settings 使用当前完整配置，只修改明确要求的字段，revision +1；切勿用默认模板覆盖个性化设置。session-save 只保存提示词时保持 in_progress。recover 仅有 pending-transaction 时使用，且只完成已准备的事务。所有写命令串行执行，不混用直接修改 JSON。

## 交付与迁移

```console
python scripts/lab.py export-clean --destination "新的空白项目路径"
python scripts/lab.py backup --destination "项目外的私人备份.zip"
python scripts/lab.py restore --archive "私人备份.zip" --destination "新的恢复目录"
python scripts/lab.py migrate --source "旧实例路径" --dry-run
python scripts/lab.py migrate --source "旧实例路径" --destination "独立的新实例路径"
python scripts/lab.py compatibility
```

导出/备份/迁移不会提交或上传。实际迁移会携带私人资料到用户明确指定的新目录；本发行版仅在合成测试副本验证，未迁移真实私人实例。详见 portability.md。

模块在提案后变化时，运行 `questionnaire-review --id <ID> --refresh` 生成基于当前模块的新提案；旧提案标记为 superseded，重新审阅后再采用。自由补充与反感点处理后，用 `questionnaire-notes --id <ID> --decision resolved --text "具体提炼结果及关联提案" --source "助手按真实证据整理"` 关闭此项待办；用户明确要求暂缓时使用 deferred 并保留原话。此操作不授予长期模块写入权限。
