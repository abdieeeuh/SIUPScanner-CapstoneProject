"""Evaluate measured workflow events; missing stages stay unknown, never zero.

Usage: python -m benchmarks.efficiency --input measurements.json --output report.json
The input contains paired, consented manual/assisted observations, not predictions.
"""
from contextlib import contextmanager
import argparse
import json
import math
from pathlib import Path
import time

STAGES = ('capture', 'upload', 'preprocessing', 'ocr', 'queue_wait', 'inference',
          'verification', 'correction', 'submission', 'manual_entry')


class TimingRecorder:
    def __init__(self, clock=None):
        self.clock = clock or time.perf_counter
        self.events = []

    @contextmanager
    def measure(self, stage: str, officer_id=None):
        if stage not in STAGES:
            raise ValueError('Tahap pengukuran tidak dikenal.')
        start = self.clock()
        try:
            yield
        finally:
            self.events = [*self.events, {'stage': stage, 'officer_id': officer_id,
                'started_seconds': start, 'finished_seconds': self.clock()}]


def _union_seconds(intervals):
    total, finish = 0.0, None
    for start, end in sorted(intervals):
        total += max(0, end - max(start, finish if finish is not None else start))
        finish = max(end, finish if finish is not None else end)
    return total


def summarize_observation(observation: dict) -> dict:
    events = observation.get('events')
    if not isinstance(events, list) or not events:
        raise ValueError('Pengamatan memerlukan event waktu aktual.')
    stages = {stage: {'seconds': None, 'observations': 0} for stage in STAGES}
    officers = {}
    for event in events:
        stage = event.get('stage')
        start, end = event.get('started_seconds'), event.get('finished_seconds')
        if (stage not in STAGES or type(start) not in (int, float) or type(end) not in (int, float)
                or not math.isfinite(start) or not math.isfinite(end) or start < 0 or end < start):
            raise ValueError('Event waktu tidak valid atau tahap tidak dikenal.')
        item = stages[stage]
        stages[stage] = {'seconds': (item['seconds'] or 0) + end - start,
                         'observations': item['observations'] + 1}
        if event.get('officer_id') is not None:
            officers.setdefault(str(event['officer_id']), []).append((start, end))
    return {'wall_seconds': max(e['finished_seconds'] for e in events) - min(e['started_seconds'] for e in events),
            'officer_work_seconds': sum(_union_seconds(values) for values in officers.values()),
            'officers_measured': len(officers), 'stages': stages,
            'missing_stages': [stage for stage, value in stages.items() if value['seconds'] is None]}


def compare_workflows(observations: list[dict]) -> dict:
    pairs = {}
    for observation in observations:
        pair, method = observation.get('pair_id'), observation.get('method')
        count = observation.get('document_count')
        if (not isinstance(pair, str) or not pair or method not in ('manual', 'assisted')
                or type(count) is not int or count < 1 or not observation.get('difficulty')):
            raise ValueError('Identitas pasangan, metode, kesulitan, dan jumlah dokumen wajib valid.')
        members = pairs.setdefault(pair, {})
        if method in members:
            raise ValueError('Pengamatan metode duplikat pada pasangan yang sama.')
        members[method] = observation
    if not pairs:
        raise ValueError('Belum ada pengukuran untuk dibandingkan.')
    results = []
    for pair, members in pairs.items():
        if set(members) != {'manual', 'assisted'}:
            raise ValueError('Setiap pasangan memerlukan pengukuran manual dan assisted.')
        manual, assisted = members['manual'], members['assisted']
        if (manual['document_count'] != assisted['document_count']
                or manual['difficulty'] != assisted['difficulty']):
            raise ValueError('Jumlah dan tingkat kesulitan dokumen harus sebanding.')
        left, right = summarize_observation(manual), summarize_observation(assisted)
        if left['wall_seconds'] <= 0:
            raise ValueError('Waktu manual harus positif untuk menghitung efisiensi.')
        results.append({'pair_id': pair, 'document_count': manual['document_count'],
                        'manual': left, 'assisted': right,
                        'efficiency_percent': (left['wall_seconds'] - right['wall_seconds']) / left['wall_seconds'] * 100,
                        'time_saved_seconds': left['wall_seconds'] - right['wall_seconds']})
    return {'metric_version': 'workflow-events-v1', 'comparable_pairs': len(results), 'pairs': results,
            'interpretation': 'Wall time and measured officer work are separate; missing phases are unmeasured.'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    report = compare_workflows(json.loads(args.input.read_text()))
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(report, stream, indent=2)


if __name__ == '__main__':
    main()
