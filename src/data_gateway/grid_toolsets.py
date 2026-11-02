"""Compatibility factory. Default installations now load contract files directly."""
def load(gateway):
    from .default_installation import sources
    from .toolset_runtime import manifest_toolset
    return [manifest_toolset(path,gateway) for path in sources()]
