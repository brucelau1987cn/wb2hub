# wb2hub

WorkBuddy 多账号网关的**私有独立维护版**，基于原 workbuddy2api-hub v2.1.1 运行源码恢复。支持原有 OpenAI 兼容接口、账号管理面板与任务调度。

不是原项目官方分支，不保有原 Git 历史。来源与许可见 [NOTICE.md](NOTICE.md)。默认镜像从源码构建 Go TLS helper；Linux amd64 为运行验收平台，Linux arm64 纳入交叉编译检查，未做 ARM 真机验收前不宣称完整运行支持。模型服务和福利由上游提供，部署网关不代表拥有或替代上游服务。使用前核对平台条款和账号风险。

## 许可边界

原有代码沿用各自许可；Buddy Switch 来源适配部分为 **PolyForm Noncommercial 1.0.0**，并非 MIT。本私有维护版按个人非商业用途维护，不应把整包视为可商用的 MIT 分发物。版权、固定来源和完整第三方许可见 [NOTICE.md](NOTICE.md) 与 [licenses/buddy-switch/LICENSE](licenses/buddy-switch/LICENSE)。

## Docker Compose 部署（推荐）

默认使用预构建镜像 `ghcr.io/brucelau1987cn/wb2hub:latest`，无需安装 Git、Go 或本地编译。镜像发布完成且包设为 Public 后，可匿名拉取；仓库公开不代表 GHCR 包自动公开。

新装时在空目录下载两份配置，**不要覆盖已有部署的 Compose 或 `.env`**：

```bash
curl -fLO https://raw.githubusercontent.com/brucelau1987cn/wb2hub/main/compose.yml
curl -fLo .env https://raw.githubusercontent.com/brucelau1987cn/wb2hub/main/.env.example
# 编辑 .env，设置独立且足够强的 API_KEY。
docker compose pull
docker compose up -d
docker compose ps
```

默认仅绑定 loopback。浏览器通过本机 `http://127.0.0.1:7863/` 或安全隧道访问，模型 base URL 为 `http://127.0.0.1:7863/v1`。首次使用立即设置强面板密码；API Key 与面板密码是不同访问控制。远程使用先配置 HTTPS 与访问控制，不直接暴露管理面板。

### 更新与固定版本

```bash
# 先备份，确认没有正在处理的重要请求；up 会在镜像变化时重建容器。
docker compose pull
docker compose up -d
docker compose ps
```

默认 `latest` 跟随正式稳定版；需要固定版本时，在 `.env` 设置 `WB2HUB_TAG=0.3.3`，再执行上述命令。固定版本不会自行跳到下一版，需要手动修改该值。**拉取成功不会自动重启，仍需执行 up；不要使用 `down -v`。**

两个默认入口 [`compose.yml`](compose.yml) 与 [`docker-compose.yml`](docker-compose.yml) 内容相同，都使用本维护版 GHCR 镜像。已有实例应仅按自身配置调整镜像字段、移除阻止拉取的 `pull_policy: never`，保留原容器名、端口、凭据及挂载；不要拿新装模板整体覆盖。旧 `dashboard.html` 覆盖挂载会挡住镜像内新版页面，确认无自定义修改后应备份并移除该覆盖。

账号、用量与 subbridge 数据分别保存在 `accounts/`、`usage/`、`subbridge-data/`；现有命名卷用户继续保留原卷。**不要提交这些目录、`.env`、备份或日志。** 发布镜像不携带真实账号，也不自动部署或启用 Watchtower。

完整说明、首次 GHCR 可见性设置与回滚见 [容器镜像说明](docs/CONTAINER-IMAGES.md)。

### 源码包与本地构建

[正式下载页](https://github.com/brucelau1987cn/wb2hub/releases/latest) 继续提供 `wb2hub-vX.Y.Z-source.tar.gz` 和 `SHA256SUMS`。源码包并非 Windows 安装器或离线镜像；可以用默认 Compose 拉镜像，或用独立 [`compose.build.yml`](compose.build.yml) 从本地源码构建：

```bash
git clone https://github.com/brucelau1987cn/wb2hub.git
cd wb2hub
cp .env.example .env
# 编辑 .env 后，明确选择源码构建入口：
docker compose -f compose.build.yml up -d --build
```

以下版本的模型路由变化也适用于后续镜像。

## v0.3.2 模型路由升级注意

- 国际版 `deepseek-v4.1-flash` 与 `deepseek-v4.1-flash-sg` 是不同出站目标，不再自动互换。原账号禁用名单不会被清空；若之前只禁用了 `-sg`，升级后无后缀版本不再受该条禁用影响，请按自己的意图核对两个模型。
- 仅验证通过且处于有效期内的官方免费活动可覆盖旧内置收费倍率；列表展示活动截止时间。到期后撤销活动免费标记，不保证官方持续免费，也不将元数据等同于真实账单零扣费。
- 已有 Docker 实例请保留原 Compose、`.env`、账号、用量和其他挂载；如果覆盖挂载了旧 `dashboard.html`，升级时同步新版页面，否则新后端会被旧 UI 遮蔽。
- 本次发布不自动更新或重启现有实例，不承诺面板一键更新。仍按下文流程备份、构建、受控切换并验证。

## 维护与发布流程

1. 在仓库改源码与测试，不得带入生产数据；CI 验证测试、构建与空账号启动。
2. 合并审查通过的提交并发布正式 Release 后，由镜像工作流构建发布对应版本；成功前不要假定镜像已可拉取。包首次发布后需设置 Public 并验证匿名 pull。
3. 已使用镜像的实例备份后执行 `docker compose pull`、`docker compose up -d`；源码构建用户明确使用 `compose.build.yml`。
4. 检查 `/health`、原有账号数量和有限真实请求。不默认自动部署、不承诺面板一键升级，不把 GitHub token 放进应用容器。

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
