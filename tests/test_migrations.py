import pytest
from migrations.migrate import validate_identifier, upgrade_columns


def test_identifier_rejects_injection():
    for value in ('db`; DROP DATABASE x;--', 'a b', '', '../db'):
        with pytest.raises(ValueError):
            validate_identifier(value)
    assert validate_identifier('arsip_vision') == 'arsip_vision'


def test_columns_non_destructive():
    statements=[]
    class Cursor:
        def execute(self,sql,*args): statements.append(sql)
        def fetchall(self): return [{'Field':'id'}, {'Field':'google_form_officer'}]
    upgrade_columns(Cursor(),'users',{'google_form_officer':'VARCHAR(150) NULL','must_change_password':'TINYINT DEFAULT 0'})
    assert len([s for s in statements if 'ALTER' in s]) == 1
    assert not any('DROP' in s or 'DELETE' in s for s in statements)
