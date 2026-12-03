# GHCR 容器镜像与 Compose 更新

镜像地址：`ghcr.io/brucelau1987cn/wb2hub`。发布平台为 `linux/amd64`、`linux/arm64`，Docker 自动选择本机架构。镜像中的 TLS helper 从仓库 Go 源码交叉编译，发布前分别执行原生 amd64、QEMU arm64 的 helper 启动和空账号 HTTP smoke（禁用外网），不是只声明支持 ARM。

## 首次公开镜像：仓库所有者需操作一次

**GitHub 源码仓库公开，不等于 GHCR package 自动公开。** GitHub 官方文档说明，首次发布 package 的默认可见性是 private。发布工作流会用当前仓库的 `GITHUB_TOKEN` 登录 GHCR，不需要提供或保存用户 PAT；只有 publish job 获得 `packages: write`，测试 job 只有 `contents: read`。token 不作为 Docker build-arg、build secret 或运行时变量，不写入镜像；checkout 禁止持久化凭据，`.git`、真实 `.env`、账号及用量目录排除在 build context 外。

第一次成功发布后，仓库所有者打开 GitHub 个人主页 **Packages → wb2hub → Package settings → Danger Zone → Change visibility → Public**，按页面提示确认。仓库/org 的策略可能限制此操作；若已有同名 package，还需在 package 的 Actions access 中允许本仓库发布。此流程不依赖不可靠的“API 修改 package 可见性”，也不会自动改源码仓库可见性。

**设置 Public 后，再用没有 Docker 登录信息的临时配置验证匿名 pull：**

```bash
# 发布者先确认该版本已成功推送。此命令不启动容器。
PUBLIC_PULL_CONFIG="$(mktemp -d)"
DOCKER_CONFIG="$PUBLIC_PULL_CONFIG" docker pull ghcr.io/brucelau1987cn/wb2hub:0.3.3
rm -rf "$PUBLIC_PULL_CONFIG"
```

临时配置目录中不放任何凭据。首次仍为 private 时，未授权的匿名客户端可能看到 denied/unauthorized；这不等于源码或 CI 构建失败。必须真的匿名拉取成功后，才能对外宣称镜像公开可用。

## latest、固定版本与 digest

- 默认 Compose 使用 `ghcr.io/brucelau1987cn/wb2hub:${WB2HUB_TAG:-latest}`，没有 `build`，也没有阻止拉取的 `pull_policy: never`。
- `latest` 只代表稳定正式发布，不包括 draft/prerelease，不是 main 分支每次提交的开发快照。
- 在**已有** `.env` 中添加或修改 `WB2HUB_TAG=0.3.3` 可固定版本。不要把 `.env.example` 整体复制覆盖已有 `.env`，尤其不要覆盖 `API_KEY`。省略或置空 `WB2HUB_TAG` 使用 latest。
- Git tag 使用 `v0.3.3`，镜像版本 tag 使用 `0.3.3`（没有 v）。已有版本镜像 tag 会被工作流拒绝覆盖。容器 registry 管理员仍可手工改 tag；需要严格不可变部署时，使用发布摘要中的 `ghcr.io/brucelau1987cn/wb2hub@sha256:…`，在自己维护的 Compose `image` 中固定完整 digest，而不是将 digest 填进 `WB2HUB_TAG`。
- Actions 发布摘要记录 Git commit SHA、镜像 index digest 和是否推进 latest；OCI labels/index annotations 中也记录版本与 revision，并附带 BuildKit provenance/SBOM。可用 `docker buildx imagetools inspect ghcr.io/brucelau1987cn/wb2hub:0.3.3` 查看 manifest/digest。

## 已有 Compose 用户更新（保留账号与挂载）

在原部署目录操作，使用原来的项目名和 Compose 文件路径。仓库提供的 `compose.yml` 与 `docker-compose.yml` 内容相同，都是独立入口；只选择一个，不要叠加两个文件。

保留现有 `.env`、`API_KEY`、服务名 `wb2hub`、容器名 `wb2hub` 及三个原路径：

```text
./accounts:/app/accounts
./usage:/app/usage
./subbridge-data:/app/subbridge-data
```

不要移动、清空或重建账号目录，不要为了升级重新导入账号。端口仍只绑定 `127.0.0.1:${PORT:-7863}:7863`；已有反向代理/访问控制不需要随镜像发布改变。

