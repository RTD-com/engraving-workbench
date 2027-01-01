# 参与 森鑫墨琢 SenxinCraft 开发

任何 GitHub 用户都可以从公开仓库 Fork 并提交 Pull Request。受邀的写权限协作者也可以把开发分支推送到同一仓库。

## 在分支上修改

外部贡献者先 Fork 仓库，再从上游的 `main` 创建自己的开发分支。将示例中的 `YOUR-LOGIN` 换成你的 GitHub 用户名。

```powershell
git clone https://github.com/YOUR-LOGIN/engraving-workbench.git
Set-Location engraving-workbench
git remote add upstream https://github.com/RTD-com/engraving-workbench.git
git fetch upstream
git switch -c feat/my-change upstream/main
```

同仓库协作者从 `origin/main` 建分支。根据改动选用 `feat/`、`fix/` 或 `docs/` 等易于辨认的名称。

## 提交与合并

1. 按[主线回归门槛](docs/acceptance-regression-gates.md)为新功能列出适用的用例和不适用的理由，运行 [README](README.md#测试与版本维护) 中的 Windows 测试，更新与改动相关的说明。
2. 提交并推送开发分支，然后创建目标为 `RTD-com/engraving-workbench:main` 的 Pull Request。
3. 按模板写明改动、验证方式和对现有行为的影响。合并前核对 `Windows regression` 已通过，有同伴参与时请对方审阅。
4. 合并后只运行 Windows 回归；准备发布时，再从 Actions 手动运行 `main` 的 `Windows tests and release`。手动运行通过测试后，才根据提交类型更新版本并发布 Release。使用压缩合并时，PR 标题可用作合并提交的说明。`feat:` 提升次版本，`fix:`、`docs:` 等提升修订版本，带 `!` 或 `BREAKING CHANGE` 的变更提升主版本。

`main` 禁止强制推送和删除。仅手动触发的发布流程会在 Windows 回归通过后提交版本与变更日志。

## 协作者和维护权限

仓库所有者可以邀请多名写权限协作者。受邀且接受邀请的账号可推送开发分支并参与合并。个人仓库的设置由所有者管理。需要分配独立的 `Maintain` 或 `Admin` 角色时，可由 GitHub 组织承接仓库。[个人仓库权限](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/repository-access-and-collaboration/permission-levels-for-a-personal-account-repository) · [组织仓库角色](https://docs.github.com/en/organizations/managing-user-access-to-your-organizations-repositories/managing-repository-roles/repository-roles-for-an-organization)
