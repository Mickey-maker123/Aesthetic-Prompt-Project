# v0.1.1 数据契约（schema_version=2）

编码 UTF-8。路径持久化为项目相对路径，ID 独立于路径。原有样本索引仍使用 schema_version=1，内容哈希保持兼容。ID 为英文字母/数字起始，后续允许字母、数字、下划线、连字符，最长 160 字符。不要用用户原话拼接 shell 命令；写 JSON 文件传 --input。

## 单一权威来源

| 文件 | 内容 |
|---|---|
| project.json | 应用版本、数据契约、可选迁移来源指纹（不含源绝对路径） |
| config/user-settings.json | 初始化、交流深度、独立分页/澄清/提醒设置、平台条件 |
| samples/index.json | 内容 ID、SHA-256、路径别名、sidecar 指纹、present |
| knowledge/dimensions.json | 共享语义维度词表；不是个人喜好 |
| knowledge/feedback.jsonl | 追加事件，原话/观察/假设/授权区别保存 |
| knowledge/aesthetic-profiles.json | 唯一已生效档案状态，revision、profiles、compatibility_rules |
| state/profile-candidates/ | 未确认候选，不是默认生成规则 |
| state/questionnaires/ | 批次、题目快照、答案引用、分页与澄清进度 |
| state/proposals/、state/history/ | 待审变更、批准内容及 before/after 历史 |
| sessions/任务ID/session.json | 当前创作组合、档案版本、提示词版本和结果 |
| state/session-summary.md | 可重建的恢复入口，不覆盖真实记录 |

知识库 schema=2、revision 从 0 起，每次应用提案 +1。档案自身 version 从 1 起，替换或归档 +1。问卷与设置/创作的 revision 用乐观锁阻止旧客户端覆写。所有 CLI 写操作还有全项目写锁。工具函数供内部使用；外部调用使用 CLI 以获得锁保护。

## 事件

共同字段：id、at（UTC ISO 时间）、kind、text（原始内容）、source（真实来源说明）。可有 sample_ids、scope、batch_id、task_id、supersedes_event 等。无真实聊天消息 ID 时只写准确来源说明。

- observation：实际看图的中性记录；逐图 sample_ids 和 viewed_sha256 必须匹配当前内容。工具校验身份，不能证明模型真的看过图。
- hypothesis：助手解释，不能独立成为用户喜好。
- user_feedback：用户原话。correction 命令归为此类并记录 supersedes_event，旧记录不删除。
- questionnaire_answer：完整 question_snapshot、selected_options（ID、原文字、类型、维度）、overall、free_text、dislikes、action、原始 text、batch/questionnaire ID。
- approval：提案内容 SHA-256、基础知识库 SHA-256/revision、真实同意原话。只对当前具体内容生效。
- profile_update：对应提案与授权 ID。
- creation_completed：真实结果与用户完成确认，不由“写出提示词”自动产生。

每个答案保留批次来源。相同图别名、同批回答、同作品修改不能当多次独立验证。纠正保留链路；旧被纠正内容不能因仍存在就当作最新认可。

## 问卷

顶层：schema_version、id、batch_id、revision、status、purpose、page_size、questions、next_question_ids。

status：in_progress / paused（用户明确暂停）/ completed（全部题已答或跳过）/ ended（用户提前结束剩余题）。purpose 为 liked_references/generated_results/improve/mixed/unknown；每张的实际反馈优先。

题目：id、version、sample_id、sample_sha256、short_label、overview、observation_event_id、options、state、answer_event_ids、history。

options 含 4–6 项，每项 id、text、type=observation/interpretation、dimension_id。氛围意图为 interpretation。共有整体感受/跳过/自由补充由 UI 适配层提供，不占 4–6 个视觉选项。

题目 state：pending / answered / skipped / needs_clarification。next_question_ids 从未答/待澄清中按原顺序取 page_size 个；问题已答的选项重写时保存旧 history，新版重新待答。原短编号与内容身份不变。

提交 answers 数组：question_id、question_version、selected_options（ID 数组）、overall（like/dislike/mixed/unsure/experiment/null）、raw_text、free_text、dislikes、action（answer/skip/clarify）。纠正已有答案另附 supersedes_event。整体 dislike 和局部选项可并存，未选是未知。跳过不能偷偷携带喜好判断；含义不明先 clarify 保留原话。

## 审美档案

每条：id、version、status、title、summary、domains、exclusions、representatives、dimensions、relationships、allowed_variations、unknowns、derived_from、evidence_ids、conditions。

- candidate 仅在候选目录；知识库中只允许 active/archived。
- representatives：sample_id、uses（维度 ID 数组或 overall）、evidence_ids。一图多用途，不推导整图认可。
- dimensions：dimension_id、attractions、dislikes、unknowns；吸引/排斥每条 text 与 evidence_ids。可空，保留整体认可但原因未知。
- relationships：text、dimension_ids、evidence_ids，记录维度配合关系。
- allowed_variations/unknowns/derived_from 为字符串数组。合并/拆分的新档案引用旧 ID，旧档案归档保留历史。
- conditions：persistent；series+series_id；until_date+start_date/end_date。长期多风格并存，无静默数值衰减。条件适用性由助手在当前任务选择时核对。

内置 dimension_id：composition_space、color_relationships、lighting、material_expression、subject_environment、mood_intent、subject_identity、custom。custom 中保留用户原有概念，不强制改写成标准术语。

## 提案

schema_version、id、base_revision、reason、evidence_ids、questions、changes、validation_plan。questions 非空可存草稿但不能批准。changes：add+profile；replace+profile+expected_version；archive+id+expected_version。同一 ID 一次操作。新档案 version=1，replace 为旧 +1。

一个提案可同时变化多个档案；合并/拆分由 add 与 archive 组成，derived_from 保存关系。部分同意生成窄范围的新 ID 提案；不要批准完整原提案再挑着写。授权绑定原始字节与知识库状态，文件改动或库变化后须重新核对。

## 创作

session.json：schema_version、id、revision、status、request、composition、exceptions、prompt_versions、results、feedback_event_ids。composition 每项 profile_id、profile_version、dimension_ids、representative_ids、overrides、exploratory；候选探索还需 user_exploration_request。历史已用档案版本从 history 查询；不能无提示地换成最新版本。

prompt_versions 每项 version、text，可附已核实参数。旧版不覆写。session-complete 要求实际结果文件和真实确认，记录结果 path/sha256。文件后来缺失保留历史，不能伪造预览。

## 事务和兼容

多文件更新先保存 state/pending-transaction.json，包含每个目标的 before/after 原文及整体指纹。recover 先核对所有目标只能是 before 或 after，再完成同一更新。外部冲突停止恢复。锁不自动清理，须确认原进程已退出。

compatibility_rules 保存旧规则的 original 全文和原 ID/授权引用，保持原来的 lifetime/适用范围。旧 knowledge/preferences.json 不再是可写权威；旧文件原文归档到 state/legacy-v0.1.0。新旧库不同时写。迁移后档案集合仍为空，除非用户之后明确建档。
