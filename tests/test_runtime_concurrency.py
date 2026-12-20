from concurrent.futures import ThreadPoolExecutor,TimeoutError
from threading import Event
from unittest.mock import Mock
from config.settings import AISettings
from modules.ai_client import OllamaClient


def test_health_does_not_wait_for_inference():
    entered,release=Event(),Event();session=Mock()
    def post(*args,**kwargs):
        entered.set();release.wait(3)
        r=Mock(status_code=200);r.json.return_value={'message':{'content':'{"nama_perusahaan":null,"alamat":null}'}}
        return r
    def get(url,**kwargs):
        r=Mock(status_code=200)
        r.json.return_value={'version':'test'} if url.endswith('/version') else {'models':[{'name':'gemma4:e4b'}]}
        return r
    session.post.side_effect=post;session.get.side_effect=get
    client=OllamaClient(AISettings(max_retries=0),session)
    with ThreadPoolExecutor(max_workers=2) as pool:
        inference=pool.submit(client.extract,'test');assert entered.wait(1)
        health=pool.submit(client.health_check)
        try:
            assert health.result(timeout=.3)['available']
        except TimeoutError:
            raise AssertionError('Status AI menunggu lock inference dan dapat membekukan pengguna lain')
        finally:release.set()
        inference.result(timeout=1)


def test_repeated_health_is_cached_and_returns_copy():
    session=Mock();session.get.return_value.status_code=200
    session.get.return_value.json.return_value={'models':[{'name':'gemma4:e4b'}],'version':'test'}
    client=OllamaClient(session=session)
    first=client.health_check();first['available']=False
    assert client.health_check()['available']
    assert session.get.call_count==2
