from pathlib import Path
from types import SimpleNamespace
import pytest
from src.prototype import supervisor_dec09_demo_mail as mail
from src.prototype import supervisor_dec09_notification_context as n
from src.prototype.supervisor_dec09_demo_scope import create_demo_scope


def test_notification_context_isolated(tmp_path, monkeypatch):
    tmp_path.chmod(0o700)
    monkeypatch.setattr(mail, 'DEMO_ROOT', tmp_path)
    scope=create_demo_scope(tmp_path, mail.HOST)
    from src.prototype.supervisor_content import SupervisorBank
    from src.prototype.supervisor_synthetic_store import SupervisorSyntheticStore
    from src.prototype.supervisor_recruitment import RecruitmentLedger
    from src.prototype.supervisor_live_notifications import validate_link
    bank=SupervisorBank(Path.cwd()/'data'/'supervisor_20261111')
    store=SupervisorSyntheticStore(tmp_path,bank=bank,operational=True,live_block_randomization=True,live_scope=scope)
    ledger=RecruitmentLedger(tmp_path,live_scope=scope)
    from src.prototype.supervisor_mail_providers import MailRoute, MailDeliveryJournal
    key=tmp_path/'audit.key'; key.write_bytes(b'x'*32); key.chmod(0o600)
    def no_send(*args, **kwargs):
        pytest.fail('unexpected mail in notification validator test')
    route=mail.DemoRecipientRoute(MailRoute(sender=SimpleNamespace(send=no_send),
        provider='graph_application',sender_email=mail.SENDER,
        identifier='supervisor_demo',journal=MailDeliveryJournal(tmp_path/'audit.sqlite3',key)))
    binding=(scope,store,ledger,route,mail.HOST)
    link='https://'+mail.HOST+'/study/#fictional'
    assert not n.demo_notification_host_allowed(link,mail.HOST)
    with pytest.raises(ValueError):
        validate_link(link,mail.HOST)
    with n.notification_context(binding):
        assert n.demo_notification_host_allowed(link,mail.HOST)
        # Compare remaining native link validation with the normal production
        # host, rather than inventing the native token format.
        def outcome(url,host):
            try:
                validate_link(url,host)
            except ValueError as exc:
                return (False,str(exc))
            return (True,None)
        production='study.selfhealing-edu.fr'
        assert outcome(link,mail.HOST)==outcome(link.replace(mail.HOST,production),production)
        for bad in ('http://'+mail.HOST+'/study/', 'https://'+mail.HOST+'.invalid/study/', 'https://'+mail.HOST+'/control/', 'https://user@'+mail.HOST+'/study/', 'https://'+mail.HOST+':443/study/'):
            assert not n.demo_notification_host_allowed(bad,mail.HOST)
        assert not n.demo_notification_host_allowed(link,'study.selfhealing-edu.fr')
    assert not n.demo_notification_host_allowed(link,mail.HOST)
    with pytest.raises(ValueError):
        with n.notification_context((scope,store,ledger,object(),mail.HOST)):
            pass
    with pytest.raises(RuntimeError):
        with n.notification_context(binding):
            raise RuntimeError('fictional')
    assert not n.demo_notification_host_allowed(link,mail.HOST)
