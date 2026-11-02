# 业务包候选示例

本目录是数据团队可以复制修改的最小业务包，仅使用合成数据。

在仓库根目录检查清单（不会执行包代码）：

```sh
.venv/bin/python -m data_gateway.business_packages examples/business-packages/summer-demo
```

比较两个版本时，在上述命令后增加 `--baseline 旧包目录`。输出分别列出新增、删除、内容变化和Schema变化；检查通过不代表业务兼容性已经验证。

使用 MCP 客户端连接候选包：

```json
{
  "command": "/仓库绝对路径/.venv/bin/python",
  "args": ["-m", "data_gateway.package_candidate", "/仓库绝对路径/examples/business-packages/summer-demo"]
}
```

以上使用stdio，只创建独立候选服务；不会加入现用网关。客户端应发现 example_peak_load，传入空对象可取得明确标注synthetic的合成峰值负荷结果。

修改package.json维护工具名称、描述、输入输出和处理函数。处理函数按声明接收关键字参数，返回网关Result封套。包检查会拒绝重名、越界处理函数路径和外部Schema引用。

候选运行器会执行包内Python代码，只能运行经过审核的包；它不是代码沙箱。当前仅支持简单Python文件入口，尚不支持包依赖安装、部署安装、正式实例加载和版本回退。候选测试与正式发布分开，现有工具迁移机制仍待实现。

## 在独立实例目录安装、启用和回退

以下命令只操作指定的新目录，不会修改或重启现用网关：

```sh
.venv/bin/python -m data_gateway.package_store --store runtime/package-demo-instance install examples/business-packages/summer-demo
.venv/bin/python -m data_gateway.package_store --store runtime/package-demo-instance activate example.summer 1.0.0
.venv/bin/python -m data_gateway.package_store --store runtime/package-demo-instance status
```

安装只保存版本，不启用；启用会原子更新active.json，并检查已启用包之间的工具重名。相同包版本不能覆盖。升级时先安装新的版本，再activate；回退时activate旧版本，旧包文件保留。命令执行串行加锁，失败不会切换启用清单。

当前active.json是实例的版本选择清单，运行中的服务还不会自动重新加载它。正式网关启动装配尚未接入这个清单，因此activate不等于现用服务已经部署或升级。候选MCP仍按前文命令显式选择包目录启动。包存储目录应由部署管理者维护，不接受其它用户直接篡改其中的代码或清单。

## 按实例启用清单启动候选服务

安装并activate后，可以直接由启用清单启动，而不必再手工选择某个包的版本目录：

```sh
.venv/bin/python -m data_gateway.package_candidate --store runtime/package-demo-instance
```

MCP客户端配置中，args相应改为：

```json
["-m", "data_gateway.package_candidate", "--store", "/仓库绝对路径/runtime/package-demo-instance"]
```

启动时读取一次启用清单，先检查所有包的清单、身份和重名，再加载处理函数。一个候选服务可以加载多个已启用包。升级/回退后重启该候选进程以加载新快照；原进程保持原来的处理函数。此启动入口是独立候选服务，尚未合并现有正式网关的内建工具及生命周期。
