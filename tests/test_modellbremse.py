import json
from pathlib import Path
from types import SimpleNamespace
from seo_autopilot import abo_ki
from seo_autopilot.core.config import settings
from seo_autopilot.empfehlungen_umsetzen import PRUEF_MODELL


def test_content_and_publication_review_keep_different_models():
 assert 'sonnet' in settings.CLAUDE_MODEL
 assert PRUEF_MODELL=='opus'


def test_no_api_and_no_oneoff_session(monkeypatch):
 seen={}
 monkeypatch.setattr(abo_ki,'token',lambda:'test-token')
 monkeypatch.setattr(abo_ki,'CLAUDE_CLI',__file__)
 monkeypatch.setenv('ANTHROPIC_API_KEY','not-used')
 def run(args,**kw):
  seen.update(args=args,kw=kw)
  return SimpleNamespace(returncode=0,stdout=json.dumps({'type':'result','result':'Text','is_error':False}),stderr='')
 monkeypatch.setattr(abo_ki.subprocess,'run',run)
 assert abo_ki.fragen('synthetisch',modell='haiku')=='Text'
 assert seen['args'][seen['args'].index('--model')+1]=='haiku'
 assert '--no-session-persistence' in seen['args']
 assert 'ANTHROPIC_API_KEY' not in seen['kw']['env']
