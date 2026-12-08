from pathlib import Path
from unittest.mock import Mock
import json
import shutil
import socket
import sqlite3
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


def test_missing_test_sandbox_never_falls_back_to_host_execution(monkeypatch, tmp_path):
    monkeypatch.setattr(repair.shutil, 'which', lambda _: None)
    runner = Mock(); monkeypatch.setattr(repair, 'command', runner)
    with pytest.raises(ValueError, match='隔离测试'):
        repair.run_tests(tmp_path, ['test_generated.py'])
    runner.assert_not_called()


@pytest.mark.skipif(not shutil.which('bwrap'), reason='Linux isolated runner unavailable')
def test_generated_tests_cannot_read_host_files_env_or_reach_host_network(tmp_path, monkeypatch):
    tree = tmp_path / 'public'; (tree / 'backend').mkdir(parents=True)
    private = tmp_path / 'private-canary'; private.write_text('test-only-marker')
    monkeypatch.setenv('FACTORY_TEST_PRIVATE_MARKER', 'test-only-marker')
    test = tree / 'test_isolation.py'
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0)); listener.listen()
        port = listener.getsockname()[1]
        test.write_text(f'''import os, socket
from pathlib import Path
import pytest
def test_isolated():
    assert not Path({str(private)!r}).exists()
    assert 'FACTORY_TEST_PRIVATE_MARKER' not in os.environ
    assert not Path('/work/backend/.env').exists()
    assert not Path('/work/backend/distill.db').exists()
    with pytest.raises(OSError):
        Path('/work/test_isolation.py').write_text('changed')
    with pytest.raises(OSError):
        socket.create_connection(('127.0.0.1', {port}), timeout=0.3)
''')
        result = repair.run_tests(tree, ['test_isolation.py'])
    assert result.returncode == 0, result.stdout + result.stderr
    assert '1 passed' in result.stdout
    assert private.read_text() == 'test-only-marker'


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
        assert 'TypeError' in order.evidence['description']
        assert order.evidence['exception_diagnostics'] == {'exception_type': 'TypeError'}
        assert 'private-diagnostic-value' not in json.dumps(order.evidence)


def test_database_error_keeps_safe_lock_diagnosis_without_sql_or_parameter_values(tmp_path, monkeypatch):
    from sqlalchemy.exc import OperationalError
    engine = create_engine('sqlite://'); Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine); monkeypatch.setattr(repair, 'SessionLocal', sessions)
    target = tmp_path / 'lock-test.db'
    with sqlite3.connect(target, timeout=0) as first, sqlite3.connect(target, timeout=0) as second:
        first.execute('create table sample(value text)'); first.commit()
        first.execute('begin exclusive')
        try:
            second.execute('insert into sample values (?)', ('private-diagnostic-value',))
        except sqlite3.OperationalError as locked:
            wrapped = OperationalError('private-sql', {'private-key': 'private-diagnostic-value'}, locked)
            path = str(repair.ROOT / 'backend/services/factory_management.py')
            try:
                exec(compile('raise wrapped', path, 'exec'), {'wrapped': wrapped})
            except OperationalError as exc:
                repair.report_exception(exc, '管理巡检')
        finally:
            first.rollback()
    with sessions() as db:
        order = db.query(FactoryWorkOrder).one()
        data = order.evidence['exception_diagnostics']
        assert data['exception_type'] == data['original_exception_type'] == 'OperationalError'
        assert data['sqlite_errorcode'] == sqlite3.SQLITE_BUSY
        assert data['sqlite_category'] == 'SQLITE_BUSY'
        assert '锁竞争' in data['diagnosis']
        assert not any(private in json.dumps(order.evidence) for private in
                       ('private-sql', 'private-key', 'private-diagnostic-value', str(target)))