如果以前自行挂载了 `dashboard.html:/app/dashboard.html` 或其他旧版源码覆盖，**仅移除 Compose 中对应的旧源码/UI 挂载条目**，否则宿主机旧 dashboard 会盖住新镜像里的页面。可以保留宿主机原文件作备份；这与账号挂载是两回事，绝不要删 `accounts`、`usage` 或 `subbridge-data`。其它自定义配置变更应先审阅。

```bash
docker compose -f docker-compose.yml config --quiet
docker compose -f docker-compose.yml pull
docker compose -f docker-compose.yml up -d
docker compose -f docker-compose.yml ps
curl --fail http://127.0.0.1:7863/health
```

`pull` 只下载镜像，不切换正在运行的容器；`up -d` 在镜像或服务配置变化时重建对应服务，镜像和配置都未变化时不会为了重复执行命令而重建。三个 bind mount 继续使用原数据。不要使用 `down -v`，不要通过删除数据来“解决”升级问题。发布工作流**不会** SSH 到服务器或自动部署；是否升级由运维人员执行上述命令决定。

如需回退，在原 `.env` 设为之前**已经成功发布**的固定镜像版本，再 `pull` / `up -d`；不能假定历史源码 tag 一定有对应镜像，也不能假定任何数据格式都支持无条件回退。

## 本地构建仍可用

`compose.build.yml` 是独立的本地构建入口，保留原来的 `build: .` 和 `image: wb2hub:local` 以及原挂载/端口/鉴权：

```bash
docker compose -f compose.build.yml config --quiet
docker compose -f compose.build.yml up -d --build
```

它与 pull 入口使用相同服务名/容器名，不能同时启动两套。要从一种方式切换到另一种，请在同一部署目录与项目名下有意执行对应入口，不要以为本地 build 会自动更新 GHCR 镜像。

## 维护者发布与失败恢复

1. 代码合入后创建严格 `vMAJOR.MINOR.PATCH` Git tag 并发布正式 GitHub Release；`release.published` 才触发镜像发布。push 到 main/tag、PR 或 draft/prerelease 不会发布镜像。
2. 工作流只允许 `brucelau1987cn/wb2hub`，检查 API 中该 Release 已发布且非 draft/prerelease；解析轻量/annotated tag 到真实完整 commit SHA。可复用 CI 的两个 job（完整维护回归、审计上游基线、空账号 smoke、Go 校验及双架构编译）都 checkout 该 SHA。发布再次验证 SHA，构建的不是默认分支快照。
3. 两个架构构建并 smoke，运行时 `running_version()` 与 HTTP Server header 必须等于 Release 版本，然后才进行 registry 检查及推送。保留全部 CI 断网、权限裁剪、日志 artifact 门禁。
4. `workflow_dispatch` 只有一个 `tag` 输入，可补发**已经存在的正式 Release**；没有任意 source_ref/image 输入。一般在 Actions 选择主分支上的 Publish container images，输入例如 `v0.3.3`。目标源码必须能通过当前 CI（包括 Compose 入口与版本校验）；过旧、未含这些文件的版本不能假定可补发。
5. 请求 token scope 为固定 package 的 pull/push，manifest 只有 HTTP 404 被视为不存在；401/403/429/5xx 直接失败。版本 tag 已存在则失败，不静默覆盖，即使上次 run 只部分完成，也先人工检查其 digest/commit 再决定后续操作，不建议删除重发。
6. 所有发布共享一个串行 concurrency group，且不会取消正在进行的发布；latest 按已发布正式 Release 的最高 semver，以及 registry 已有 latest annotation 双重比较。补发旧版本不会倒退 latest；未知/缺失的旧 latest 版本 annotation 会失败关闭而非猜测。
7. 版本 push 后读取 registry manifest，对照 build 返回的 digest、双架构和 version/revision，再按策略让 latest 指向同一个 digest，并读取验证。查看 Actions 摘要及 `container-publish-evidence` artifact。若版本已发布但 latest 更新失败，版本 tag 不会被重写，先定位错误并人工审阅；不要盲目反复 rerun。
8. 初次 package 发布后按本文前节手动设 Public、实测匿名 pull。Actions 的认证 push 成功不代表匿名 pull 已成功。

官方参考：
- [GitHub Container registry：认证、默认可见性与权限](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry)
- [GitHub 修改 package 可见性](https://docs.github.com/en/packages/learn-github-packages/configuring-a-packages-access-control-and-visibility)
- [Docker GitHub Actions 多平台构建](https://docs.docker.com/build/ci/github-actions/multi-platform-image/)
