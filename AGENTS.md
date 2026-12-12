# 工作台维护

- 开始前阅读[产品目标与验收方法](docs/product-goal.md)。长期目标是独立实现与北京精雕 JDPaint 对齐的 Windows 软件，让桌面与 AI 操作同一工程。先对照 5.21。二维木雕是当前验证场景，单一样件通过不能代表对应通用命令已完成。
- 云端 AI 从最新 `origin/main` 核对产品目标和已合并修复，在开发分支按编号提交。长期分支若缺少本文档，先读 `git show origin/main:docs/product-goal.md`。每项说明对应原版任务、可复用的能力、桌面与 AI 入口、验收方法和已知差异。云端草稿留给本地逐项验收。
- 本地验收以 GitHub 已合并记录为准。开工前和合并后，刷新远端并让干净的正式工作副本 `main` 快进到 `origin/main`，核对提交、文件树和实际加载的源码路径。遇到用户改动或历史分叉，保留现场。候选在独立副本中从最新主线提取，只处理指定编号，保留主线修复。
- 本项目持续维护到公开仓库 `RTD-com/engraving-workbench`。更新前从 `origin/main` 获取最新提交和版本标签，保留工作区内已有的用户改动。
- 在独立开发分支修改文件。推送该分支并提交 Pull Request，确认 `Windows regression` 成功后合并到 `main`。公开贡献者可按 [贡献指南](CONTRIBUTING.md) 通过 Fork 提交。
- 每次功能、修复或文档更新都运行相关测试，同步 README 中受影响的用法。在同一 PR 的 `CHANGELOG.md` 的 `[Unreleased]` 下分列新增功能和修复，包含验收与审查期间的修复。随代码推送，合并后从 `origin/main` 回读核对。
- 提交使用 Conventional Commits。新增功能用 `feat:`，修复用 `fix:`，破坏性改动用带 `!` 的类型或 `BREAKING CHANGE`。主分支推送后检查 Actions 和 Releases，确认版本说明和产物完整。
- 公共仓库包含工作台源码、依赖声明、测试和自建示例。提交前检查暂存文件范围及应用配置、构建产物和客户工程的忽略规则。
