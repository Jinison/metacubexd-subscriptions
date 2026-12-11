# 本地订阅管理扩展

这是 [Jinison/metacubexd-subscriptions](https://github.com/Jinison/metacubexd-subscriptions)
对 [MetaCubeX/metacubexd](https://github.com/MetaCubeX/metacubexd) 的社区扩展，
不是官方发行版。保留上游 MIT 许可证及版权声明，扩展代码也按 MIT 发布。

## 解决什么问题

在独立运行 Mihomo、仅使用静态 MetaCubeXD 面板的情况下，直接在面板内：

- 查看订阅源、节点数量、更新时间和脱敏后的地址。
- 添加 HTTP(S) 订阅源，同时为兼容策略组增加 `use` 引用。
- 删除订阅源及引用，保留原有静态节点、规则和其他配置项。
- 手动刷新订阅源，调用 Mihomo 已有的 provider 更新接口。
- 保存前通过 `mihomo -t` 校验；备份后原子替换配置并请求内核重载。

网页端入口为 **Subscriptions / 订阅管理**，不再打开第二个管理网页。
但浏览器不能安全地直接写本地文件，因此仍需要轻量本地 Python API。
它不代理日常上网流量，也不替代 Mihomo 或桌面端的特权服务。

上游新版桌面端和一体化服务器已有 Profile 管理功能；本扩展面向无桌面 GUI、
使用独立内核和静态面板的本机部署，不声称替代上游控制代理。

## 运行要求

- macOS 或 Linux（使用 `fcntl` 文件锁；暂未支持 Windows）。
- Python 3.10+、PyYAML 6.x。
- 已运行的 Mihomo、本机 HTTP 控制接口、非空的内核 `secret`。
- Mihomo 配置和 Python API 由同一个普通用户管理；不要以 root 运行本扩展。
- 本地 HTTP 面板，例如 `http://127.0.0.1:9098/ui/`。
- 订阅需能被所用 Mihomo 版本的 `proxy-providers` 解析。添加成功只表示配置
  已保存并重载，不保证订阅下载成功、节点健康或服务商账号有效。

不附带 Mihomo 可执行文件、实际订阅、节点、数据库或任何用户凭据。

## 安装

以下命令从本仓库根目录执行。实际配置必须放在仓库外，不要提交真实订阅。

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r contrib/subscriptions/requirements.txt
```

### 1. 准备内核与静态面板

已有内核和面板可跳过下载，直接使用第 2 步给现有静态目录安装扩展。
从头部署时可将官方预构建面板克隆到运行目录：

```sh
mkdir -p "$HOME/.local/share/metacubexd-subscriptions"
git clone --depth 1 --branch gh-pages \
  https://github.com/MetaCubeX/metacubexd.git \
  "$HOME/.local/share/metacubexd-subscriptions/ui"
```

配置结构示例见 [config.example.yaml](config.example.yaml)。它只有 DIRECT 兜底，
没有真实代理节点，不能独立提供代理服务。先在仓库外准备有效配置，并配置：

```yaml
external-controller: 127.0.0.1:9098
secret: replace-this-placeholder-with-a-random-local-secret
external-ui: ./ui
```

将示例 Secret 替换成自己随机生成的值。已有程序占用 9098 时请自选空闲端口，
并同步调整下文的 `--kernel-url` 和 `--ui-origin`。本扩展不会自动切换系统代理。

### 2. 安装同页入口

```sh
.venv/bin/python contrib/subscriptions/install_ui.py \
  --ui-dir "$HOME/.local/share/metacubexd-subscriptions/ui"
```

安装器只改目标面板的 `index.html` 和 `submgr.js`，不会读取代理配置。
修改前备份原文件；重复执行不重复注入。已有上一个版本的注入入口也能更新。

本 fork 源码构建时已经通过 `packages/ui/plugins/subscriptions.client.ts`
自动加载 `packages/ui/public/submgr.js`，不必额外注入。构建仍使用上游的
Node.js 24 / pnpm 10.34.1 和 `pnpm build:ui` 流程。

### 3. 运行本地 API

将 `--config`、`--mihomo` 换成实际文件路径；这里的路径仅为通用部署示例。

```sh
.venv/bin/python contrib/subscriptions/sub_manager.py \
  --config "$HOME/.local/share/metacubexd-subscriptions/config.yaml" \
  --mihomo "$HOME/.local/bin/mihomo" \
  --kernel-url http://127.0.0.1:9098 \
  --ui-origin http://127.0.0.1:9098
```

API 默认只监听 `127.0.0.1:9099`。`--ui-origin` 可重复指定，必须是明确的本地
来源，不支持 `*`。自选 `--port` 后还需同步调整 `submgr.js` 中的 API 地址。

首次启动会在配置目录生成 `.submgr-token`（权限 `0600`）。用本机编辑器读取它，
在面板的订阅管理弹窗中输入此 **管理 Token**。它与内核 Secret 相互独立，
不会注入到静态 JS，也不会打印到服务日志。不要公开或提交该文件。

管理 Token 只存当前标签页会话的 `sessionStorage`；浏览器存储不可用时仅存内存。
关闭该会话后可能需要重新输入。新增订阅使用密码框，列表不返回完整订阅链接，
只显示 `scheme://hostname/[hidden]`。

### 4. 日常使用

1. 打开本地 MetaCubeXD，点击右侧 **Subscriptions / 订阅管理**。
2. 填写管理 Token，点击“连接 / 刷新列表”。
3. 填写新订阅名称和链接，点击“添加订阅”。默认加入 `select`、`url-test`、
   `fallback`、`load-balance` 类型的全部策略组；API 可用 `groups` 数组指定范围。
4. 已有订阅可点击“刷新”；删除前有确认提示。
5. 返回面板的代理页刷新，即可查看新的策略组候选项。

默认自动更新间隔为 86400 秒，健康检查间隔为 600 秒。API 的 `interval` 可设置
为 300–2592000 秒。不会使用在线第三方订阅转换站。

## 安全与兼容性

- 只提供 loopback HTTP API，不要通过反向代理暴露到公网或局域网。
- API 需要 Bearer 管理 Token，校验 Host 和 Origin，并对响应使用 `no-store`。
  CORS 本身不是认证；不要移除 Token 检查。
- API 只向启动时指定的本地内核发送请求，不接受客户端指定任意内核地址。
- 订阅 URL 仅允许 HTTP(S)，拒绝文件协议、URL 用户密码、片段及换行注入。
  但这是受信任的本地管理工具，不是多用户 SSRF 沙箱：内核会访问你主动添加的
  HTTP(S) 地址，请勿添加不可信链接或向不可信本机用户共享 Token。
- 服务按 YAML 结构修改，不拼接不受信任字符串；拒绝重复键。**PyYAML 保存会
  重排格式并丢弃注释**。有自定义 YAML 标签的配置不支持；请先备份并测试。
- 每次变更创建唯一的 `.submgr-backup-*` 本机备份（`0600`），其中可能含凭据。
  备份不会上传、不会自动删除；请按自己的数据保留策略管理。
- 写入使用文件锁、revision 冲突检查及原子替换，校验失败不覆盖生效配置；
  内核重载失败尝试恢复配置并再次重载。回滚是否确认会在错误中明确说明。
- 不要同时让 Clash Verge 或其他配置生成器管理同一份文件，它们可能覆盖修改。
- 配置重载不停止内核，但修改中的 provider/连接行为可能受影响，不承诺完全不断流。
- 不支持远程网页访问本地文件，HTTPS 远程面板访问 HTTP 本地 API 也可能被浏览器拦截。
- 上游面板的更新可能覆盖手工注入的 HTML；重新运行 `install_ui.py` 即可恢复。
  不要用旧的备份 HTML 覆盖新版本的入口和资源清单。
- 目前新增界面提供中文/英文，其他语言回退英文，不改变上游原有八语言功能。

## 登录后常驻（可选）

macOS 可用用户 LaunchAgent，Linux 可用 systemd 用户服务，分别运行 Mihomo 和
此 Python 脚本。填写绝对路径，设置退出后重启，stdout/stderr 放在私有运行目录。

LaunchAgent 是**登录后启动**，不是登录前的系统守护进程；KeepAlive 代表退出后
重启，不保证内核永不退出。变更 plist 后需在自己的终端重新注册，且在启动服务前
停止同端口的临时实例，避免端口冲突。仓库不包含任何机器专属的 plist 或系统设置。

## 测试

```sh
.venv/bin/python -m unittest discover -s contrib/subscriptions -p 'test_*.py' -v
node --check packages/ui/public/submgr.js
```

测试只使用临时配置、`example.invalid` 测试域名和假的凭据。覆盖新增、删除、
刷新、YAML 特殊字符、并发冲突、校验失败、重载回滚、敏感信息脱敏、鉴权、
Origin/Host 限制和安装器幂等性。不会读取或重载用户实际运行的内核配置。

## 来源

- 上游：[MetaCubeX/metacubexd](https://github.com/MetaCubeX/metacubexd)
- 源码基线：`c4d05d444f935c33cd8be20b23788e76b86cb7cf`（v1.280.1）
- 本机初版基于上游 gh-pages 静态版加入同页订阅弹窗；公开版将它整理为可配置的
  本地扩展并补充鉴权、脱敏、文件锁和回滚测试。
- Fork：[Jinison/metacubexd-subscriptions](https://github.com/Jinison/metacubexd-subscriptions)
- 原始版权：Copyright (c) 2023 MetaCubeX；新增扩展：Copyright (c) 2026 Jinison。
- 许可证：[MIT](../../LICENSE)。
