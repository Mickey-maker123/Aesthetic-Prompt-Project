# Aesthetic Prompt Lab · 1.0.4

把个人审美维护为Markdown模块，根据简单创作想法生成提示词。无需skill、LoRA、GPU或付费API，Python3.10+，标准库。

将整个文件夹导入智能体，发送：**你好我的审美助手，准备好开始我们的创作之旅了吗**。也可直接说创作想法。

- AGENTS.md：入口、交互和模块路由。
- preferences/：八个按需读取的偏好模块，初始为空。
- samples/inbox/：图片及可选同名.prompt.txt，日期序号命名即可。
- knowledge/、state/、sessions/：证据、档案、问卷进度、更新授权和创作历史。

可点击工作台：`python scripts/interactive.py`，打开输出URL；逐图问卷加 `--id <问卷ID>`。问卷先由助手实际看图后创建。已提交内容持久保存，Ctrl+C停止服务。

自检：`python scripts/lab.py validate --clean`；使用过的私人实例改用 `validate`。

详见 [升级迁移](docs/upgrade-1.0.2.md)、[偏好维护](docs/preferences.md)、[创作流程](docs/creation.md)、[基础命令](docs/commands.md)。旧文档涉及skill的入口由当前AGENTS.md取代。原CLI功能保留。

可以维护私有Git仓库，默认不自动上传或推送。干净导出不含私人图片、偏好和记录，私人备份会包含这些内容。


1.0.3 新增：成功实例检索、三路方法对比、可点击成对反馈、新题材验证。可以直接告诉助手“比较仅模块、仅实例、结合二者三种方法”，或“验证这个偏好是否适合新题材”。反馈不会自动改写长期偏好。

详见 [新功能流程](docs/creative-experiments.md) 与 [1.0.3升级方法](docs/upgrade-1.0.3.md)。旧1.0.2已确认的Markdown模块可独立迁移保留。

新版支持从日常创作的选版、修改、认可和保留点积累证据。快速开始：解压后在智能体打开项目文件夹，说出创作想法；有新参考图时放入 samples/inbox。详见 [v1.0.4 使用与迁移](docs/creation-feedback.md)。采用 [MIT 许可证](LICENSE)。
