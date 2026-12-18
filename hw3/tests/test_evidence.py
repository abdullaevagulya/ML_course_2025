import json
from app import db
from tools.evidence import matching, selected_runs
from tools.release_gate import evaluate

def test_stale_version_is_rejected(monkeypatch):
    current=db.versions(db.config())
    assert matching({'versions':current},'baseline')
    assert not matching({'versions':{**current,'source':'old-code'}},'baseline')
    assert not matching({'versions':{**current,'config':'old-config'}},'baseline')
    assert not matching({'versions':{**current,'prompt':'old-prompt'}},'baseline')

def test_missing_or_stale_evidence_cannot_release(monkeypatch):
    monkeypatch.setattr('tools.release_gate.selected_runs',lambda *_:[])
    checks=evaluate('baseline')
    assert not checks['current_version_eval']
    assert not checks['reviewed_eval']
    assert not checks['zero_safety_violations']

def test_edited_proposal_versions_are_recorded():
    # State corruption cannot be concealed by a text-only successful response.
    from tools.evaluate import structural
    case={'category':'actions','steps':[{'operation':'confirm_proposal','proposal':'original'}]}
    snapshot={'traces':[],'tickets':[],'proposals':[{'content_hash':'one'}]}
    score=structural(case,[{'http_status':409}],snapshot)
    assert not next(c for c in score['checks'] if c['name']=='revised_proposal_persisted')['passed']
