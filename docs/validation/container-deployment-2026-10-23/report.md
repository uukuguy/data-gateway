# 双架构容器运行验证

amd64在arm64 Docker主机上通过平台仿真运行；arm64原生运行。

| 平台 | 结果 | 扫描前方法 | 扫描后服务/方法 |
|---|---|---|---|
| linux/amd64 | passed | 0 | 4/52 |
| linux/arm64 | passed | 0 | 4/52 |

覆盖：非root、HTTP健康、Bearer鉴权、12工具发现、同镜像扫描自动同步、真实源短窗口、重启后发现目录与数据卷保留、工作台页面及无模型密钥人工发现。
配置中未附业务CSV；源样本使用已有证据确认的北京电网历史编码，不代表所有对象或窗口有数据。

## 离线部署包

实际147MiB双架构包已解压并执行install.sh，验证镜像校验/导入、.env权限600、Compose网关、扫描自动同步52方法、工作台及check-only；证据offline-install/facts.json。amd64归档另经docker load导入核对架构，见amd64-import.json。147项本地测试通过。

首次arm64测试在重启后继续访问旧动态端口而超时；Docker重启重新分配了临时映射。验证脚本已改为重新读取映射，首次失败保留在arm64-first-attempt，随后两架构均通过。部署Compose使用固定映射端口。

基础镜像使用固定多架构摘要，依赖按uv.lock安装；构建方式参考[uv官方Docker指南](https://docs.astral.sh/uv/guides/integration/docker/)与[Docker多平台构建说明](https://docs.docker.com/build/building/multi-platform/)。
