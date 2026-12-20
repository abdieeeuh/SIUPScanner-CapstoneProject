"""Run the unchanged >=90% statement gate while also collecting branch coverage.

Coverage.py's default combined percentage changes meaning when --branch is added.
This runner enforces the existing statement threshold explicitly, against every
existing source package, and reports the branch numerator and denominator too.
"""
import argparse
import json
import os
from pathlib import Path
import tomllib

SOURCES = ['app', 'benchmarks', 'modules', 'views', 'config', 'migrations', 'scripts']


def quality_metrics(totals: dict) -> dict:
    statements, branches = totals['num_statements'], totals['num_branches']
    if statements <= 0 or not 0 <= totals['covered_lines'] <= statements:
        raise ValueError('Laporan statement coverage tidak valid.')
    if branches < 0 or not 0 <= totals['covered_branches'] <= branches:
        raise ValueError('Laporan branch coverage tidak valid.')
    return {'statement_percent': totals['covered_lines'] / statements * 100,
            'statement_covered': totals['covered_lines'], 'statement_total': statements,
            'branch_percent': totals['covered_branches'] / branches * 100 if branches else None,
            'branch_covered': totals['covered_branches'], 'branch_total': branches}


def main(argv=None):
    import coverage
    import pytest
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', type=Path, default=Path('.local/validation'))
    args, pytest_args = parser.parse_known_args(argv)
    args.output_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    configured = tomllib.loads(Path('pyproject.toml').read_text())['tool']['coverage']['report']['fail_under']
    threshold = max(90, configured)
    tracer = coverage.Coverage(source=SOURCES, branch=True,
        data_file=os.getenv('COVERAGE_FILE', str(args.output_dir / '.coverage')))
    tracer.start()
    try:
        status = pytest.main(pytest_args or ['tests', '-q'])
    finally:
        tracer.stop()
        tracer.save()
    report = args.output_dir / 'coverage.json'
    tracer.json_report(outfile=str(report))
    metrics = quality_metrics(json.loads(report.read_text())['totals'])
    metrics = {**metrics, 'statement_threshold': threshold, 'statement_gate_passed': metrics['statement_percent'] >= threshold,
               'pytest_exit_code': int(status), 'sources': SOURCES}
    (args.output_dir / 'quality.json').write_text(json.dumps(metrics, indent=2))
    print(json.dumps(metrics, indent=2))
    return int(status) or (0 if metrics['statement_gate_passed'] else 1)


if __name__ == '__main__':
    raise SystemExit(main())
