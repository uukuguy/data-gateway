"""Host lifecycle for explicitly configured provider maintenance, never analysis plans."""
import logging,threading

def tick_once(gateway,runtime):
    reports=[]
    for provider,resource in list(getattr(gateway,'_resources',{}).items()):
        step=getattr(resource,'background_tick',None)
        if step is None:continue
        allowed=lambda provider=provider:provider not in runtime().suspended_providers
        if not allowed():continue
        try:reports.append({'provider_id':provider,'result':step(can_access=allowed)})
        except Exception as error:
            logging.getLogger(__name__).warning('Provider maintenance failed: %s (%s)',provider,type(error).__name__)
    return reports

def start(gateway,mcp):
    if getattr(gateway,'_provider_maintenance',None):return
    stop=threading.Event();gateway._provider_maintenance=stop
    def run():
        while not stop.wait(10):tick_once(gateway,lambda:mcp.toolset_runtime)
    threading.Thread(target=run,daemon=True,name='provider-catalog-maintenance').start()
