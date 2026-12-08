from datetime import datetime

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from database import Base
from models.factory import FactoryWorkOrder
from services.factory_management import work_orders


def test_explicit_owner_archives_do_not_fill_active_list_or_erase_history():
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as db:
        # Filtering must happen before the 100-row limit, or yesterday's
        # archived backlog can hide today's work even though it is retained.
        for index in range(101):
            db.add(FactoryWorkOrder(key=f'old:{index}', kind='daily', owner='producer',
                title='昨日未交付', acceptance='真实成片', status='cancelled',
                due_at=datetime(2026, 12, 7, 2),
                evidence={'owner_archived_at': '2026-12-08T08:00:00+00:00',
                          'owner_archive_day': '2026-12-07', 'done': 0, 'required': 1}))
        for key, status in [('today', 'blocked'), ('ordinary-cancel', 'cancelled')]:
            db.add(FactoryWorkOrder(key=key, kind='daily', owner='producer',
                title='保留的任务', acceptance='实际验收', status=status,
                due_at=datetime(2026, 12, 8, 2), evidence={}))
        db.commit()

        visible = work_orders(db, now=datetime(2026, 12, 8, 8))
        assert {row['key'] for row in visible} == {'today', 'ordinary-cancel'}
        assert next(row for row in visible if row['key'] == 'today')['overdue']
        assert db.query(FactoryWorkOrder).count() == 103
        archived = db.get(FactoryWorkOrder, 'old:0')
        assert archived.status == 'cancelled' and archived.evidence['done'] == 0
