# 成功实例、三路对比与新题材验证 · 1.0.3

这三个能力在现有 AGENTS/Markdown 方案中实现，无需安装外部项目或训练模型。智能体负责看图、理解反馈和写提示词；本地工具负责检索、冻结上下文、校验引用、显示点击界面和保存真实反馈。不调用生图API，不保证平台效果。

## 日常创作：模块加少量成功实例

用户说“这次结果很满意”后，先把可访问的结果图 import 或放 inbox 后 scan，用 record 保存对应 sample_id 的真实 user_feedback。没有实际图、原提示词或明确成功反馈时，不进入成功实例库。普通参考图仍可走旧问卷，不必为了检索而冒充成功。

example-add 输入 JSON：

```json
{"id":"example-001","brief":"实际创作想法","domain":"实际题材","sample_id":"已有图片ID","prompt":"生成该图的实际完整提示词","success_statement":"用户明确满意的原话","evidence_ids":["对应同一图片的用户反馈ID"],"tags":["检索关键词"],"transferable":[{"module":"composition_space","text":"用户确认可迁移的具体视觉关系"}],"do_not_copy":["仅该图特有的角色动作或场景内容"]}
```

`python scripts/lab.py example-add --input <文件>`

`python scripts/lab.py example-search --query "本次想法" --modules composition_space color_relationships`

检索最多返回3个确认实例、匹配词和维度。中英文词项/维度匹配是透明的轻量检索，不是视觉向量相似度。反馈已被纠正或图片失效的实例不会继续被检索。当前用户约束优先，仅读相关模块与少量实例，保留原图/原提示词，用 transferable 指导视觉关系，用 do_not_copy 避免照搬场景。成功实例不会自动新增长期规则。

## 三路方法对比

只在用户要比较、调试或愿意评价时启动，不强制每次创作都输出三个版本。

1. 创建试验的 JSON：

```json
{"id":"compare-001","kind":"comparison","brief":"当前粗浅创作想法","target_domain":"本次题材","constraints":["用户当前要求","同一平台模型与参数，未知处如实标注"],"modules":["composition_space"],"example_ids":["example-001"]}
```

`python scripts/lab.py experiment-create --input <文件>` 冻结模块与实例。省略 example_ids 时自动检索。模块为空或没有相关成功实例时，说明缺什么、先正常创作或收集证据，不能伪造对比材料。

2. 智能体按返回的独立分支资料分别写提示词：modules 只用模块，examples 只用成功实例，hybrid 用二者。每分支都遵守相同主题、平台与用户约束，按需重设计动作/场景。不要把第一分支最终提示词当后两分支的必然底稿。默认在同一智能体顺序完成；不擅自创建外部任务或额外模型调用。共享聊天上下文可能泄漏资料，工具不能证明严格隔离，isolation_note 必须如实说明生成方式与复核过程。

3. 发布 JSON：

```json
{"isolation_note":"实际分别起草和检查的方法、存在的上下文限制","variants":[{"mode":"modules","prompt":"模块版完整提示词","module_uses":[{"module":"composition_space","rule_quote":"冻结模块原文","visual_decision":"本图具体安排","prompt_fragment":"提示词里实际片段"}]},{"mode":"examples","prompt":"实例版完整提示词","example_uses":[{"example_id":"example-001","transfer_quote":"实例transferable中的原文","visual_decision":"此次如何迁移","prompt_fragment":"提示词里实际片段"}]},{"mode":"hybrid","prompt":"结合版完整提示词","module_uses":[{"module":"composition_space","rule_quote":"冻结模块原文","visual_decision":"具体安排","prompt_fragment":"实际片段"}],"example_uses":[{"example_id":"example-001","transfer_quote":"可迁移原文","visual_decision":"具体安排","prompt_fragment":"实际片段"}]}]}
```

`python scripts/lab.py experiment-publish --id compare-001 --input <文件> --expect-revision 1`

