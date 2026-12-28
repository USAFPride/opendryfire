import pytest
import uuid
from opendryfire.generic_session import GenericSession, save_record, load_record, list_records, delete_record, export_csv

def test_generic_round_lifecycle_and_records(tmp_path):
    now=[0.0]
    session=GenericSession('Neutral', 2, 1, lambda: now[0])
    session.start(); session.add_event()
    now[0]=2.1; session.tick()
    assert session.state=='waiting' and len(session.rounds)==1 and session.rounds[0].event_count==1
    session.add_event(); assert session.round_events==0
    now[0]=3.1; session.tick(); assert session.state=='running'
    session.add_event(); now[0]=4; record=session.stop()
    assert len(record.rounds)==2 and record.event_count==2 and record.elapsed_s==4
    save_record(record,tmp_path)
    assert load_record(record.id,tmp_path)==record
    assert list_records(tmp_path)==[record.id]
    export_csv([record],tmp_path/'export.csv')
    assert ',2,2' in (tmp_path/'export.csv').read_text()
    delete_record(record.id,tmp_path); assert list_records(tmp_path)==[]
    session.reset(); assert session.state=='idle' and not session.rounds
    with pytest.raises(ValueError): session.stop()


def test_malformed_generic_record_is_rejected_without_rewrite(tmp_path):
    identifier = str(uuid.uuid4())
    path = tmp_path / 'generic-sessions' / f'{identifier}.json'
    path.parent.mkdir()
    path.write_text('{broken', encoding='utf-8')
    assert list_records(tmp_path) == [identifier]
    with pytest.raises(ValueError): load_record(identifier, tmp_path)
    assert path.read_text(encoding='utf-8') == '{broken'
