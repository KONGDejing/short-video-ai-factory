from pathlib import Path
from unittest.mock import Mock
import json
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from database import Base
from models.factory import FactoryConfig, FactoryWorkOrder
from services import factory_code_repair as repair


def test_model_cannot_edit_credentials_security_gate_or_other_files():
    allowed = ['backend/services/factory_management.py']
    for path in ('../backend/.env', 'backend/.env', 'scripts/guard_private_commit.py',
                 'backend/services/creator_connector.py', 'backend/tests/test_factory_management.py'):
        with pytest.raises(ValueError):
            repair.validate_edits([{'path': path, 'old': 'x', 'new': 'y'}], allowed)


def test_patch_will_not_overwrite_changed_or_ambiguous_code(tmp_path):
    path = 'backend/services/factory_management.py'
    target = tmp_path / path; target.parent.mkdir(parents=True); target.write_text('old\nold\n')
    with pytest.raises(ValueError, match='不唯一'):
        repair.apply_edits(tmp_path, [{'path': path, 'old': 'old', 'new': 'fixed'}])
    assert target.read_text() == 'old\nold\n'
    target.write_text('someone else already fixed it')
    with pytest.raises(ValueError, match='已经变化'):
        repair.apply_edits(tmp_path, [{'path': path, 'old': 'old', 'new': 'fixed'}])
    assert target.read_text() == 'someone else already fixed it'


def test_incident_is_deduplicated_and_standby_never_calls_model(tmp_path, monkeypatch):
    engine = create_engine('sqlite://'); Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine)
    monkeypatch.setattr(repair, 'SessionLocal', sessions)
    enabled = tmp_path / 'local-opt-in.json'; enabled.write_text(json.dumps({'enabled': True}))
    monkeypatch.setattr(repair, 'ENABLED', enabled)
    model = Mock(); monkeypatch.setattr(repair, '_model', model)
    with sessions() as db:
        db.add(FactoryConfig(id=1, schedule_enabled=False)); db.commit()
        a = repair.enqueue(db, key='one-fault', title='故障', description='已复现', paths=['backend/services/reference_watch.py'])
        b = repair.enqueue(db, key='one-fault', title='重复报警', description='重复', paths=['backend/services/reference_watch.py'])
        assert a.key == b.key and db.query(FactoryWorkOrder).count() == 1
    repair.tick(); model.assert_not_called()


def test_exception_ticket_does_not_expose_private_exception_parameters(tmp_path, monkeypatch):
    engine = create_engine('sqlite://'); Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine); monkeypatch.setattr(repair, 'SessionLocal', sessions)
    path = str(repair.ROOT / 'backend/services/reference_watch.py')
    try:
        exec(compile("raise TypeError('private-diagnostic-value')", path, 'exec'))
    except TypeError as exc:
        repair.report_exception(exc, '对标巡检')
    with sessions() as db:
        order = db.query(FactoryWorkOrder).one()
        assert 'TypeError' in order.title and 'reference_watch.py' in order.evidence['description']
        assert 'private-diagnostic-value' not in json.dumps(order.evidence)
