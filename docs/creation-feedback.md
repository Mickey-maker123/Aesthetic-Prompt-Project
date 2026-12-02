# v1.0.4 创作对话反馈

先用 session-save 保存作品和完整提示词版本。将以下合成示例按真实对话填写到项目外的 JSON 文件，运行 `python scripts/lab.py record --input feedback.json`。task_id 和 prompt_version 必须已存在；作品有已登记结果图时，用 sample_ids 指向实际图片。

```json
{"kind":"user_feedback","creative_action":"selected","task_id":"poster-demo","prompt_version":2,"text":"留第二版","reason":null,"source":"用户对话","sample_ids":[]}
```

selected 记录选定，change_requested 记录想改什么，accepted 记录认可修改后的版本，retain 记录想带到下次的具体特点。可用 follows_event 关联同一作品上一条反馈。成功保存后，作品历史与证据同时更新。对跨作品的解释，在 transfer 的 hypotheses 中列出各自 evidence_ids、来源题材、待验证原则及目标领域。确认本次探索范围后再生成，长期采用须另行审阅完整 Markdown 提案。

从旧实例升级时，在新版运行 `python scripts/lab.py migrate --source ../old-instance --dry-run`，检查后加独立目标 `--destination ../my-upgraded-instance` 并去掉 `--dry-run`。支持 v1.0.3 和已有旧版本。
