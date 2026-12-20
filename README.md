# Chromium 主仓库快照

本项目为 Chromium Workbench 准备可离线恢复的 Git 裸仓库。固定版本为 Google 官方缓存 `1712628`，包含快照中的主仓库历史。V8、Skia 等独立仓库和编译工具链仍需另外同步。

## 发布到上海 ACR

目标仓库为 `registry.cn-shanghai.aliyuncs.com/uzxmx/chromium-workbench`。在 GitHub 的 Repository secrets 中配置 `ACR_USERNAME` 和 `ACR_PASSWORD`，使用具有目标仓库读写权限的 ACR 账号。

在 Actions 中选择 **Build Chromium source snapshot**，选择 main，输入 `1712628`，手动运行一次。没有 push、定时或 PR 触发器。两个工作流共享并发组，同一次运行的 Re-run 会跳过任务。重复点击 Run workflow 会创建新的运行。

一个 Job 按顺序读取 [官方缓存](https://storage.googleapis.com/storage/v1/b/chromium-git-cache/o?prefix=v2%2Fchromium.googlesource.com-chromium-src%2F1712628%2F)。每次最多处理一个 Pack 或一组元数据。脚本验证固定对象版本、大小、MD5、Pack 校验尾部及索引格式。清单只包含 7 个 Pack、对应的 idx 和 rev、HEAD 和 packed-refs，不导入上游配置。快照被上游清理后，缺失的源文件无法靠重新运行补回。

共 30 片，合计 15,624,709,477 字节。每片最多 512 MiB。前 28 片按 Pack 独立切分，最后两片按文件名排序合并元数据后切分。标签包含版本、序号和 SHA-256。第七个 Pack 的首片复用已验证的 `probe-50006676496`，请保留这个标签。所有分片就绪后才推送 `1712628-manifest`。完成前请勿启动全量恢复。

如果中断，需要手动发起新的运行。发布脚本会重新读取上游数据计算摘要，跳过已有标签的上传。它不会自动启动新的 Job。若上游已下架，但 ACR 发布已完成，本地恢复仍可进行。

## 在本地恢复

需要 Python 3.9+、Git 2.29+、Docker 和至少 40 GiB 可用空间，额外检出工作树还需要更多空间。先登录 ACR，在项目根目录执行以下命令。

```sh
docker login registry.cn-shanghai.aliyuncs.com
./scripts/restore-chromium.sh 1712628
```

默认并发数为 2，可用 `--jobs 1` 降低并发，或用 `--cache /absolute/path` 指定存放分片及裸仓库的目录。若 docker 是自定义包装命令，可设置 `DOCKER_BIN=/usr/local/bin/docker`。只提取镜像文件，不启动容器。

中断后执行同一条命令即可复用已校验的完整分片。脚本核对每片 SHA-256 和每个源文件的大小、MD5，然后确认 HEAD 指向 main 且能解析到提交。默认跳过全库扫描，恢复时加 `--fsck` 可在生成最终目录前运行 `git fsck --full --no-dangling`。已存在的目标仓库不会被覆盖。默认恢复位置和检查命令如下。

```sh
repo=.cache/1712628/chromium-src.git
git -C "$repo" log -1
# 已恢复的仓库可按需单独校验
# git -C "$repo" fsck --full --no-dangling
git -C "$repo" rev-parse --is-shallow-repository
git clone "$repo" src
git -C src remote set-url origin https://chromium.googlesource.com/chromium/src.git
```

## 离线自测

```sh
python3 scripts/snapshot.py plan 1712628
python3 scripts/test_snapshot.py
```

测试使用临时 Git 仓库和模拟的文件传输，验证损坏拦截、分片复用、跨文件拼接及提交一致性。测试不会访问 GitHub 或 ACR。

## Chromium ACR 分片验证

用于验证 Chromium Workbench 的构建依赖能否经上海 ACR 传输。工作流读取 Chromium 官方快照 `1712628` 中一个 Git Pack 的前 512 MiB，检查长度和文件头，记录 SHA-256，再把分片和校验文件打包为一个 scratch 镜像。该分片无法单独恢复仓库。

### 手动运行

1. 在 Settings → Secrets and variables → Actions 添加两个 Repository secrets。用 `ACR_USERNAME` 保存 ACR 登录用户名，用 `ACR_PASSWORD` 保存镜像仓库登录密码。请使用仅有目标仓库所需权限的账号。
2. 确认账号可以推送到 `registry.cn-shanghai.aliyuncs.com/uzxmx/chromium-workbench`。
3. 在 Actions → Chromium pack transfer check 选择 main，点击一次 Run workflow。查看日志中的下载时间、SHA-256、镜像摘要和推送时间。

工作流没有定时、push 或 PR 触发器。同一运行的 Re-run 会跳过验证。再次手动发起会创建新运行和新镜像标签。上游清理旧快照后需要先更新固定 URL 和 generation。

### 本地校验

登录上海 ACR 后执行以下命令，将参数替换为运行页面 URL 中的数字 ID 和日志中的分片 SHA-256。脚本只提取文件，不运行镜像。请在空目录中执行。

```sh
bash /path/to/check.sh RUN_ID SHA256
```

全量恢复会依赖已验证的 probe-50006676496 标签，请勿删除。
