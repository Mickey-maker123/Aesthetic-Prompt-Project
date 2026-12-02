# 偏好维护

## 条件化原则与组合

偏好不是互斥的风格标签。以“在什么目标下，偏好什么视觉关系，怎样落实”为一条规则，具体参考图留作证据。例：清新、轻盈任务下，使用清透光色并保持人物层次；神秘、舞台任务下，使用暗底和局部发光分离轮廓。两条可并存，是否组合取决于当前目标。不要由喜欢清亮推导不喜欢暗环境。

提案可提供 `rules`：每条包含 `id`、`principle`、`conditions`、`visual_actions`、`not_implied`、`evidence_ids`、`combinations`。组合含 `target_id`、`relation`（compatible / conditional / alternative / avoid_together）、`status`（candidate / confirmed）、`conditions` 与 `evidence_ids`。同图共选仅为 candidate 线索，不直接变成已确认关联度，不计算假精确权重。

用 `preferences.render_rules` 将结构化规则写入提案完整正文，再按原 module-propose / module-apply 逐项审阅确认。规则缺少适用条件或组合证据将被拒绝。`preference-context --modules ...` 返回当前正文中仍存在的已应用规则与关系，创作时先匹配前提，再选择组合；候选关系不能当成用户已确认偏好。

自动整理不再逐图复制选项作为长期正文：带有概括性 `rule_hint` 的选项可按相同原则与条件合并证据；其余保留为待提炼事项。已有未确认的逐图式旧提案标记为 needs_synthesis，旧确认入口不再直接应用。已有生效知识保留历史，后续用新提案整理。

preferences/*.md 是创作操作规则权威。初始为空，旧 JSON 档案保留证据和参考图，不做自动双向同步。旧档案转规则需审阅提案，不自动扩展原授权范围。

问卷闭环：整批完成后自动归组证据与共选线索；具备可靠原则和适用条件时合并为提案，缺少语义提炼时保留待办。来源图与答案事件作为证据，完成页展示完整提案正文并支持逐项采用或暂缓。提案不等于已生效知识。自由补充、反感点、实验和不确定答案继续作为原始证据保存，不能直接推断为长期规则。`questionnaire-review --id <ID>` 支持历史补整理与中断恢复。`status.questionnaire_followups` 以及 checkpoint 是持久待办入口，助手须处理未整理和待提炼事项，不能只承诺以后跟进。用户明确暂缓的提案不重复催问。

每条规则建议包含稳定ID、具体视觉行为、适用场景、例外、长期/系列/截止日范围与证据ID。抽象概念需落到视觉决策，具体动作也可只是单次要求。不要靠概念粗细自动判断长期性。

不使用假精确的权重算法。长期规则保持有效直到修订，短期默认本任务或用户指定系列/日期。跨任务重复只是更新建议的证据，不自动升级。多种风格可以并存。

先 record 真实 user_feedback/user_correction 或引用非跳过的问卷回答，读取模块指纹。module-propose 输入JSON包含 id、module、base_sha256、reason、evidence_ids（非空）、content（完整新Markdown正文）。

`python scripts/lab.py module-propose --input <文件>` 输出完整审阅内容及 proposal_sha256。向用户说明为什么更新、修改内容、适用边界；不清楚先问。用户同意后运行：

`python scripts/lab.py module-apply --id <提案ID> --sha256 <提案指纹> --text "用户真实确认原话" --source "当前对话"`

模块已变、提案已变或已应用都拒绝覆盖。state/module-history 保存前后正文、提案、确认事件。回滚建立新提案，保留历史。暂缓/拒绝记录反馈，无新证据不重复催问。工具无法识别操作者伪造原话，助手必须遵守真实授权规则。

用户可手动维护 Markdown，下次先检查实际变化，勿伪造授权记录；自动更新应使用项目工具。交互设置在 config/user-settings.json，流程在 AGENTS.md，审美更新不自动授权修改这两者。

## 预固定

整批问卷提交完成时，questionnaire-review 先写入按回答指纹标识的 `state/questionnaire-reviews/*-prefixed.json`，保存完整题卡及原始证据，再生成语义提案。重复执行复用快照，回答变化另存新指纹，不覆盖旧证据。快照为候选证据资产，不能用来绕过 module-apply。status 与完成反馈显示 prefixed；历史问卷可重跑 questionnaire-review 补存。

创作轮次切换时，通过 record、session-save 保存后续反馈、最终任务约束、完整提示词版本及待办，随后 checkpoint；不把动作、袜子款式等单次选择自动提升为长期规则。
