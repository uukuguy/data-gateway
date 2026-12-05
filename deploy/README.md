# 数据网关双架构离线部署

本包版本：@RELEASE@。amd64用于研发服务器，arm64用于本机Linux容器（Mac可用OrbStack/Docker Desktop）。镜像包含最新业务网关、探索/原生只读SQL、模型产物服务、dmPython2.6.1及独立锁定的pandapower3.4.0/PyPSA1.3.0。不需要网关LLM后端。

目标机需要Docker Engine和Docker Compose V2（支持`up --wait`及长格式只读绑定；建议2.20以上）。镜像已经预构建；安装/启动使用pull_policy=never，无需从镜像仓库或PyPI下载。数据库网络连接与离线安装是两件事。

## 文件与配置边界

- source 包含本次镜像的构建源码和 release.json。合并包和各分架构包均提供同一份源码。
- images包含对应Linux架构镜像；合并包有两份，分架构包只含一份。
- install.sh自动识别Docker主机架构，校验镜像/引用/源码指纹后docker load。
- gateway.sh提供configure、start、doctor、stop、status、logs；启动前通过`--backend sqlite|dameng`选择。
- .env首次生成随机Bearer令牌，权限600；升级安装保留令牌与用户设置，更新镜像版本和平台。
- config含完整SQLite/达梦业务配置、六种时序映射和模型规则。secrets由现场配置生成，不随包交付。
- 业务SQLite、真实连接文件、令牌、缓存和本机运行记录均不在程序包内。同一SQLite快照可用于两种CPU架构。

## amd64：研发服务器，使用达梦

```sh
tar -xzf data-gateway-@RELEASE@-linux-amd64.tar.gz
cd data-gateway-@RELEASE@
```

先从config/dameng-connection.example.json创建受保护的连接文件，填写user/password/server/port；使用有相应查询权限的账户。不要将密码放到命令行参数中。

```sh
./install.sh --backend dameng \
  --dameng-config /srv/data-gateway/connection.json \
  --public-host SERVER_IP \
  --port 18001 --workbench-port 18787 \
  --project-name data-gateway-dev
./gateway.sh doctor --connect
./gateway.sh start
./gateway.sh status
```

将SERVER_IP替换为真实IPv4地址或域名。doctor默认只检查配置/驱动/SDK；`--connect`才执行SELECT 1 FROM DUAL探测。start启动前再次检查配置，再等待网关和工作台健康。

凭据会复制到本包secrets/dameng-connection.json，父目录700、文件444，并作为单文件只读挂载给非root UID10001；主机其他普通用户不能遍历该目录。保留原始受保护文件，secrets和.env不得加入程序归档。

## arm64：本机，使用SQLite

```sh
tar -xzf data-gateway-@RELEASE@-linux-arm64.tar.gz
cd data-gateway-@RELEASE@
./install.sh --backend sqlite \
  --sqlite-dir /absolute/path/to/completed-snapshot \
  --public-host LOCAL_LAN_IP \
  --port 18002 --workbench-port 18788 \
  --project-name data-gateway-local
./gateway.sh start
```

LOCAL_LAN_IP填本机网络地址。18002/18788示例避免与已有18001/18787研发服务冲突；也可选择其它空闲端口。未指定public-host时首次配置尝试检测，无法检测则仅发布127.0.0.1；网络改变时显式重新传`--public-host`。

快照目录至少包含配对的metadata.sqlite和data.sqlite，建议同时保留manifest.json及传输校验和。目录只读挂载至/data/snapshot，路径不存在时不会自动创建空目录。容器UID10001须能遍历目录并读取两文件；可以使用目标机ACL或专用只读数据组授予权限，不应把缓存写进数据目录。

启动检查配对的snapshot_id/bundle_id及complete状态，不扫描139GB业务数据。跨机器复制前后请另外做整文件SHA256核对，例如在快照目录运行`sha256sum metadata.sqlite data.sqlite`（Mac可用`shasum -a 256`）。不要覆盖正在使用的快照；在新目录完成复制和校验后切换路径。

## 在启动时切换后端

同一个程序包/镜像直接切换，不重新构建：

```sh
./gateway.sh start --backend dameng --dameng-config /protected/connection.json
./gateway.sh start --backend sqlite --sqlite-dir /absolute/path/to/snapshot
```

也可先`configure`，稍后`start`。后端、路径、端口、项目名和工作台开关保存在.env；未显式覆盖的设置保留。start会重建所选网关/工作台，使新配置生效。--with-workbench默认启用；--no-workbench仅启动MCP并停掉该项目旧工作台。

