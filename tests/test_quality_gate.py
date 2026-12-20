import pytest
from scripts.verify_quality import quality_metrics, SOURCES


def test_statement_gate_does_not_confuse_combined_or_branch_percent():
    result = quality_metrics({'covered_lines':95,'num_statements':100,'covered_branches':60,'num_branches':100})
    assert result['statement_percent'] == 95
    assert result['branch_percent'] == 60
    assert set(SOURCES) == {'app','benchmarks','modules','views','config','migrations','scripts'}


@pytest.mark.parametrize('statements,covered,branches,covered_branches', [(0,0,0,0),(1,2,2,1),(2,1,1,2)])
def test_invalid_coverage_fails_closed(statements,covered,branches,covered_branches):
    with pytest.raises(ValueError):
        quality_metrics({'covered_lines':covered,'num_statements':statements,'num_branches':branches,'covered_branches':covered_branches})
