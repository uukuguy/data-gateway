from data_gateway.contracts import result


def query():
    return result('ok',{'peak_load_mw':1000,'origin':'synthetic'})
