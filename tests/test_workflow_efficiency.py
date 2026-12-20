import pytest
from benchmarks.efficiency import TimingRecorder, compare_workflows
from benchmarks.load_test import percentiles, validate_target, load_samples


def sample(method, seconds, difficulty='clear'):
    return {'pair_id':'one','method':method,'difficulty':difficulty,'document_count':1,
            'events':[{'stage':'manual_entry' if method=='manual' else 'verification',
                       'started_seconds':0,'finished_seconds':seconds,'officer_id':'synthetic-A'}]}


def test_efficiency_actual_events_with_explicit_denominators():
    result=compare_workflows([sample('manual',120),sample('assisted',60)])
    assert result['comparable_pairs']==1
    assert result['pairs'][0]['efficiency_percent']==50
    assert result['pairs'][0]['assisted']['officer_work_seconds']==60


def test_missing_measurements_not_zero_and_incomparable_not_accepted():
    with pytest.raises(ValueError):compare_workflows([sample('manual',120)])
    with pytest.raises(ValueError):compare_workflows([sample('manual',120),sample('assisted',60,'faded')])
    invalid=sample('assisted',60);invalid['events']=[]
    with pytest.raises(ValueError):compare_workflows([sample('manual',120),invalid])


def test_parallel_work_is_different_from_wall_time():
    assisted=sample('assisted',60)
    assisted['events'].append({'stage':'ocr','started_seconds':0,'finished_seconds':100,'officer_id':None})
    result=compare_workflows([sample('manual',120),assisted])['pairs'][0]['assisted']
    assert result['wall_seconds']==100 and result['officer_work_seconds']==60
    assert result['stages']['capture']['seconds'] is None


def test_timing_recorder_measures_clock_not_assumptions():
    clock=iter([10.,12.5])
    recorder=TimingRecorder(clock=lambda:next(clock))
    with recorder.measure('upload',officer_id='synthetic-A'):pass
    assert recorder.events[0]['finished_seconds']-recorder.events[0]['started_seconds']==2.5


def test_load_target_requires_exact_disposable_port():
    validate_target('127.0.0.1',13306,'arsip_test')
    for host,port,name in [('127.0.0.1',3306,'arsip_test'),('127.0.0.1',13306,'production'),('remote',13306,'arsip_test')]:
        with pytest.raises(ValueError):validate_target(host,port,name)
    assert percentiles([1,2,3])['p50_seconds']==2


def test_synthetic_load_samples_have_distinct_documents():
    samples=load_samples(count=3)
    assert len({item['sha256'] for item in samples})==3
    assert all(item['page_count']==1 for item in samples)
