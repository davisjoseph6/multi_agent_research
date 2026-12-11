"""Proposed release policy. Only load an index AFTER institutional verification.
No fixed software enrollment ceiling; the authenticated scope controls enrollment.
Absent expanded authority, preserve the original internal-only, 250-person scope.
"""
from dataclasses import dataclass
from pathlib import Path
import json
import re

SUPERVISOR = 'yaacoub@aivancity.ai'
DPO = 'dpo@aivancity.ai'
ACCEPTANCE_ROOT = Path('/var/lib/ijcai-supervisor-acceptance')
EMAIL = re.compile(r'[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,63}\Z')
REWARD_EN = 'AI points may be awarded at the end of the study.'
REWARD_FR = 'Des AI points pourront éventuellement être attribués à la fin de l’étude.'

def address(email):
    if type(email) is not str or len(email)>254 or not EMAIL.fullmatch(email):
        raise ValueError('valid email required')
    return email.casefold()

def internal(email):
    a=address(email)
    return a.endswith('@aivancity.education') or a==SUPERVISOR

@dataclass(frozen=True)
class Scope:
    enrollment_limit: int | None = 250
    external: bool = False
    acceptance_only: bool = False
    def __post_init__(self):
        if self.enrollment_limit is not None and (type(self.enrollment_limit) is not int or self.enrollment_limit<1):
            raise ValueError('invalid authorized enrollment limit')
        if type(self.external) is not bool or type(self.acceptance_only) is not bool:
            raise ValueError('explicit boolean scope required')
        if self.acceptance_only and (self.external or self.enrollment_limit!=1):
            raise ValueError('acceptance environment must allow only one supervisor')
    def category(self,email):
        a=address(email)
        if self.acceptance_only:
            if a!=SUPERVISOR:raise ValueError('acceptance environment restricted to supervisor')
            return 'school'
        if a==SUPERVISOR:raise ValueError('supervisor acceptance requires isolated environment')
        if internal(a):return 'school'
        if not self.external:raise ValueError('external enrollment not authorized')
        return 'external'
    def bind_root(self,root):
        if (Path(root).resolve()==ACCEPTANCE_ROOT)!=self.acceptance_only:
            raise ValueError('acceptance scope and private state directory must match')
        return self

def from_verified_index(index,root):
    """The caller must have authenticated these exact index bytes first."""
    if type(index) is not dict:raise ValueError('invalid release index')
    if 'participant_scope' not in index:return Scope().bind_root(root)
    raw=index['participant_scope']
    if type(raw) is not dict or set(raw)!={'enrollment_limit','external','acceptance_only'}:
        raise ValueError('complete authorized scope required')
    return Scope(**raw).bind_root(root)

def load_after_verification(index_path,root):
    return _dec10_configured_scope(from_verified_index(json.loads(Path(index_path).read_text()),root))

def revised_consent(language,email,legacy_required,school_version,external_version):
    statements,optional=legacy_required(language)
    eligible=internal(email)
    copy=list(statements)
    if eligible:
        copy[4]=('I understand that AI points may be awarded at the end of the study.' if language=='en' else 'comprendre que des AI points pourront éventuellement être attribués à la fin de l’étude ;')
    else:del copy[4]
    return tuple(copy),optional,school_version if eligible else external_version,eligible

def debrief(language,email_is_internal):
    if language=='en':
        text='Thank you for taking part. Three quiz versions were compared: adaptive recovery, greedy selection and a fixed sequence. Your assignment was not disclosed during the study.'
        reward=REWARD_EN
        tail=' For your rights, contact '+DPO+'. For study results, contact the researcher listed in the information sheet.'
    elif language=='fr':
        text='Merci de votre participation. Trois parcours ont été comparés : remédiation adaptative, sélection gloutonne et séquence fixe. Votre affectation ne vous a pas été révélée pendant l’étude.'
        reward=REWARD_FR
        tail=' Pour vos droits, contactez '+DPO+'. Pour les résultats, contactez le responsable indiqué dans la notice.'
    else:raise ValueError('invalid language')
    return text+(' '+reward if email_is_internal else '')+tail


# DEC10_EXPLICIT_GENERAL_LIVE_SCOPE_V2
# This changes eligibility only for an already loaded school-only release scope.
# It is not a release authorization, consent override, or mail authorization.
class GeneralLiveScope(Scope):
    __slots__ = ()

    def category(self, email):
        if (self.external is False and self.acceptance_only is False and
                self.enrollment_limit == 250 and isinstance(email, str) and
                email.casefold() == "yaacoub@aivancity.ai"):
            return "school"
        return super().category(email)


def configure_general_live_scope(scope, *, enabled="0", host=""):
    """Keep every legacy scope unchanged unless the operator opts in explicitly."""
    if enabled == "0":
        return scope
    if enabled != "1":
        raise ValueError("Invalid GENERAL LIVE email exception configuration")
    if (type(scope) is not Scope or scope.external is not False or
            scope.acceptance_only is not False or type(scope.enrollment_limit) is not int or
            scope.enrollment_limit != 250 or host != "study.selfhealing-edu.fr"):
        raise ValueError("GENERAL LIVE exception requires the ordinary school-only scope and canonical host")
    # Do not silently drop extra scope data if the native scope evolves.
    from dataclasses import fields, is_dataclass
    from inspect import signature
    expected = {"enrollment_limit", "external", "acceptance_only"}
    names = ({f.name for f in fields(scope)} if is_dataclass(scope)
             else set(signature(Scope).parameters))
    if names != expected:
        raise ValueError("Unexpected native scope fields; explicit review required")
    result = GeneralLiveScope(scope.enrollment_limit, scope.external, scope.acceptance_only)
    if hasattr(scope, "__dict__") and vars(scope) != vars(result):
        raise ValueError("Native scope has additional instance data; explicit review required")
    return result


def _dec10_configured_scope(scope):
    import os
    return configure_general_live_scope(
        scope, enabled=os.environ.get("SUPERVISOR_GENERAL_LIVE_PI_EXCEPTION", "0"),
        host=os.environ.get("SUPERVISOR_VPS_HOST", ""))
