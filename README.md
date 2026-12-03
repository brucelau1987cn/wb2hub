# wb2hub

WorkBuddy 多账号网关的**私有独立维护版**，基于原 workbuddy2api-hub v2.1.1 运行源码恢复。支持原有 OpenAI 兼容接口、账号管理面板与任务调度。

不是原项目官方分支，不保有原 Git 历史。来源与许可见 [NOTICE.md](NOTICE.md)。默认镜像从源码构建 Go TLS helper；Linux amd64 为运行验收平台，Linux arm64 纳入交叉编译检查，未做 ARM 真机验收前不宣称完整运行支持。模型服务和福利由上游提供，部署网关不代表拥有或替代上游服务。使用前核对平台条款和账号风险。

## 许可边界

原有代码沿用各自许可；Buddy Switch 来源适配部分为 **PolyForm Noncommercial 1.0.0**，并非 MIT。本私有维护版按个人非商业用途维护，不应把整包视为可商用的 MIT 分发物。版权、固定来源和完整第三方许可见 [NOTICE.md](NOTICE.md) 与 [licenses/buddy-switch/LICENSE](licenses/buddy-switch/LICENSE)。

## 本地部署

```bash
gh repo clone brucelau1987cn/wb2hub
cd wb2hub
cp .env.example .env
# 编辑 .env，设置独立且足够强的 API_KEY。
docker compose up -d --build
```

### 下载正式版安装（无需 Git）

