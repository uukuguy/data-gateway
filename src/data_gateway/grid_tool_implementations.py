"""Compatibility access to independent default provider implementations."""
from importlib import import_module
from .default_installation import definitions
from .default_toolsets.shared import DefaultToolContext, bind_implementations


def declarations(gateway, *, published_names=None):
    context=DefaultToolContext(gateway,published_names)
    result={}
    for document in definitions():
        functions=[]
        for tool in document['tools']:
            if published_names is not None and tool['name'] not in published_names:continue
            module,name=tool['execution']['target'].split(':')
            functions.append(getattr(import_module(module),name))
        for method in bind_implementations(gateway,functions,context=context).values():result[method.name]=method
    return result