发布后正文不可改写，改方案建新试验。工具检查分支来源与引用，不能检查语义泄漏或生成图片效果。

4. 运行 `python scripts/interactive.py --experiment compare-001`，打开输出 URL。三方案随机分配稳定的A/B/C编号，两两比较共3组。默认隐藏方法，可主动揭示；揭示时提交会记录该状态。页面隐藏是减少标签偏见，不是严格盲法：智能体对话可能透露方法，API和本地文件也不是保密边界。

5. 用户可选择左/右、差不多、都不喜欢、不确定、跳过及自由说明。保存后才落盘，修正关联原回答，刷新/重启继续。按提示词评与按结果图评分开。无双方真实图时不能选择结果图评价。

6. 用户自行出图后 import/scan。附图JSON：`{"variant_id":"hybrid","sample_id":"结果图片ID","generation_settings":"实际平台、模型、seed、尺寸等；未知字段注明未知"}`。

`python scripts/lab.py experiment-result --id compare-001 --input <文件> --expect-revision <最新版本>`

每分支可附新版本结果图，旧图和旧评价保留；图换后旧的图像评价不用于新图结论，提示词评价仍是提示词评价。尽量固定生成参数进行公平比较，不伪称参数受控。

7. `experiment-report --id compare-001` 给当前内容对应的胜出次数、其他选择和反馈证据ID，文字/图像分开；不给小样本统计显著性或自动权重。先看原话，再决定是否建议整理偏好。

## 新题材偏好验证

来源题材里喜欢某个特点，不自动推及所有题材。用户愿意试新题材时创建：

```json
{"id":"transfer-001","kind":"transfer","brief":"新的创作想法","target_domain":"新题材","constraints":["当前用户要求"],"hypotheses":[{"module":"composition_space","statement":"待验证的具体视觉关系","source_domain":"来源题材","evidence_ids":["真实用户反馈ID"]}]}
```

experiment-create 返回 baseline 和 transfer。baseline 只按当前需求常规写，transfer 另外应用候选关系。publish 格式同上，两个分支；transfer 加 hypothesis_uses，每项包含 statement（候选原文）、visual_decision、prompt_fragment。baseline 不包含偏好使用回执。

同一点击页面比较。两边差异尽量局限于待验证关系，不能用强弱悬殊的完成度制造结果。题材是否实质不同由智能体结合语义确认，脚本只排除完全相同标签，不能靠换同义词绕过。

验证不自动修改模块。即使用户选迁移版，也只能说明本次题材的有限支持；仍需复述证据和范围，展示具体 module-propose 内容，获得真实确认后 module-apply。都不喜欢/不确定不表示讨厌所有候选关系。

## 续答、CLI和数据

`experiment-view --id <ID>` 默认匿名，`--reveal` 显示方法。CLI答题用 experiment-answer，输入字段 pair_id、choice、target、fingerprint（view返回值）、raw_text、source、methods_revealed、reason、supersedes_event（view.latest_event_ids中的值或null），并传最新 --expect-revision。

state/examples 与 state/experiments 保存私人数据，备份包含，干净导出不包含。status/checkpoint 能恢复未完成试验。试验不是创作完成状态，旧 session-save/session-complete 仍用于完整创作任务。新功能共用旧锁、事务和修订机制。

## 设计参考与实现范围

- [Tailored-Visions](https://github.com/zzjchen/Tailored-Visions)：相关历史检索与个性化提示词改写。
- [ViPer](https://github.com/EPFL-VILAB/ViPer)：图片与用户正负评价提炼视觉偏好。
- [Letta MemFS](https://github.com/letta-ai/letta-docs-md/blob/main/concepts/memfs/index.md)：分层Markdown记忆与按需读取。
- [SynthesizeMe](https://github.com/SALT-NLP/SynthesizeMe)：成对选择形成偏好假设与验证。

这里按现有标准库架构实现相应流程，没有集成这些项目的模型权重、外部API、训练管线或研究效果声明。
