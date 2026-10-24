#!/usr/bin/env python3
"""Check installed Dameng client with read-only SQL; never print credentials."""
import argparse
import importlib.metadata
import json
from pathlib import Path
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, required=True, help='Protected JSON: user,password,server,port')
    parser.add_argument('--jdbc-jar', type=Path, default=Path.home() / '.local/share/dameng/DmJdbcDriver8-8.1.5.45.jar')
    args = parser.parse_args()
    cfg = json.loads(args.config.read_text())
    if sys.platform == 'darwin':
        import jpype
        import jaydebeapi
        # JVM SOCKS exclusions use host patterns, not CIDR ranges from macOS.
        if not jpype.isJVMStarted():
            jpype.startJVM(classpath=[str(args.jdbc_jar.resolve())])
        system = jpype.JClass('java.lang.System')
        bypass = str(system.getProperty('socksNonProxyHosts', 'localhost|127.*|[::1]'))
        if cfg['server'] not in bypass.split('|'):
            system.setProperty('socksNonProxyHosts', bypass + '|' + cfg['server'])
        route = str(jpype.JClass('java.net.ProxySelector').getDefault().select(jpype.JClass('java.net.URI')(f"socket://{cfg['server']}:{cfg['port']}")))
        if route != '[DIRECT]':
            raise RuntimeError('Database connection must bypass SOCKS: ' + route)
        conn = jaydebeapi.connect('dm.jdbc.driver.DmDriver', f"jdbc:dm://{cfg['server']}:{int(cfg['port'])}", [cfg['user'], cfg['password']], str(args.jdbc_jar.resolve()))
        conn.jconn.setAutoCommit(False)
        client = 'JDBC ' + str(conn.jconn.getMetaData().getDriverVersion()) + ' / JayDeBeApi ' + importlib.metadata.version('JayDeBeApi')
    else:
        import dmPython
        conn = dmPython.connect(**cfg, autoCommit=False, connection_timeout=10)
        route = 'native DPI'
        client = 'dmPython ' + importlib.metadata.version('dmpython')
    try:
        cursor = conn.cursor()
        try:
            result = {'client': client, 'route': route, 'endpoint': f"{cfg['server']}:{cfg['port']}"}
            for name, sql in [('session', 'SELECT USER FROM DUAL'), ('version', 'SELECT BANNER FROM V$VERSION'), ('schemas', 'SELECT COUNT(*) FROM ALL_USERS'), ('tables', 'SELECT COUNT(*) FROM ALL_TABLES')]:
                cursor.execute(sql)
                result[name] = [list(row) for row in cursor.fetchall()]
            print(json.dumps(result, ensure_ascii=False, default=str))
        finally:
            cursor.close()
    finally:
        try:
            conn.rollback()
        finally:
            conn.close()


if __name__ == '__main__':
    main()
