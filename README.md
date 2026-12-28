# homecenter

个人任务 orchestrator：把待办收集进 OmniFocus，每天早上生成一页 Craft 简报，并在两边同步勾选状态。

- [产品需求](docs/PRD.md)
- [架构](docs/ARCHITECTURE.md)
- [交接说明](docs/HANDOFF.md)：接手开发先读这一页

做两件事：一件事分发到多个 app，以及让各处的同一件事保持同步。

目前有：分发（命令行入口）、同步心跳（完成状态）、OmniFocus 和 Craft 两个适配器、每日简报。还没有：Telegram 等入口、定时运行和部署。运行方法见架构文档末尾。
