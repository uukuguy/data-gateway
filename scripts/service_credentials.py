"""Private management credentials for supervised local services."""
import os
import secrets


def management_credential(root, mcp_token):
    path = root / 'management-token'
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        token = path.read_text().strip()
    else:
        token = secrets.token_urlsafe(32)
        with os.fdopen(fd, 'w') as stream:
            stream.write(token)
    path.chmod(0o600)
    if not token or token == mcp_token:
        raise ValueError('Management credential must be nonempty and distinct from MCP authentication')
    return token


