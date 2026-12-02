# 1.0.2 升级说明

实际基线目录版本0.1.1；本次沿用户要求发行1.0.2，数据契约仍为2。

新增无需 skill 的 AGENTS 入口、八个按需读取的 Markdown 模块、证据与内容指纹绑定更新、提示词使用回执、真实可点击工作台和 schema-2 独立迁移。保留原 CLI、图片导入、观察问卷、档案候选、代表图、审批、恢复、结果确认、备份及旧版迁移。questionnaire-render 保留为只读预览。

Python3.10+，标准库，无GPU、ComfyUI或API依赖。导入项目后发送固定问候，原生提问工具优先。无原生工具时运行 `python scripts/interactive.py`，打开终端URL。服务仅本机，Ctrl+C停止，重启使用新URL。URL含本次随机令牌。

图片放 samples/inbox，可按日期序号命名，可配同名.prompt.txt，告诉助手新增了图片。助手看图并建问卷后运行 `python scripts/interactive.py --id <问卷ID>`。逐图多选/补充并保存，看到成功提示才已落盘。未提交输入不算已保存。暂停可续答，结束不是完成创作。浏览器支持PNG/JPEG/WebP/GIF，其他格式可先转换。

## 迁移旧实例

在新项目根目录：

```
python scripts/lab.py migrate --source "C:/旧实例" --dry-run
python scripts/lab.py migrate --source "C:/旧实例" --destination "C:/审美助手-我的数据-1.0.2"
```

支持0.1.0，以及数据契约为2的0.1.1/1.0.1。目标必须独立且未占用；源只读。后两者原样保留图片、提示词、问卷、证据、档案、授权、设置和创作历史，摘要重建，Markdown模块为空，待整理后确认启用。相同源再次迁移同目标返回已迁移，源已变拒绝覆盖。Git历史和缓存不复制，旧仓库保留。建议先backup。

源图片或提示词变化后先在旧实例scan并确认；源有写锁/事务/结构错误停止迁移。迁移不重新授权旧提案。

模块是私人运行数据，不列静态分发清单。export-clean 重新生成空模块；backup 含私人图片、偏好及历史，请保存私有位置。可用私有Git仓库，默认不自动commit/push。

原docs中的技能入口被当前AGENTS.md及creation/preferences文档取代，其余数据接口继续兼容。脚本测试证明一致性，审美效果仍需真实出图验证。
