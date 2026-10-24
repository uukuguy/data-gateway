# 数据网关容器部署包

支持Linux amd64/arm64。包含两份预构建镜像、Docker Compose配置、源服务/扫描配置、导入脚本与SHA256校验。目标主机仅需Docker Engine和Compose；导入及启动不需联网下载依赖。访问研发数据仍需连通配置中的源服务。

## 安装

```sh
tar -xzf data-gateway-0.1.0-linux-amd64-arm64.tar.gz
cd data-gateway-0.1.0
./install.sh
# 核对config/gateway.json中的源地址、端口和group
docker compose up -d gateway
docker compose run --rm scan
```

install.sh根据Docker主机架构选择镜像，校验后导入，首次创建.env并生成随机MCP令牌；不覆盖已有.env。重装升级时核对.env中DATA_GATEWAY_IMAGE与本包镜像版本一致。停止服务用docker compose down；不加-v以保留数据卷。

部署默认通过HTTP MCP为网络用户服务，MCP监听`0.0.0.0:8000`，工作台映射`0.0.0.0:8787`（需启用workbench profile）。客户端连接`http://服务器IP:8000/mcp`，携带`.env`中的DATA_GATEWAY_TOKEN作为Bearer令牌。

install.sh首次安装会检测主机网络IP，并写入DATA_GATEWAY_PUBLIC_URL和Host白名单；可用DATA_GATEWAY_PUBLIC_HOST及DATA_GATEWAY_PORT显式指定。已有.env不覆盖，升级时核对DATA_GATEWAY_BIND、DATA_GATEWAY_WORKBENCH_BIND及PUBLIC_URL；采用域名/反向代理时显式填写真实PUBLIC_URL。白名单保留gateway:8000供内部扫描，并加入外部访问主机及端口。

工作台内部经`http://gateway:8000/mcp`连接同一个服务，页面展示对外PUBLIC_URL；未指定时按访问工作台的主机名与映射MCP端口生成。stdio仅用于显式研发调用，不作为部署默认模式。

## 发现同步与持久化

新数据卷启动时源服务发现目录为空；运行scan后，扫描容器和网关通过共享卷自动同步，无需重启网关。仅检查使用docker compose run --rm scan check。完整发现与准确源键调用通过标准MCP使用，未知单位和未适配协议保留明确缺口。

命名卷gateway-state保存service-discovery.json、统计SQLite缓存、scans/current、runs与presets，容器重建保留。config只读挂载，修改服务地址后需重建gateway以加载配置，再重扫。更换源地址时旧发现目录因源身份不同不会被误用。

默认未附业务CSV及单位字典，source_metadata=null；这不阻断已知准确源编码调用。接入CSV时先将数据复制进卷的metadata目录，再将config/gateway.json设置为：

```json
"source_metadata": {"directory":"/var/lib/data-gateway/metadata","encoding":"gb18030","dialect":"sql_export"}
```

可用docker compose cp本地metadata目录到gateway:/var/lib/data-gateway/，再以root执行chown -R 10001:10001 /var/lib/data-gateway/metadata；仅调整本部署卷。随后重建gateway并运行scan。原始数据、密钥、缓存及本机运行记录均未打入镜像或默认交付包。

## 可选人工/模型工作台

```sh
docker compose --profile workbench up -d workbench
```

访问http://127.0.0.1:8787。工作台默认只映射部署主机回环地址，可用SSH端口转发访问；人工MCP查询无需模型密钥，模型分析需在.env配置DEEPSEEK_API_KEY及可选模型地址，然后重建workbench。模型失败不影响网关与扫描。报告、轨迹和人工验收记录保存在同一持久化卷的runs中。

## 运维

```sh
docker compose ps
docker compose logs --tail=100 gateway
docker compose run --rm scan check
docker compose run --rm scan
```

/health仅代表网关进程可用，不证明研发服务在线；扫描报告分别记录服务对齐、元数据缺口和源样本状态。默认扫描probes为空，不声称所有方法/窗口有业务数据。按实际确认的源键在config/scan.json添加probes即可验证数据。

## 外置 SQLite 数据库

数据库文件不进入镜像或程序离线包。amd64/arm64 共用同一份已完成快照，包含同版 metadata.sqlite、data.sqlite 和 manifest.json。将快照单独复制到目标机，授予容器 UID 10001 读取权限，在 .env 中增加绝对目录：

```dotenv
DATA_GATEWAY_SQLITE_DIR=/srv/data-gateway/snapshots/20261024
```

```sh
docker compose -f compose.yaml -f compose.sqlite.yaml up -d gateway
```

覆盖配置使用 config/gateway.sqlite.json，快照挂载至 /data/snapshot 且只读；统计缓存仍写独立 gateway-state 卷。路径不存在时不自动创建。新快照在另一目录完成、校验后再修改目录并重建容器，不覆盖在线数据库。数据库模式不运行服务总线 scan；可选工作台须使用相同两个 Compose 文件启动。程序包升级与业务快照更新分别进行。
