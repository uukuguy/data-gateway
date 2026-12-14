# National Bus Access Service (P10 v0.2)

独立于旧 `providers/epri-national-dispatch-bus` 的总线访问服务与双语言客户端（对应 [总线访问服务需求 v0.2](../../docs/integration/2026-12-14-bus-access-service-v0.2.md)）。

## 目录结构

- `descriptors/`：操作描述 JSON Schema 与 `acline-dev-measure-synthetic-v1.json`（含规范 SHA-256 摘要）。
- `fixtures/acline-dev-measure-synthetic-v1/`：成功、源异常、边界条件与离线回放样本。
- `java/client/`：纯 JDK 8 客户端库（零第三方依赖、零厂商 SDK 依赖）。
- `java/service/`：纯 JDK 8 独立访问服务（`mock` 模拟源与 `sdk` 反射桥接；编译期零厂商 SDK 依赖）。
- `python-client/`：纯 Python 3.12 标准库 wheel（`sgai-bus-access-client`，零 JDK 与零网关源码依赖）。
- `compatibility-matrix.json`：服务、客户端、操作描述与 SDK 兼容矩阵。

## 本地验证与构建

```sh
make test-bus-access
make release-bus-access
```