gateway-state卷按“项目名＋后端”隔离，切换后端不会删除旧卷或混用两后端缓存。`stop`保留卷，不要加`-v`删除业务运行状态。更换项目名表示建立独立部署；如需迁移原项目，先用原目录stop。

## MCP和工作台接入

- MCP：`http://PUBLIC_HOST:MCP_PORT/mcp`，Bearer令牌在.env的DATA_GATEWAY_TOKEN，终端不会打印令牌。
- 工作台：`http://PUBLIC_HOST:WORKBENCH_PORT`，内部通过同一gateway:8000/mcp访问同一后端；不是第二套数据网关。
- 网关和人工工作台无需模型密钥。可选应用分析需自行在.env填写兼容的模型设置，升级不覆盖已有密钥。
- .env公开URL和Host白名单由脚本同步。使用反向代理时可编辑.env的PUBLIC_URL/ALLOWED_HOSTS；默认start保留现有URL，显式传网络参数会更新。

SQLite当前发布50工具，含原生只读SQL；达梦当前发布48工具，原生SQL文本适配尚未实现。模型SDK两环境均提供，但当前模型构建要求一致SQLite快照，直接基于实时达梦构建仍待一致快照适配。版本相同不表示两后端所有能力已完全相同。

## 运维和检查

```sh
./gateway.sh doctor             # 配置、快照/凭据结构、原生驱动和SDK
./gateway.sh doctor --connect   # 另加源只读连接探测
./gateway.sh status
./gateway.sh logs
./gateway.sh stop
```

健康只说明进程可用，不证明业务数据齐全。capabilities可说明达梦已配置能力，不自动连接实时库；用list_source_tables等实际数据请求核对连接。需要服务总线的历史部署仍可使用原gateway.json/scan.json直接Compose启动；数据库模式不运行scan。

## 更新和离线完整性

将新版本解压到新目录；需要保留现场设置时复制旧.env（权限600），SQLite继续使用原外置目录。secrets按现场受保护路径重新提供，或复制到新目录后用--dameng-config更新路径。新目录执行install.sh将镜像指向本次源码指纹版本；不会覆盖现有Bearer令牌及额外环境项。不要只复制旧.env就直接启动旧镜像。

升级和回滚时同时交付源码。镜像携带 `debug-source-v1.zip`，Capstone 可以通过具备 `debug_source_read: true` 的既有 MCP 后端凭据获取当前运行版本。将授权文件置于受保护的现场配置目录，保留网关 UID 10001 的文件读取权限，并在 `.env` 配置 `DATA_GATEWAY_ACCESS_FILE=/etc/data-gateway/access.json`。授权沿用原 provider 范围。Capstone 可在连接或刷新时自动入库。

以下手工导入步骤适用于需要预载源码的现场。

1. 用外层发布 SHA256 清单校验归档，再在解压目录执行 `sha256sum -c SHA256SUMS`（macOS 使用 `shasum -a 256 -c SHA256SUMS`）。配置应在校验后按现场要求编辑。
2. 将本包的 `source/` 整目录交给现场运维，使用 Capstone 源码导入工具导入其持久源码库。目录内的 `release.json` 给出 `source_sha256` 与逐文件 `files_sha256`。应保留已导入的旧摘要，以供历史调查和回滚使用。
3. 启动目标镜像后重新执行 MCP `initialize`，确认 `capabilities.experimental["data-gateway/identity"].source_sha256` 与本次 `source/release.json` 一致。回滚时与回滚目标包对照。Capstone 按握手摘要精确匹配，库中缺少该摘要时显示缺失，导入后再次查询即可匹配。
4. Capstone 继续运行并只读访问现场源码库。可信安装清单缺失的旧网关会省略摘要。

现场导入命令如下。将 `CAPSTONE_ROOT` 设为 Capstone 发布工具所在目录，将 `CAPSTONE_DEBUG_SOURCE_LIBRARY_DIR` 设为 Capstone 已只读挂载的现场源码库宿主机路径。

```sh
python3 "$CAPSTONE_ROOT/deploy/package_debug_sources.py" \
  --root "$CAPSTONE_ROOT" \
  --gateway-release "$PWD/source" \
  --output "$CAPSTONE_DEBUG_SOURCE_LIBRARY_DIR" \
  --install-gateway-source
```

安装脚本验证所选镜像、镜像引用、源码指纹和新包源码清单，并检查载入镜像的平台与指纹。源码目录不包含现场凭据和业务数据库。

amd64在本机只能通过平台仿真验证，研发服务器现场网络、权限、数据库账户和性能仍需在目标机核验。Docker/Compose安装属于目标操作系统准备，不包含在应用程序包内。
