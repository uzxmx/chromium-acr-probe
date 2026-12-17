# Chromium ACR 分片验证

用于验证 Chromium Workbench 的构建依赖能否经上海 ACR 传输。工作流读取 Chromium 官方快照 `1712628` 中一个 Git Pack 的前 512 MiB，检查长度和文件头，记录 SHA-256，再把分片和校验文件打包为一个 scratch 镜像。该分片无法单独恢复仓库。

## 手动运行

1. 在 Settings → Secrets and variables → Actions 添加两个 Repository secrets。用 `ACR_USERNAME` 保存 ACR 登录用户名，用 `ACR_PASSWORD` 保存镜像仓库登录密码。请使用仅有目标仓库所需权限的账号。
2. 确认账号可以推送到 `registry.cn-shanghai.aliyuncs.com/uzxmx/chromium-workbench`。
3. 在 Actions → Chromium pack transfer check 选择 main，点击一次 Run workflow。查看日志中的下载时间、SHA-256、镜像摘要和推送时间。

工作流没有定时、push 或 PR 触发器。同一运行的 Re-run 会跳过验证。再次手动发起会创建新运行和新镜像标签。上游清理旧快照后需要先更新固定 URL 和 generation。

## 本地校验

登录上海 ACR 后执行以下命令，将参数替换为运行页面 URL 中的数字 ID 和日志中的分片 SHA-256。脚本只提取文件，不运行镜像。请在空目录中执行。

```sh
bash /path/to/check.sh RUN_ID SHA256
```

验证完成后可以删除临时 Secrets 和 ACR 中的 `probe-RUN_ID` 标签。
