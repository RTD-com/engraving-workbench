# 工作台维护

- 本项目持续维护到公开仓库 `RTD-com/engraving-workbench`。更新前从 `origin/main` 获取最新提交和版本标签，保留工作区内已有的用户改动。
- 在独立开发分支修改文件。推送该分支并提交 Pull Request，确认 `Windows regression` 成功后合并到 `main`。公开贡献者可按 [贡献指南](CONTRIBUTING.md) 通过 Fork 提交。
- 每次功能、修复或文档更新都运行相关测试，同步 README 中受影响的用法。需要编辑发布说明时，在 `CHANGELOG.md` 的 `[Unreleased]` 下补充。
- 提交使用 Conventional Commits。新增功能用 `feat:`，修复用 `fix:`，破坏性改动用带 `!` 的类型或 `BREAKING CHANGE`。主分支推送后检查 Actions 和 Releases，确认版本说明和产物完整。
- 公共仓库包含工作台源码、依赖声明、测试和自建示例。提交前检查暂存文件范围及应用配置、构建产物和客户工程的忽略规则。