打开 [最新正式版下载页](https://github.com/brucelau1987cn/wb2hub/releases/latest)，选择 `wb2hub-vX.Y.Z-source.tar.gz` 和同版 `SHA256SUMS`。这是 **Docker 源码构建包**，不是 Windows 安装器或预构建镜像；需要 Docker Engine、Compose v2 及构建时联网。

以下固定为 v0.3.2，新装时在一个全新的目录执行；不要解压覆盖已有账号目录：

```bash
curl -fLO https://github.com/brucelau1987cn/wb2hub/releases/download/v0.3.2/wb2hub-v0.3.2-source.tar.gz
curl -fLO https://github.com/brucelau1987cn/wb2hub/releases/download/v0.3.2/SHA256SUMS
sha256sum -c SHA256SUMS
tar -xzf wb2hub-v0.3.2-source.tar.gz
cd wb2hub-v0.3.2
cp .env.example .env
# 编辑 .env，设置独立且足够强的 API_KEY，再启动：
docker compose up -d --build
docker compose ps
```

以后下载最新正式版请使用上面的 `/releases/latest` 页面；不要使用旧版本详情页或旧附件链接。仓库默认分支代码可能领先 Release，只有正式发布后下载包才会更新。应用面板的版本检查不等于自动部署，已有实例升级仍需备份、保留自己的端口/凭据/挂载并受控切换。

### Compose 文件入口

仓库同时提供 [`compose.yml`](compose.yml) 和 [`docker-compose.yml`](docker-compose.yml)，内容保持一致，CI 自动检查两者一致性及 Compose 配置有效性。`docker compose` 默认优先读取 `compose.yml`；喜欢上游文件名时可明确使用：

```bash
# 先按上文复制 .env.example 为 .env，并填写 API_KEY
docker compose -f docker-compose.yml up -d --build
docker compose -f docker-compose.yml ps
docker compose -f docker-compose.yml logs --tail=100
```

两种入口都**从本仓库源码构建维护版**，不是拉取上游原版镜像；账号、用量与 subbridge 数据均保存在当前项目目录。源码更新后重新执行 `up -d --build`，不要用上游的 `docker compose pull` 代替构建，也不启用 Watchtower 自动覆盖维护版。

**这两份是新部署模板，不是已有生产目录的替换文件。** 已有实例应保留原容器名、端口、数据路径和凭据，备份并核对差异后再升级；不要在现有生产容器旁直接启动第二份。只复制 YAML 文件不能构建镜像，需要完整仓库和 `.env`。

默认仅绑定 loopback。浏览器通过本机 `http://127.0.0.1:7863/` 或安全隧道访问，模型 base URL 为 `http://127.0.0.1:7863/v1`。首次使用立即设置强面板密码；API key 与面板密码是不同的访问控制，不把 key 放进分享链接。需要远程使用时先配置 HTTPS 和访问控制，不直接暴露管理面板。

账号通过面板添加，持久数据保存在 `accounts/`、`usage/`、`subbridge-data/`，均已忽略。**不要把这些目录、.env、备份或日志提交到 GitHub。**

## v0.3.2 模型路由升级注意

- 国际版 `deepseek-v4.1-flash` 与 `deepseek-v4.1-flash-sg` 是不同出站目标，不再自动互换。原账号禁用名单不会被清空；若之前只禁用了 `-sg`，升级后无后缀版本不再受该条禁用影响，请按自己的意图核对两个模型。
- 仅验证通过且处于有效期内的官方免费活动可覆盖旧内置收费倍率；列表展示活动截止时间。到期后撤销活动免费标记，不保证官方持续免费，也不将元数据等同于真实账单零扣费。
- 已有 Docker 实例请保留原 Compose、`.env`、账号、用量和其他挂载；如果覆盖挂载了旧 `dashboard.html`，升级时同步新版页面，否则新后端会被旧 UI 遮蔽。
- 本次发布不自动更新或重启现有实例，不承诺面板一键更新。仍按下文流程备份、构建、受控切换并验证。

## 自己更新的流程

1. 在此仓库改源码和对应测试；不得把生产数据复制进仓库。
2. 提交/推送后，Actions 执行无外网、无真实账号的维护版回归和已审查上游测试，构建 Linux amd64 镜像并做空账号健康检查；另执行 Go 检查及 amd64/arm64 helper 交叉编译。
3. 检查 CI 成功，给修改打版本标签/写 Release；发布说明不得包含凭据或真实部署地址。
4. 备份生产账号与用量，检查本地差异，再 `git pull --ff-only`、`docker compose build --pull`、`docker compose up -d`。
5. 验证 `/health`、原有账号数量及一条真实请求。只改 API 端口不等于实例隔离，测试实例不要挂生产数据。

**不默认自动更新生产，不照搬原仓库的不可用更新地址。** `WB_UPDATE_REPO` 指向本仓库仅用于版本检查；私有 Release 没有配置认证时面板可能显示无法查询。当前推荐上述 Git + Compose 流程，不承诺面板一键升级；不要把高权限 GitHub token 随意放进容器。

## 测试

```bash
# 每一步测试都在无账号容器中运行，不挂生产目录。
docker build -t wb2hub:ci .
docker build -f Dockerfile.tests -t wb2hub:tests .
mkdir -p test-results/tmp test-results/upstream
# 与 CI 一致：仅放宽这两个无账号临时输出目录，供丢弃 capabilities 的 root 容器写入。
# 仅用于独立临时测试环境，不要对项目、账号或其他宿主目录 chmod。
chmod 0777 test-results/tmp test-results/upstream
docker run --rm --network none --cap-drop ALL --security-opt no-new-privileges -v "$PWD/test-results:/results" wb2hub:tests python -m unittest discover -s tests -v
docker run --rm --network none --cap-drop ALL --security-opt no-new-privileges -v "$PWD/test-results:/results" wb2hub:tests python scripts/run_upstream_tests.py --logs /results/upstream
```

完整上游测试已归档，但默认仅运行审查过的安全基线，不声称上游全部套件已通过。测试范围、保留的旧行为冲突以及两条测试入口见 [docs/UPSTREAM-TESTS.md](docs/UPSTREAM-TESTS.md)。

国际版保底仅针对精确的 code10034 缺少上游密钥错误或证书校验错误，并遵守原保底开关。先查官方当日热力图；已亮不重复上报，未亮则上报后核验。普通401/403仍视为失败。

**连登点亮、网页会话完成、奖励积分到账分别判断。** 保底不制造上游 API key，也不保证奖励到账。定时任务会在新实例启动时补跑；测试时必须用空目录或明确授权的隔离账号。