def test_empty_repair_preserves_specific_reason_and_never_applies_code(tmp_path, monkeypatch):
    from types import SimpleNamespace
    engine = create_engine('sqlite://'); Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine); monkeypatch.setattr(repair, 'SessionLocal', sessions)
    monkeypatch.setattr(repair, 'PRIVATE', tmp_path / 'repairs')
    monkeypatch.setattr(repair, 'ensure_memory_available', lambda: None)
    runner = Mock(side_effect=lambda args, *a, **kw: SimpleNamespace(
        stdout='a' * 40 if args[:2] == ['git', 'rev-parse'] else '', returncode=0))
    monkeypatch.setattr(repair, 'command', runner)
    model = Mock(return_value=({'reason': '需要核对持锁事务，不能凭调用位置猜测修改', 'edits': [],
                               'regression_test': ''}, {'input_tokens': 1, 'output_tokens': 1}))
    monkeypatch.setattr(repair, '_model', model)
    apply = Mock(); monkeypatch.setattr(repair, 'apply_edits', apply)
    with sessions() as db:
        order = repair.enqueue(db, key='lock-with-evidence', title='锁竞争', description='真实数据库异常',
                               paths=['backend/services/reference_watch.py'])
        order.evidence = {**order.evidence, 'exception_diagnostics': {'sqlite_category': 'SQLITE_BUSY'}}
        db.commit(); key = order.key
    with pytest.raises(ValueError, match='未形成可验证修复：需要核对持锁事务'):
        repair.repair(key)
    payload = model.call_args.args[1]
    assert payload['exception_diagnostics']['sqlite_category'] == 'SQLITE_BUSY'
    assert 'backend/models/factory.py:FactoryWorkOrder' in payload['read_only_dependencies']
    apply.assert_not_called()
    assert not any(call.args[0][:2] == ['git', 'worktree'] for call in runner.call_args_list)


def test_test_failure_is_corrected_once_then_stops_without_fake_completion(tmp_path, monkeypatch):
    engine = create_engine('sqlite://'); Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine); monkeypatch.setattr(repair, 'SessionLocal', sessions)
    enabled = tmp_path / 'opt-in.json'; enabled.write_text('{"enabled":true}')
    monkeypatch.setattr(repair, 'ENABLED', enabled)
    with sessions() as db:
        db.add(FactoryConfig(id=1, schedule_enabled=True)); db.commit()
        key = repair.enqueue(db, key='fails-tests', title='故障', description='实际错误', paths=['backend/services/reference_watch.py']).key
    def fail(identifier):
        with sessions() as db:
            row = db.get(FactoryWorkOrder, identifier)
            row.evidence = {**row.evidence, 'attempts': row.evidence.get('attempts', 0) + 1}; db.commit()
        raise repair.RepairValidationFailure('回归测试失败')
    failing = Mock(side_effect=fail); monkeypatch.setattr(repair, 'repair', failing)
    repair.tick()
    with sessions() as db:
        assert db.get(FactoryWorkOrder, key).status == 'pending'
    repair.tick(); repair.tick()
    assert failing.call_count == 2
    with sessions() as db:
        row = db.get(FactoryWorkOrder, key)
        assert row.status == 'blocked' and not row.evidence.get('pushed')


def test_management_fix_refreshes_only_affected_services(monkeypatch):
    from models.blogger import Blogger, BloggerWatch
    from types import SimpleNamespace
    engine = create_engine('sqlite://'); Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine); monkeypatch.setattr(repair, 'SessionLocal', sessions)
    with sessions() as db:
        key = repair.enqueue(db, key='management', title='统计修复', description='已修复', paths=['backend/services/factory_management.py']).key
        order = db.get(FactoryWorkOrder, key); order.status = 'awaiting_deployment'
        order.evidence = {**order.evidence, 'tests_passed': True, 'review': {'approved': True}, 'pushed': True, 'repair_commit': 'a' * 40}
        blogger = Blogger(name='正在分析的参考账号'); db.add(blogger); db.flush()
        db.add(BloggerWatch(blogger_id=blogger.id, enabled=True, status='analyzing')); db.commit()
    runner = Mock(return_value=SimpleNamespace(stdout='a' * 40)); monkeypatch.setattr(repair, 'command', runner)
    repair.deploy(key)
    assert runner.call_args_list[1].args[0] == ['systemctl', '--user', 'restart', 'short-video-ai-factory-api.service', 'short-video-ai-factory-operations.service']
    with sessions() as db:
        assert db.get(FactoryWorkOrder, key).status == 'completed'
