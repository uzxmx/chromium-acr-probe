# Chromium 主仓库快照

本项目为 Chromium Workbench 准备可离线恢复的 Git 裸仓库。固定版本为 Google 官方缓存 `1712628`，包含快照中的主仓库历史。V8、Skia 等独立仓库和编译工具链仍需另外同步。

## 发布到上海 ACR

目标仓库为 `registry.cn-shanghai.aliyuncs.com/uzxmx/chromium-workbench`。在 GitHub 的 Repository secrets 中配置 `ACR_USERNAME` 和 `ACR_PASSWORD`，使用具有目标仓库读写权限的 ACR 账号。

在 Actions 中选择 **Build Chromium source snapshot**，选择 main，输入 `1712628`，手动运行一次。没有 push、定时或 PR 触发器。所有工作流共享并发组，同一次运行的 Re-run 会跳过任务。重复点击 Run workflow 会创建新的运行。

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

## Linux x64 Stable 依赖镜像

[依赖清单](linux-x64-159.0.8154.112.json) 对应 Chromium `159.0.8154.112` 的 [DEPS](https://chromium.googlesource.com/chromium/src/+/320e043c27115e490236803d38a3bac84239eff5/DEPS)。范围为 8 个工具链和运行环境文件、10 个独立源码仓库。清单描述计划镜像的对象，实际发布状态以 ACR 为准。它不涵盖全部递归依赖、CIPD、hooks 或系统软件包。

在 Actions 中选择 **Mirror large Chromium dependencies**，分支选 main，输入 `159.0.8154.112` 手动运行一次。单个 Job 依次处理候选项，不会在 push 或定时任务中运行。已有 ACR 标签会跳过。某项失败时继续处理下一项，最后汇报失败，不自动重试。

只为至少 100 MiB 的单个压缩文件或 Git 浅仓库包新增镜像。已知大小的 GCS 文件在下载前筛选。Git 上游未提供指定提交的浅仓库大小，因此先在 runner 上拉取候选仓库并打包，低于门槛时打印 `Direct download` 并跳过上传。其余依赖留给 Ubuntu 在同步时从上游直接下载。此前已发布的小包保留，不再补做。

在 Ubuntu 登录上海 ACR 后，从本目录按已发布的名称恢复。例如下列命令会校验 Rust 工具链文件。

```sh
python3 -B scripts/dependencies.py --help
python3 -B scripts/dependencies.py restore rust --cache ../.chromium/dependency-cache
python3 -B scripts/test_dependencies.py
```

GCS 原始文件保存在缓存目录的 `<SHA-256>` 路径，对应标签 `gcs-<SHA-256>`。恢复时按 DEPS 核对长度和 SHA-256。Git 只拉取固定提交的深度 1 历史，按最多 512 MiB 分片，使用 `pack-<SHA-256>` 标签。所有分片就绪后发布 `git-<名称>-<提交>` 清单。恢复时检查分片并建立同名浅检出，保留上游 origin。

恢复命令只填充独立缓存，不改动 Chromium 工作树。清单的 path 字段相对于 src。工具链仍需按上游要求解包，构建前还要处理其他依赖并运行 hooks。

## Linux x64 默认配置全量依赖快照

在 Actions 中手动选择 **Full Chromium Linux x64 dependency snapshot**，使用 main 并输入 `159.0.8154.112`。只运行一个 Job，gclient 并发为 2，hooks 和上传串行。主源码固定在 `320e043c27115e490236803d38a3bac84239eff5`，depot_tools 使用同一版 DEPS 指定的提交。使用默认 Linux x64 配置，包含递归同步、CIPD、GCS、hooks 在工作区内生成的文件和已初始化的 depot_tools。Ubuntu 系统包、其他平台、用户主目录下的临时缓存和编译产物不在快照内。保持 ACR 私有并遵守上游组件的许可条件。

运行器先验证 GN 生成，再登录 ACR。脚本复用已有的 V8、Dawn、DevTools Frontend 和 Catapult 清单，保留它们的嵌套依赖。其余文件按相对路径打包，排除主仓库 Git 数据和未改变的已跟踪文件。gzip 数据流按最多 512 MiB 分片，逐片上传。所有分片成功后才发布 `full-320e043c2711-linux-x64-<清单 SHA256>`。保留清单及其引用的镜像。不要将部分上传视作可恢复快照。

在 Ubuntu 登录 ACR 后，从可信的成功运行日志取得 `Manifest SHA256`，在本目录执行以下命令。源码路径必须是已包含上述提交的本地 Chromium Git 仓库。目标为全新目录，建议和源码放在同一文件系统。

```bash
python3 -Bu scripts/full.py restore ../.chromium/linux-159 \
  --source ../.chromium/checkout/src --sha256 "$MANIFEST_SHA256"
```

下载中断后重复同一命令会复用 `../.chromium/full-cache` 中已校验的分片。恢复会创建独立检出并运行 GN。若仅最后的 GN 检查失败，修复环境后执行 `python3 -Bu scripts/full.py check ../.chromium/linux-159`。验证通过后可在父项目根目录设置 `export CHROMIUM_WORK_DIR="$PWD/.chromium/linux-159"` 使用构建脚本。完整编译仍需系统依赖和额外磁盘空间。

## macOS arm64 默认配置全量依赖快照

在 Actions 中手动选择 **Full Chromium macOS arm64 dependency snapshot**（`full-mac.yml`），使用 main 并输入 `159.0.8154.112`。工作流在 `macos-15` Apple Silicon runner 上运行，使用 `gtar` 打包并通过 `crane`（`OCI_BACKEND=crane`）直接推送标准单层 OCI 镜像到上海 ACR，无需 Docker Daemon。同样复用已有的 V8、Dawn、DevTools Frontend 和 Catapult 仓库镜像，发布标签为 `full-320e043c2711-mac-arm64-<清单 SHA256>`。若 runner 上的 Xcode SDK 低于目标要求，可在手动触发时勾选 `skip_gn` 先发布依赖快照，待本机满足 Xcode 后再执行校验。

在 Apple Silicon Mac 登录上海 ACR 后（可使用 `docker login` 或 `crane auth login`），从可信的成功运行日志取得 `Manifest SHA256`，在本目录执行以下命令：

```bash
# 使用 Docker 恢复（默认）
python3 -Bu scripts/full.py restore ../.chromium/mac-159 \
  --platform mac-arm64 --source ../.chromium/checkout/src --sha256 "$MANIFEST_SHA256"

# 若本机未安装 Docker，也可使用 crane 恢复
OCI_BACKEND=crane python3 -Bu scripts/full.py restore ../.chromium/mac-159 \
  --platform mac-arm64 --source ../.chromium/checkout/src --sha256 "$MANIFEST_SHA256"
```

若本机 Xcode 尚未升级，可在 `restore` 末尾追加 `--skip-gn` 先完成恢复，升级 Xcode 后再运行 `python3 -Bu scripts/full.py check ../.chromium/mac-159 --platform mac-arm64`。
