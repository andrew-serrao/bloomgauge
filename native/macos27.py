"""macOS 27 and base rewards (Darkbloom 0.9.18, #1344): the native side of lib/macos27.ts.

Darkbloom now pays base rewards only on macOS 27 or later with Apple's App Attest; request pay is
unchanged, and Macs set up earlier below 27 keep serving with no base reward. BK Guardian's
verdict.outside names the cause: 'base-macos27' (macOS below 27, base rewards actually missing) or
'base-app-attest' (macOS 27 without App Attest). Spec: work/onboarding-2026-09-30/MACOS27.md.

BASE_REWARD_NOTICE_27 mirrors lib/macos27.ts (lib/macos27.test.mjs checks they agree): off until
a Mac on 26 or lower is confirmed to have lost base rewards. Here it changes only the menu bar's
line (menubar_glance): "Serving · no base reward below macOS 27" instead of "Not earning · not
counted". Nothing here restarts, nudges or writes anything.
"""

BASE_REWARD_NOTICE_27 = False

MACOS_FOR_BASE = 27
CODES = ('base-macos27', 'base-app-attest')
# lib/macos27.ts statusReason / appAttestReason: the reason after "Serving · " or "Idle · ".
STATUS_REASON = 'no base reward below macOS 27'
APP_ATTEST_REASON = 'no base reward'


def major_of(value):
    """'26.5' -> 26, 26 -> 26; anything else -> None (lib/macos27.ts majorOf)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if 0 < value < 1000 else None
    if isinstance(value, float):
        return int(value) if value.is_integer() and 0 < value < 1000 else None
    if not isinstance(value, str):
        return None
    head, *rest = value.strip().split('.')
    if not head.isdigit() or len(head) > 3 or len(rest) > 2:
        return None
    if any(not part.isdigit() or len(part) > 3 for part in rest):
        return None
    return int(head)


def outside_code(verdict):
    """verdict.outside's base-reward code, or None. Read defensively: Guardian's payload names it
    `code`; beta 54's outside lines name it `reason`."""
    outside = verdict.get('outside') if isinstance(verdict, dict) else None
    if not isinstance(outside, dict):
        return None
    for key in ('code', 'reason'):
        code = outside.get(key)
        if isinstance(code, str) and code in CODES:
            if code == 'base-macos27':
                for name in ('macOS', 'version', 'osVersion', 'osMajor', 'major'):
                    major = major_of(outside.get(name))
                    if major is not None:
                        if major >= MACOS_FOR_BASE:
                            return None  # a version of 27 or later contradicts the code
                        break
            return code
    return None


def status_reason(verdict, enabled=None):
    """The menu bar's reason words for a base reward Darkbloom isn't paying because of macOS or
    App Attest, or None (the switch off, or no such code)."""
    if not (BASE_REWARD_NOTICE_27 if enabled is None else enabled):
        return None
    code = outside_code(verdict)
    if code == 'base-macos27':
        return STATUS_REASON
    if code == 'base-app-attest':
        return APP_ATTEST_REASON
    return None
