# 内网主机没有 Python，也不能安装依赖。镜像在能联网的机器上打好，再载入内网。
# 镜像里只有这个示例和 MCP 运行库，不安装 data-gateway。
FROM python:3.12.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/opt/table-data-provider/src

WORKDIR /opt/table-data-provider

RUN pip install --no-cache-dir --only-binary=:all: \
        'mcp==1.30.0' \
        'uvicorn==0.54.0' \
        'anyio==4.15.1' \
        'pydantic==2.14.1' \
    && useradd --uid 10001 --gid 0 --no-create-home --shell /usr/sbin/nologin provider

COPY src ./src
COPY provider.json ./provider.json

RUN python -c 'import sqlite3; c=sqlite3.connect("/opt/table-data-provider/sample.sqlite"); c.execute("CREATE TABLE SYN_GRID(ID TEXT PRIMARY KEY, NAME TEXT)"); c.execute("INSERT INTO SYN_GRID VALUES (?,?)", ("SYN-1","\u5408\u6210\u7535\u7f51")); c.execute("CREATE TABLE SYN_LOAD(GRID_ID TEXT, NAME TEXT)"); c.execute("INSERT INTO SYN_LOAD VALUES (?,?)", ("SYN-1","\u8d1f\u8377\u7532")); c.commit()' \
    && chown -R 10001:0 /opt/table-data-provider

USER 10001:0
EXPOSE 18009
HEALTHCHECK --interval=15s --timeout=3s --start-period=5s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:18009/health', timeout=2)"]
ENTRYPOINT ["python", "-m", "table_data_provider.server"]
CMD ["--config", "/opt/table-data-provider/provider.json", "--host", "0.0.0.0", "--port", "18009"]
