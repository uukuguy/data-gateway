# 电科院目录 MCP

独立目录服务，直接按需只读查询达梦；不依赖数据网关或另一个 MCP，不导出全量设备目录。

## 安装与启动

```sh
make help
make install-dameng
make run CONFIG=/etc/epri/catalog.json HOST=0.0.0.0
```

复制 `config.example.json` 为部署配置。数据库凭据文件包含 `server`、`port`、`user`、`password`；令牌文件只包含至少24字符的随机令牌。两个文件仅允许服务用户读取，不纳入代码或镜像。使用独立、获授权的只读数据库账号；接口只生成 SELECT 不意味着已有账号本身只有 SELECT 权限。

`source_id` 是数据来源环境，`instance_id` 是服务实例身份，分别设置。`allowed_tables` 是明确模式名加表名/通配符；无白名单不能启动。目录对表结构的可见性不授予另一个查询服务访问权限。`allowed_hosts` 列出实际 HTTP Host，认证不能代替 Host 校验。

## 能力与边界

11个工具：服务说明、对象类型发现、对象搜索/详情/反向关系、区域发现/解析/成员、对象指标、表目录搜索/描述。通过 `tools/list` 获取实时输入和输出 Schema；`data-gateway://toolsets` 提供5类工具划分。

结果信封为 `status/data/error/provenance`。`status=error` 时读取 `error.reason/message/scope`，不能把错误当空目录。`provenance.read_at` 是读取时间，不是源修改时间或事务快照时间。

对象详情只读取身份、名称和明确目录关系字段。关键词搜索只查公开投影字段。指标保留源 ID、定义、单位和废弃标志，不提供事实量测、不推断缩放或可加性。对象/指标存在不代表总线在指定窗口有数。

列表按 `next_offset` 分页，检查 `stable_ordering`。区域成员使用有界电网层级解析（最多50000个电网目录节点），不扫描百万设备表；分页使用 `expected_scope_ref` 检测成员改变。总调用预算60秒、单SQL20秒、返回最多2MB。元数据缓存默认300秒，仅结构元数据，不构建设备镜像；表搜索 `refresh=true` 可刷新结构。

## 测试与打包

```sh
make install                 # SQLite/合成测试无需达梦驱动
make test
make build
make image                  # 默认 linux/amd64，依赖下载需要网络
# 已缓存依赖时：make install UV_FLAGS=--offline
# 使用现有解释器：make test PYTHON=/absolute/path/to/python
```

`Dockerfile.offline` 用于已有纯 Python 基础镜像和 Linux amd64 依赖文件的离线构建；构建上下文包含 `site-packages/` 和本项目 `wheels/`。不从网关镜像继承应用层。首版来源和必要修改见 `COPYING-SOURCES.json`；后续驱动修复须同时核查查询项目中的独立副本。

每个达梦连接在查询前执行 `SET TRANSACTION READ ONLY`，设置失败即关闭连接并拒绝查询，退出时回滚。参见[达梦只读事务说明](https://eco.dameng.com/document/dm/zh-cn/pm/management-affairs.html)。这约束服务当前事务，不改变数据库账号本身的权限。

Makefile 默认只显示帮助，不启动服务、不连接内网。`run` 必须显式指定 CONFIG；`test` 使用临时 SQLite 和合成夹具，不读取部署凭据。可用 `make -C 项目目录 ...` 从其他目录调用。
