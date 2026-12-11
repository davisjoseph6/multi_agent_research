from datetime import timedelta
from types import SimpleNamespace
import inspect
import pytest
from src.prototype import supervisor_dec09_demo_mail as mail
from src.prototype.supervisor_dec09_demo_scope import DemoScope, create_demo_scope, session_interval
from src.prototype.supervisor_live_scope import Scope
from src.prototype.supervisor_synthetic_store import SupervisorSyntheticStore


def test_exact_demo_recipient_and_native_limit(tmp_path, monkeypatch):
    tmp_path.chmod(0o700)
    monkeypatch.setattr(mail, 'DEMO_ROOT', tmp_path)
    scope = create_demo_scope(tmp_path, mail.HOST)
    assert isinstance(scope, Scope)
    assert scope.enrollment_limit == 1
    assert scope.external is False
    assert scope.acceptance_only is False
    assert scope.category(mail.RECIPIENT) == 'school'
    for recipient in ('fictional@aivancity.education', 'other@aivancity.ai', 'x@example.org', None):
        with pytest.raises((ValueError, TypeError)):
            scope.category(recipient)


def test_demo_timing_only_in_exact_private_root(tmp_path, monkeypatch):
    tmp_path.chmod(0o700)
    monkeypatch.setattr(mail, 'DEMO_ROOT', tmp_path)
    scope = create_demo_scope(tmp_path, mail.HOST)
    ordinary = timedelta(hours=72)
    store = SimpleNamespace(**{'folder': tmp_path, 'live_scope': scope})
    assert session_interval(store, ordinary) == timedelta(seconds=60)
    for other in (None, Scope(250, False, False), Scope(1, False, True)):
        assert session_interval(SimpleNamespace(**{'folder': tmp_path, 'live_scope': other}), ordinary) == ordinary
    with pytest.raises(ValueError):
        create_demo_scope(tmp_path, 'study.selfhealing-edu.fr')
    with pytest.raises(ValueError):
        session_interval(SimpleNamespace(**{'folder': tmp_path/'wrong', 'live_scope': scope}), ordinary)
    tmp_path.chmod(0o755)
    with pytest.raises(ValueError):
        session_interval(store, ordinary)


def test_native_store_references_interval_guard():
    assert '_dec09_session_interval(self,' in inspect.getsource(SupervisorSyntheticStore)
