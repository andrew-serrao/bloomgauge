"""Guardian G11 (WP2): the shadow loop's runtime (G11-SHADOW-LOOP-DESIGN.md §1, §7, §8, §9).

It can't act (an AST deny-list, and a tripwire that fails any command, network call, notice or
read-only-looking write made while any of its code runs on a simulated Mac), it writes only its
own rows in batches, it compares what it would do with what live did, and it turns itself off
when slow or failing. Nothing here touches ~/.darkbloom, the Keychain, the network or the app's
real data.
Set GUARDIAN_SHADOW_TIMING=1 to print the measured step timing.
"""

import ast
import json
import os
import pathlib
import plistlib
import random
import re
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from types import SimpleNamespace
from unittest import mock

import alerts
import fake_darkbloom
import guardian_budget
import guardian_modes
import guardian_shadow as gs
import guardian_shadow_plan as gsp
import guardian_verdict
import notify_settings
import optimizer
import optimizer_store
import support_reports
import web_push
from fake_darkbloom import GEMMA, QWEN, user_mac
from history import History
from test_guardian_shadow_plan import NOW, closed, earning, put, unloaded
from test_guardian_shadow_plan import BENB_START, benb
from test_remote import RemoteHTTPBase

NATIVE = pathlib.Path(__file__).resolve().parent
PLAN_GEMMA = 'gemma-4-26b'  # the plan tests' model id
MIN = 60


# ---- helpers ------------------------------------------------------------------------------------


def verdict_of(mac):
    """A verdict source from the fake coordinator (the WP3 harness has its own FakeVerdict)."""
    db = mac.darkbloom

    def source(now):
        ready = db.earning_ready(now)
        paid = [t for t in db.paid[-500:] if now - 900 < t <= now]
        code = 'earning' if ready and paid else 'base_only' if ready else 'not_eligible'
        return {
            'at': now - 10,
            'code': code,
            'since': now - 600,
            'minutes': 10,
            'missedEpochs': 0 if ready else 2,
            'reasons': [],
            'lastJobAt': max(paid) if paid else None,
            'lastBaseAt': now - 100 if ready else None,
            'demand': {'present': True, 'held': True},
            'peers': {'busy': False, 'quietSeconds': 0},
        }

    return source


def managed_mac(**changes):
    """A Mac with Darkbloom serving gemma under the manager, the restart budget attached."""
    mac = user_mac(models=[GEMMA], preload=[GEMMA], traffic_seconds=10, **changes)
    mac.restart_budget = True
    mac.launch()
    mac.run(120)
    mac.ui_on()
    assert mac.run(1200, until=mac.holding), mac.app.detail
    return mac


def attach_to(mac, **kwargs):
    collector = SimpleNamespace(optimizer=mac.app, history=mac.history, home=mac.home)
    kwargs.setdefault('verdict_source', verdict_of(mac))
    return gs.attach(collector, clock=mac.clock.time, **kwargs)


def run_with(mac, loop, seconds, step=15):
    """The Mac's loops and G11's thread, interleaved on the virtual clock."""
    results = []
    end = mac.clock.now + seconds
    while mac.clock.now < end:
        mac.run(step, step=step)
        result = loop.step(mac.clock.now)
        loop.maybe_flush(mac.clock.now)
        if result is not None:
            results.append(result)
    return results


def rows(history, where='1=1', args=()):
    history.db.commit()
    cursor = history.db.execute('SELECT * FROM guardian_shadow WHERE %s ORDER BY id' % where, args)
    return [dict(r) for r in cursor.fetchall()]


class Script:
    """A ShadowLoop whose plan inputs the test writes (guardian_shadow_plan's contract), to
    check matching, categories, rows and the switches without a simulated Mac."""

    def __init__(self, now=NOW, data_dir=None):
        self.now = now
        self.history = History(':memory:')
        home = pathlib.Path('/nonexistent-g11-home')
        collector = SimpleNamespace(
            optimizer=SimpleNamespace(home=home), history=self.history, home=home
        )
        self.loop = gs.ShadowLoop(collector, lambda now: None, lambda: self.now, data_dir)
        self.inputs = None
        self.live = []
        self.loop.gather = self.gather

    def gather(self, now):
        inputs = json.loads(json.dumps(self.inputs))
        inputs['now'] = now
        inputs['live'] = self.live + list(self.loop.injected)
        self.live = []
        return inputs, {'cursors': dict(self.loop.cursors), 'stall': [], 'good': []}

    def step(self, inputs, live=(), at=None):
        self.now = at if at is not None else self.now
        self.inputs = inputs
        self.live = list(live)
        return self.loop.step(self.now)

    def rows(self, where='1=1', args=()):
        self.loop.flush(self.now)
        return rows(self.history, where, args)


def live(action, at, who='manager.idle', kind='recovery', target=(PLAN_GEMMA,)):
    return {'at': at, 'action': action, 'target': list(target), 'who': who, 'kind': kind}


def shifted(builder, at, **changes):
    inputs = builder(at)
    return put(inputs, **changes) if changes else inputs


# ---- it can't act (§1 rule 1, §9) ----------------------------------------------------------------

BANNED_IMPORTS = {
    'subprocess', 'urllib', 'http', 'socket', 'ssl', 'requests', 'ftplib', 'smtplib', 'asyncio',
    'multiprocessing', 'ctypes', 'webbrowser', 'telnetlib', 'pty', 'shutil', 'web_push',
    'alerts', 'stall_control', 'prewarm', 'provider_control', 'manual_selection',
}  # fmt: skip
# Calls that send a command, notify, run launchctl or a process, read the Keychain, or write
# another module's state while looking read-only (§1 rule 2). A method of G11's own (self.x)
# may share a name.
BANNED_CALLS = {
    'command', 'perform_prewarm', 'purge_before_load', 'clear_file_cache', 'bootstrap_service',
    'service_disabled', 'service_loaded', 'guardian_check', 'guardian_purge', 'guardian_hold',
    'save', 'self_route', 'api_key', 'keychain', 'event', 'enqueue_notice', 'enqueue_switch',
    'enqueue_payload', 'notify', 'send', 'send_pending', 'queue_mac', 'deliver', 'admit',
    'check', 'decide', 'purge', 'drain_record', 'repairable', 'stuck_owner', 'stuck', 'health',
    'current', 'analyze', 'evaluate', 'observations', 'home', 'dispatch', 'restore',
    'permission_status', 'cache_permission', 'read_options', 'read_agent', 'read_state',
    'prewarm_reason', 'candidates', 'selection_budget', 'config_reserve', 'cache', 'record',
    'record_decision', 'tick', 'observe', 'refresh', 'loop', 'watchdog_update',
    'settlement_offset', 'quiet_until', 'clock_tick', 'note_drain', 'owe', 'nudge',
    'start_nudge', 'Popen', 'run', 'urlopen', 'build_opener', 'system', 'popen', 'Alerts',
    'WebPush', 'open', 'unlink', 'rmdir', 'rmtree', 'rename', 'write_text', 'write_bytes',
    'mkdir', 'touch', 'kill', 'network_evidence', 'own_windows', 'benchmark', 'saved', 'get',
}  # fmt: skip
# Builtins that reach an attribute or code by a name the scan can't see, or write one.
DYNAMIC_CALLS = {
    'setattr', 'delattr', 'eval', 'exec', 'compile', '__import__', 'vars', 'globals', 'locals',
    'methodcaller', 'attrgetter', 'import_module',
}  # fmt: skip
# Attribute reads that share a banned name but are data, never called (receiver, name): the
# collector's and the optimizer's home folder (a Path), and guardian_modes.Guardian.current
# (its latest decide() result, deep-copied under the optimizer's lock).
DATA_ATTRIBUTES = {('collector', 'home'), ('self.o', 'home'), ('guardian', 'current')}
# getattr with a name from a loop: (receiver, loop variable, the tuple it walks).
DYNAMIC_GETATTR = {('mc', 'k'): 'CONTROL_KEYS'}
# A statement that writes SQL (any case) and the table or index it writes.
WRITES = re.compile(
    r'\b(?:insert\s+(?:or\s+\w+\s+)?into|replace\s+into|update\s+(?:or\s+\w+\s+)?(?=\S+\s+set\b)'
    r'|delete\s+from|create\s+(?:temp(?:orary)?\s+|unique\s+)?(?:table|index|trigger|view)\s+'
    r'(?:if\s+not\s+exists\s+)?|drop\s+(?:table|index|trigger|view)\s+(?:if\s+exists\s+)?'
    r'|alter\s+table|(?:at|de)tach\s+database|vacuum\b|reindex\b|pragma\s+\w+\s*=)\s*([\w"`\[]*)',
    re.I,
)
CACHE_WRITE = 'INSERT OR REPLACE INTO cache VALUES(?,?,?)'


def self_attributes(tree):
    """{name: [assigned values]} for every `self.name = value` in the file."""
    out = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                for t in ast.walk(target):
                    if (
                        isinstance(t, ast.Attribute)
                        and isinstance(t.ctx, ast.Store)
                        and isinstance(t.value, ast.Name)
                        and t.value.id == 'self'
                    ):
                        out.setdefault(t.attr, []).append(node.value)
    return out


def dict_guard(value):
    """`x if isinstance(x, dict) else …`: a dict whatever x was."""
    test = value.test if isinstance(value, ast.IfExp) else None
    return (
        isinstance(test, ast.Call)
        and isinstance(test.func, ast.Name)
        and test.func.id == 'isinstance'
        and len(test.args) == 2
        and ast.unparse(test.args[1]) in ('dict', '(dict,)')
    )


def deny_list_hits(source):
    """[(line, what)] for every way the source could reach a banned method (§1 rules 1-2):
    - a call of a banned name that isn't the module's own function;
    - any read of a banned attribute, called or not (a method passed by reference, as
      `self.guarded('x', self.o.save)` would), except G11's own methods and attributes
      (`self.name`) and DATA_ATTRIBUTES;
    - getattr/hasattr of a banned name, or of a name the scan can't see (DYNAMIC_GETATTR
      aside), and setattr, eval and the like;
    - `.get(...)` on anything but data: os.environ, a module constant, a subscript, `x or {}`,
      another .get's result, G11's own data attributes, or a local whose latest assignment
      isn't another object's attribute or a getattr (NotificationSettings.get writes).
      Parameters count as data; the tripwire checks what they are at run time."""
    tree = ast.parse(source)
    methods = {
        n.name
        for c in ast.walk(tree)
        if isinstance(c, ast.ClassDef)
        for n in c.body
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    module = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
    assigned = self_attributes(tree)

    def other_object(value, scope, line, depth=0):
        """True when `value` is (or may be) another module's object, not data."""
        if depth > 4:
            return False
        if isinstance(value, ast.Attribute):
            return not (isinstance(value.value, ast.Name) and value.value.id == 'self') or (
                value.attr in handles
            )
        if isinstance(value, ast.Call) and isinstance(value.func, ast.Name):
            return value.func.id == 'getattr'
        if isinstance(value, ast.Name):
            return bound_to_object(value.id, scope, line, depth + 1)
        if isinstance(value, ast.BoolOp):
            return any(other_object(v, scope, line, depth + 1) for v in value.values)
        if isinstance(value, ast.IfExp) and not dict_guard(value):
            return other_object(value.body, scope, line, depth + 1) or other_object(
                value.orelse, scope, line, depth + 1
            )
        return False

    def bound_to_object(name, scope, line, depth=0):
        latest = None
        for n in ast.walk(scope) if scope is not None else ():
            if isinstance(n, ast.Assign) and n.lineno < line:
                if any(isinstance(t, ast.Name) and t.id == name for t in n.targets):
                    latest = n if latest is None or n.lineno > latest.lineno else latest
            elif isinstance(n, ast.NamedExpr) and n.target.id == name and n.lineno <= line:
                latest = n if latest is None or n.lineno > latest.lineno else latest
        return latest is not None and other_object(latest.value, scope, line, depth)

    # G11's own attributes that hold the app's objects (self.c, self.o, self.h): not data.
    def root(value):
        while True:
            if isinstance(value, ast.BoolOp):
                value = value.values[0]
            elif isinstance(value, ast.Call) and getattr(value.func, 'id', None) == 'getattr':
                value = value.args[0]
            elif isinstance(value, ast.Attribute):
                if isinstance(value.value, ast.Name) and value.value.id == 'self':
                    return 'self.' + value.attr
                value = value.value
            else:
                return value.id if isinstance(value, ast.Name) else None

    handles, grown = set(), True
    while grown:
        before = len(handles)
        handles |= {
            name
            for name, values in assigned.items()
            if any(root(v) in {'collector'} | {'self.' + h for h in handles} for v in values)
        }
        grown = len(handles) > before
    data = set(assigned) - handles
    functions = [
        n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]

    def scope_of(node):
        inside = [f for f in functions if f.lineno <= node.lineno <= f.end_lineno]
        return max(inside, key=lambda f: f.lineno) if inside else None

    called = {id(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}
    bad = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            name = node.func.id
            if name in BANNED_CALLS and name not in module:
                bad.append((node.lineno, name))
            elif name in DYNAMIC_CALLS:
                bad.append((node.lineno, name))
            elif name in ('getattr', 'hasattr') and len(node.args) >= 2:
                receiver, attr = ast.unparse(node.args[0]), node.args[1]
                if isinstance(attr, ast.Constant) and isinstance(attr.value, str):
                    if attr.value in BANNED_CALLS and (receiver, attr.value) not in DATA_ATTRIBUTES:
                        bad.append((node.lineno, 'getattr %s.%s' % (receiver, attr.value)))
                elif (receiver, ast.unparse(attr)) not in DYNAMIC_GETATTR:
                    bad.append((node.lineno, 'getattr %s by a name' % receiver))
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr in DYNAMIC_CALLS and ast.unparse(node.func.value) != 're':
                bad.append((node.lineno, node.func.attr))
        if not (isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load)):
            continue
        receiver = node.value
        text = ast.unparse(receiver)
        mine = isinstance(receiver, ast.Name) and receiver.id == 'self'
        if node.attr == 'get':
            if id(node) not in called or text == 'os.environ':
                continue
            if isinstance(receiver, ast.Name):
                if not receiver.id.isupper() and bound_to_object(
                    receiver.id, scope_of(node), node.lineno
                ):
                    bad.append((node.lineno, '%s.get' % text))
            elif isinstance(receiver, ast.Attribute):
                own = isinstance(receiver.value, ast.Name) and receiver.value.id == 'self'
                if not (own and receiver.attr in data) and not receiver.attr.isupper():
                    bad.append((node.lineno, '%s.get' % text))
            elif isinstance(receiver, ast.Call):
                if getattr(receiver.func, 'attr', None) != 'get':
                    bad.append((node.lineno, '%s.get' % text))
            elif not isinstance(receiver, (ast.Subscript, ast.Dict, ast.BoolOp)):
                bad.append((node.lineno, '%s.get' % text))
        elif node.attr in BANNED_CALLS:
            if mine and (node.attr in methods or node.attr in data):
                continue
            if (text, node.attr) in DATA_ATTRIBUTES and id(node) not in called:
                continue
            bad.append((node.lineno, '%s.%s' % (text, node.attr)))
    return bad


def write_hits(source):
    """[(line, statement)] for SQL (any case) that writes anything but G11's own table and
    index, or the one cache row (CACHE_WRITE, under KEY)."""
    bad = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            for match in WRITES.finditer(node.value):
                target = match.group(1).strip('"`[').lower()
                if target.startswith('guardian_shadow') or node.value.strip() == CACHE_WRITE:
                    continue
                bad.append((node.lineno, match.group(0).strip()))
    return bad


class CannotActTests(unittest.TestCase):
    def source(self, name):
        return (NATIVE / name).read_text(encoding='utf-8')

    def tree(self, name):
        return ast.parse(self.source(name))

    def test_no_module_that_could_act_is_imported(self):
        for name in ('guardian_shadow.py', 'guardian_shadow_plan.py'):
            imported = set()
            for node in ast.walk(self.tree(name)):
                if isinstance(node, ast.Import):
                    imported |= {a.name.split('.')[0] for a in node.names}
                elif isinstance(node, ast.ImportFrom):
                    imported.add((node.module or '').split('.')[0])
            self.assertEqual(imported & (BANNED_IMPORTS | {'importlib', 'operator'}), set(), name)

    def test_no_call_that_acts_or_writes_elsewhere(self):
        """The deny-list (§1 rules 1-3): no command, launchctl, Keychain, notice, file write or
        a method that looks read-only but writes, whether called, passed by reference, reached
        by getattr, or a non-dict `.get` (deny_list_hits)."""
        for name in ('guardian_shadow.py', 'guardian_shadow_plan.py'):
            self.assertEqual(deny_list_hits(self.source(name)), [], name)
        self.assertEqual(set(gs.CONTROL_KEYS) & BANNED_CALLS, set())  # DYNAMIC_GETATTR's names

    def test_the_deny_list_catches_what_it_names(self):
        """Review S1: each of these, planted in G11's source, fails the scan (the reviewer's
        three first). The clean source passes."""
        text = self.source('guardian_shadow.py')
        anchor = '    def refresh(self, now):\n'
        self.assertIn(anchor, text)
        planted = {
            'self.c.notify_settings.get()': 'self.c.notify_settings.get',
            "self.guarded('x', self.o.save)": 'self.o.save',
            "getattr(self.o, 'command')": 'getattr self.o.command',
            "settings = self.c.notify_settings\n        settings.get()": 'settings.get',
            "found = getattr(self.c, 'notify_settings', None)\n        found.get()": 'found.get',
            'self.o.get()': 'self.o.get',
            'self.o.manager.home()': 'self.o.manager.home',
            'callback = self.o.manager.drain_record': 'self.o.manager.drain_record',
            "getattr(self.o, 'com' + 'mand')": 'getattr self.o by a name',
            "setattr(self.o, 'state', {})": 'setattr',
            'self.o.home()': 'self.o.home',
            "guardian_modes.Guardian.tick(None)": 'guardian_modes.Guardian.tick',
        }
        for line, expected in planted.items():
            changed = text.replace(anchor, anchor + '        %s\n' % line, 1)
            found = [what for _, what in deny_list_hits(changed)]
            self.assertIn(expected, found, line)
        for statement in (
            "'update cache set data=? where key=?'",
            "'Delete From opt_events'",
            "'INSERT INTO guardian_decisions VALUES(?)'",
            "'insert or replace into cache values(?,?,?)'",
            "'drop table guardian_shadow_x; drop table cache'",
        ):
            changed = text.replace(anchor, anchor + '        %s\n' % statement, 1)
            self.assertTrue(write_hits(changed), statement)
        self.assertEqual(deny_list_hits(text), [])

    def test_its_only_writes_are_its_own_table_and_cache_key(self):
        """§1 rule 3: every statement that writes (any case) names guardian_shadow, or is the
        one cache row under KEY (the history cache's `INSERT OR REPLACE INTO cache` with
        guardian-shadow-v1). Its reads go through read_db with a SELECT, and executescript
        only runs its own TABLE_SQL. The plan writes nothing."""
        text = self.source('guardian_shadow.py')
        self.assertEqual(write_hits(text), [])
        self.assertEqual(write_hits(self.source('guardian_shadow_plan.py')), [])
        self.assertIn(CACHE_WRITE, text)
        cache_row = "'INSERT OR REPLACE INTO cache VALUES(?,?,?)', (KEY, now, dumps(state))"
        self.assertIn(cache_row, text)
        self.assertEqual(text.count("INTO cache"), 1)
        self.assertEqual(gs.KEY, 'guardian-shadow-v1')
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                if node.func.attr == 'read_db':
                    sql = node.args[0]
                    while isinstance(sql, ast.BinOp):  # 'SELECT … %s' % (…)
                        sql = sql.left
                    self.assertIsInstance(sql, ast.Constant, node.lineno)
                    self.assertRegex(sql.value, r'(?i)^\s*select\b', node.lineno)
                elif node.func.attr == 'executescript':
                    self.assertEqual(ast.unparse(node.args[0]), 'TABLE_SQL', node.lineno)
        self.assertFalse(re.search(r'(?i)\b(?:INSERT|UPDATE|DELETE)\b', gs.TABLE_SQL))

    def test_the_release_switch_is_a_literal(self):
        tree = self.tree('guardian_shadow.py')
        found = [
            node.value
            for node in ast.walk(tree)
            if isinstance(node, ast.Assign)
            and any(getattr(t, 'id', None) == 'SHADOW_RELEASE_ENABLED' for t in node.targets)
        ]
        self.assertEqual(len(found), 1)
        self.assertIsInstance(found[0], ast.Constant)
        self.assertIsInstance(found[0].value, bool)  # one literal, flipped by BK Main per release
        self.assertIs(gs.SHADOW_RELEASE_ENABLED, found[0].value)


class Tripwire:
    """Anything that acts, sends or writes another module's state raises while G11's code runs
    on this thread (gs.stepping(): any of its entry points, not only a step); the app's own
    loops call them as usual."""

    TARGETS = [
        (subprocess, 'run'),
        (subprocess.Popen, '__init__'),
        (urllib.request, 'urlopen'),
        (urllib.request.OpenerDirector, 'open'),
        (fake_darkbloom.FakeDarkbloom, 'run'),
        (optimizer_store.OptimizerStore, 'event'),
        (alerts.Alerts, 'send'),
        (alerts.Alerts, 'queue_mac'),
        (alerts.Alerts, 'mark'),
        (alerts.Alerts, 'tick'),
        (alerts.Channel, 'enqueue_notice'),
        (alerts.Channel, 'enqueue_switch'),
        (web_push.WebPush, 'enqueue_notice'),
        (web_push.WebPush, 'enqueue_payload'),
        (web_push.WebPush, 'deliver'),
        (web_push.WebPush, 'save'),
        (optimizer.Optimizer, 'command'),
        (optimizer.Optimizer, 'perform_prewarm'),
        (optimizer.Optimizer, 'purge_before_load'),
        (optimizer.Optimizer, 'bootstrap_service'),
        (optimizer.Optimizer, 'service_disabled'),
        (optimizer.Optimizer, 'service_loaded'),
        (optimizer.Optimizer, 'guardian_check'),
        (optimizer.Optimizer, 'guardian_purge'),
        (optimizer.Optimizer, 'save'),
        (optimizer.Optimizer, 'read_options'),
        (optimizer.Optimizer, 'read_state'),
        (optimizer.Optimizer, 'prewarm_reason'),
        (guardian_budget.RestartBudget, 'check'),
        (guardian_budget.RestartBudget, 'admit'),
        (guardian_budget.RestartBudget, 'purge'),
        (guardian_budget.RestartBudget, 'save'),
        (guardian_budget.RestartBudget, 'log'),
        (guardian_budget.RestartBudget, 'watchdog_update'),
        (guardian_verdict.GuardianVerdict, 'health'),
        (guardian_verdict.GuardianVerdict, 'analyze'),
        (guardian_verdict.VmStat, '__call__'),
        (History, 'cache'),
        (notify_settings.NotificationSettings, 'get'),  # it saves the settings it read
        (notify_settings.NotificationSettings, 'save'),
    ]

    def __init__(self):
        self.hits = []
        self.patches = []

    def guard(self, name, original):
        def guarded(*args, **kwargs):
            if gs.stepping():
                self.hits.append(name)
                raise AssertionError('G11 called %s while its code ran' % name)
            return original(*args, **kwargs)

        return guarded

    def __enter__(self):
        import manager
        import stall_control
        import guardian_idle

        targets = self.TARGETS + [
            (manager.ManagerControl, 'drain_record'),
            (manager.ManagerControl, 'repairable'),
            (manager.ManagerControl, 'stuck_owner'),
            (manager.ManagerControl, 'home'),
            (manager.ManagerControl, 'dispatch'),
            (stall_control.StallControl, 'evaluate'),
            (stall_control.StallControl, 'tick'),
            (stall_control, 'self_route'),
            (stall_control, 'api_key'),
            (guardian_idle.KeepLoaded, 'refresh'),
            (guardian_modes.Guardian, 'tick'),
        ]
        for owner, name in targets:
            original = getattr(owner, name)
            patch = mock.patch.object(owner, name, self.guard(name, original))
            patch.start()
            self.patches.append(patch)
        return self

    def __exit__(self, *exc):
        for patch in reversed(self.patches):
            patch.stop()


class TripwireTests(unittest.TestCase):
    def test_the_tripwire_fires_inside_g11s_code(self):
        def inside():
            with self.assertRaises(AssertionError):
                subprocess.run(['/usr/bin/true'])
            with self.assertRaises(AssertionError):
                optimizer_store.OptimizerStore.event(None, 'a', 'd', 1, 'k', None, 'x')
            with self.assertRaises(AssertionError):
                notify_settings.NotificationSettings.get(None)
            with self.assertRaises(AssertionError):
                History.cache(None, 'k')

        with Tripwire() as wire:
            self.assertFalse(gs.stepping())
            gs.entry(inside)()
            self.assertFalse(gs.stepping())
            self.assertEqual(wire.hits, ['run', 'event', 'get', 'cache'])

    def test_every_entry_point_is_inside_the_tripwire(self):
        """Review S1: the tripwire covers attach, the constructor, observe, step, maybe_flush,
        flush, the loop, view and report_field, each checked where it reads something."""
        seen = {}

        def spy(owner, name, label):
            real = getattr(owner, name)

            def spied(*args, **kwargs):
                seen.setdefault(label, gs.stepping())
                return real(*args, **kwargs)

            return mock.patch.object(owner, name, spied)

        class Stop:
            calls = 0

            def wait(self, delay):
                self.calls += 1
                return self.calls > 1

        with mock.patch.dict(os.environ, {gs.ENV: ''}):
            script = Script()
            collector = SimpleNamespace(
                optimizer=SimpleNamespace(home=pathlib.Path('/nonexistent-g11-home')),
                history=script.history,
                data_dir=None,
            )
            with spy(gs, 'build_allows', 'attach'), spy(gs.ShadowLoop, 'read_saved', 'init'):
                self.assertIsNotNone(gs.attach(collector))
            loop = script.loop
            loop.maybe_flush(NOW)  # nothing due
            patches = [
                spy(gs.ShadowLoop, 'refresh', 'step'),
                spy(gs.ShadowLoop, 'saved_state', 'flush'),
                spy(gs.ShadowLoop, 'counts', 'view'),
                spy(gs.ShadowLoop, 'read_db', 'read_db'),
                spy(gs.ShadowLoop, 'switched_on', 'switched_on'),
                spy(gs.ShadowLoop, 'heartbeat', 'maybe_flush'),
            ]
            for patch in patches:
                patch.start()
            try:
                seen.pop('switched_on', None)
                script.step(earning(NOW))
                loop.flush(NOW)
                loop.view(NOW)
                seen.pop('read_db', None)
                loop.report_cache = (None, None)
                loop.report_field(NOW)
                seen['report_field'] = seen.pop('read_db', None)
                seen.pop('switched_on', None)
                loop.loop(Stop(), first_delay=0)
                seen['loop'] = seen.pop('switched_on', None)
                loop.maybe_flush(NOW + 2 * gs.HEARTBEAT_SECONDS)
            finally:
                for patch in reversed(patches):
                    patch.stop()

            def gather(now):
                seen['observe'] = gs.stepping()
                return {}, {}

            loop.gather = gather
            loop.observe(NOW)
        self.assertEqual(
            {k: seen.get(k) for k in (
                'attach', 'init', 'step', 'flush', 'view', 'report_field', 'loop',
                'maybe_flush', 'observe',
            )},
            dict.fromkeys(
                ('attach', 'init', 'step', 'flush', 'view', 'report_field', 'loop',
                 'maybe_flush', 'observe'),
                True,
            ),
        )  # fmt: skip
        self.assertFalse(gs.stepping())

    def test_a_simulated_mac_through_faults_never_trips_it(self):
        """An idle unload, a crash the watchdog relaunches, and a lock-out (base paid, no work):
        the live manager and stall ladder act as usual, G11 steps every 15 s beside them and
        never sends, runs or writes anything but its own rows."""
        with mock.patch.dict(os.environ, {gs.ENV: ''}), Tripwire() as wire:
            mac = managed_mac()
            try:
                loop = attach_to(mac)
                self.assertIsNotNone(loop)
                results = run_with(mac, loop, 20 * MIN)
                mac.darkbloom.unload(GEMMA)
                results += run_with(mac, loop, 20 * MIN)
                mac.darkbloom.crash(relaunch_after=300)
                results += run_with(mac, loop, 30 * MIN)
                mac.darkbloom.lock_out()
                results += run_with(mac, loop, 50 * MIN)
                loop.flush()
                self.assertIsNotNone(loop.report_field())
                loop.observe()
                self.assertEqual(wire.hits, [])
                self.assertEqual(mac.errors, [])
                self.assertGreater(len(results), 400)
                actions = {r['decision']['action'] for r in results}
                self.assertLessEqual(actions, set(gsp.ACTIONS))
                self.assertTrue(rows(mac.history, "kind='heartbeat'"))
                view = loop.view()
                self.assertEqual(view['tick']['errors'], 0)
                self.assertEqual(view['tick']['readingErrors'], {})
            finally:
                mac.stop()


# ---- step timing (BK Main's condition, Sep 29) ---------------------------------------------------


class TimingTests(unittest.TestCase):
    def test_a_step_takes_milliseconds_and_little_cpu(self):
        """Measured on a simulated Mac through an idle unload and a crash (G11 alone, with the
        app's loops outside the timing). p99 must stay well inside the 250-ms slow-step line
        (the target is 50 ms on Andrew's Mac)."""
        mac = managed_mac()
        try:
            loop = attach_to(mac)
            run_with(mac, loop, 30 * MIN)
            mac.darkbloom.unload(GEMMA)
            run_with(mac, loop, 15 * MIN)
            mac.darkbloom.crash(relaunch_after=300)
            run_with(mac, loop, 30 * MIN)
            tick = loop.view()['tick']
            self.assertGreaterEqual(tick['count'], 290)
            self.assertLess(tick['p99Ms'], gs.SLOW_STEP_MS)
            self.assertLess(tick['cpuP99Ms'], gs.SLOW_STEP_MS)
            self.assertEqual(tick['slowSteps'], 0)
            if os.environ.get('GUARDIAN_SHADOW_TIMING') == '1':
                sys.stderr.write(
                    '\nG11 step timing over %d steps: p50 %.2f ms, p99 %.2f ms, max %.2f ms; '
                    'CPU p50 %.2f ms, p99 %.2f ms\n'
                    % (
                        tick['count'],
                        tick['p50Ms'],
                        tick['p99Ms'],
                        tick['maxMs'],
                        tick['cpuP50Ms'],
                        tick['cpuP99Ms'],
                    )
                )
        finally:
            mac.stop()


# ---- what it reads (§3) -----------------------------------------------------------------------


class ObserveTests(unittest.TestCase):
    def test_the_drain_carries_the_target_of_bloomgauge_s_own_switch(self):
        # W4: a stuck switch BloomGauge started is restarted toward its target (the pick in
        # flight, from BloomGauge's own `darkbloom start --model`); one from Terminal has none.
        loop = SimpleNamespace(**{})
        build = gs.ShadowLoop.controller

        raw = {'started_at': NOW - 3600, 'session_id': 's1'}

        def drain_of(owner, command):
            settings = {'providerCommand': command, 'manager': {}}
            drain = {'session': gs.session_key(raw), 'since': NOW, 'owner': owner}
            return build(loop, settings, {'drain': drain}, {}, raw, {}, {}, NOW)['drain']

        pick = {'at': NOW - 60, 'action': 'start', 'model': QWEN}
        self.assertEqual(drain_of('bloomgauge', pick)['target'], QWEN)
        self.assertEqual(drain_of('you', pick)['target'], QWEN)
        self.assertIsNone(drain_of(None, pick)['target'])  # not BloomGauge's: from Terminal
        stop = {'at': NOW - 60, 'action': 'stop', 'model': None}
        self.assertIsNone(drain_of('stop', stop)['target'])

    def test_inputs_follow_the_plan_contract_and_stay_small(self):
        mac = managed_mac()
        try:
            loop = attach_to(mac)
            run_with(mac, loop, 5 * MIN)
            inputs = loop.observe(mac.clock.now)
            self.assertEqual(
                sorted(inputs), sorted(['now', 'live', 'attempts'] + list(gsp.SPEC))
            )
            local = inputs['local']
            self.assertTrue(local['running'])
            self.assertEqual(local['models'], [GEMMA])
            self.assertEqual(local['warm'], [GEMMA])
            self.assertIs(local['memoryFits'], True)  # warm: nothing to load
            self.assertEqual(inputs['scope']['scope'], 'manager')
            self.assertEqual(inputs['controller']['mode'], 'demand')
            self.assertEqual(inputs['controller']['manager']['lastGood'], GEMMA)
            self.assertEqual(inputs['toml']['models'], [GEMMA])
            self.assertEqual(inputs['limits']['hourLeft'], guardian_budget.MAX_PER_HOUR)
            decision, _, args = gsp.step(inputs)
            self.assertEqual(decision['action'], 'none')
            text = loop.inputs_text(args)
            self.assertLessEqual(len(text), 3072)  # logged plan inputs: <= 3 KB
            self.assertEqual(gsp.plan(**json.loads(text))[0], decision)
            # Read only: the cursors move only in step().
            before = dict(loop.cursors)
            loop.observe(mac.clock.now)
            self.assertEqual(loop.cursors, before)
            # Rows carry no id, key, token or path.
            text = json.dumps(inputs)
            for private in (str(mac.home), 'acct', mac.app.state.get('device') or 'x' * 40):
                self.assertNotIn(private, text)
        finally:
            mac.stop()

    def test_an_empty_list_reads_as_every_downloaded_model(self):
        """B52: `enabled_models = []` serves every downloaded model (Darkbloom.swift:157-164).
        The inputs count them as for a command (manager.many_models for_commands): three
        downloaded hold a Manual Mac like a list of three (list_3plus); two are kept warm."""
        from fake_darkbloom import GPT

        for downloaded, hold in (((GEMMA, QWEN, GPT), 'list_3plus'), ((GEMMA, QWEN), None)):
            with self.subTest(downloaded=len(downloaded)):
                # the launch agent names the first one or two (an old `start --model`)
                mac = user_mac(models=(), plist_models=downloaded[:2], downloaded=downloaded)
                try:
                    mac.launch()
                    loop = attach_to(mac)
                    run_with(mac, loop, 5 * MIN)
                    inputs = loop.observe(mac.clock.now)
                    self.assertEqual(inputs['toml']['models'], [])
                    self.assertEqual(inputs['toml']['everyDownloaded'], len(downloaded))
                    self.assertEqual(inputs['scope']['scope'], 'manual')
                    self.assertEqual(gsp.desire(inputs)['hold'], hold)
                finally:
                    mac.stop()

    def test_update_check_and_wave_readings_w2(self):
        """W2: G9's open update check and B30's update-wave reading reach the plan's update
        group, read only (Oct 1: 0.9.17 at 21:08, its check open until 21:26:28)."""
        s = Script()
        db = s.history.db
        db.execute(
            'CREATE TABLE guardian_release_events(id INTEGER PRIMARY KEY, at REAL, kind TEXT, '
            'version TEXT, previous TEXT, status TEXT, detail TEXT)'
        )
        loop, update = s.loop, NOW - 17 * MIN
        self.assertIsNone(loop.update_check(NOW))
        self.assertIsNone(loop.update_wave(PLAN_GEMMA, NOW))
        db.execute(
            'INSERT INTO guardian_release_events(at,kind,version,previous,status,detail) '
            "VALUES(?,'darkbloom','0.9.17','0.9.16','checking','{}')",
            (update,),
        )
        self.assertEqual(loop.update_check(NOW), {'at': update, 'open': True})
        self.assertIsNone(loop.update_check(update + gsp.UPDATE_CHECK_MAX_SECONDS + 1))
        # No capacity feed and no live B30 hold: an update, other Macs not known to be down.
        self.assertEqual(
            loop.update_wave(PLAN_GEMMA, NOW),
            {'readAt': NOW, 'updateAt': update, 'affected': False},
        )
        status = {'fresh': True, 'base': {'update': True, 'blocked': True}}
        s.loop.o.stall = SimpleNamespace(snapshot=lambda now: status)
        self.assertTrue(loop.update_wave(PLAN_GEMMA, NOW)['affected'])
        status['fresh'] = False
        self.assertFalse(loop.update_wave(PLAN_GEMMA, NOW)['affected'])
        db.execute("UPDATE guardian_release_events SET status='passed'")
        self.assertIsNone(loop.update_check(NOW))  # settled at 21:26:28: no hold

    def test_the_serving_now_reading_reaches_the_plan(self):
        """The plan's `serving` group is serving_now's own reading (check() on the collector's
        spell): busy while a request in flight shows progress, busy-cap at 90 min, nothing
        without the collector's tracker."""
        import serving_now

        s = Script()
        loop = s.loop
        self.assertIsNone(loop.serving_reading({}, NOW))  # no tracker: nothing is held
        tracker = loop.o.serving_now = serving_now.ServingNow()
        raw = {'pid': 4242, 'started_at': NOW - 3600, 'inference_active': True,
               'stats': {'requests_served': 7, 'tokens_generated': 900}}  # fmt: skip
        start = NOW
        for at in range(int(start), int(start + 91 * MIN), 30):
            tracker.observe(dict(raw, written_at=at), {4242: 88.0}, at)
            if at == start + 20 * MIN:
                got = loop.serving_reading(dict(raw, written_at=at), at)
                # probe (beta 57): None without the ladder's stuck reading.
                self.assertEqual(got, {'readAt': at, 'hold': 'busy', 'voluntary': 'busy',
                                       'since': start, 'basis': 'exact',
                                       'probe': None})  # fmt: skip
        at = start + 90 * MIN + 30
        tracker.observe(dict(raw, written_at=at), {4242: 88.0}, at)
        got = loop.serving_reading(dict(raw, written_at=at), at)
        self.assertEqual((got['hold'], got['voluntary']), ('busy-cap', 'busy-cap'))
        # The request ended: nothing in flight, nothing held.
        tracker.observe(dict(raw, written_at=at + 1, inference_active=False), {}, at + 1)
        got = loop.serving_reading(dict(raw, written_at=at + 1, inference_active=False), at + 1)
        self.assertEqual((got['hold'], got['voluntary'], got['since']), (None, None, None))

    def test_live_actions_come_from_durable_records_once_each(self):
        s = Script()
        db = s.history.db
        db.executescript(
            'CREATE TABLE guardian_decisions(id INTEGER PRIMARY KEY, at REAL, last_at REAL, '
            'repeats INTEGER, who TEXT, kind TEXT, action TEXT, target TEXT, allowed INTEGER, '
            'code TEXT, reason TEXT, why TEXT, evidence TEXT);'
            'CREATE TABLE opt_events(id INTEGER PRIMARY KEY, account TEXT, device TEXT, at REAL, '
            'kind TEXT, model TEXT, detail TEXT, downtime REAL DEFAULT 0);'
        )
        s.loop.cursors = {'decisions': 0, 'events': 0}
        db.executemany(
            'INSERT INTO guardian_decisions(at,who,kind,action,target,allowed) VALUES(?,?,?,?,?,?)',
            [
                (NOW - 50, 'manager.watchdog', 'recovery', 'restart', GEMMA, 1),
                (NOW - 40, 'manager.watchdog', 'recovery', 'restart', GEMMA, 0),  # refused
                (NOW - 30, 'manual.start', 'manual', 'start', GEMMA, 1),
                (NOW - 20, 'optimizer.switch-purge', 'recovery', 'purge', None, 1),
            ],
        )
        db.executemany(
            'INSERT INTO opt_events(at,kind,model,detail) VALUES(?,?,?,?)',
            [
                (NOW - 45, 'switching', GEMMA, 'Restoring gemma (watchdog).'),
                (NOW - 44, 'manager', GEMMA, 'Loaded %s again after Darkbloom unloaded it while '
                 'idle, so it keeps earning base rewards.' % GEMMA),
                (NOW - 30, 'stall-probe', GEMMA, 'Sending a test request.'),
                (NOW - 29, 'stall-nudge', GEMMA, 'Test request through Darkbloom was served.'),
                (NOW - 10, 'manager-notice', None, 'Darkbloom’s background service started.'),
                (NOW - 10, 'recovered', None, 'Darkbloom’s background service was started.'),
                (NOW - 5, 'stall-hold', GEMMA, 'No work after a test request; stopped trying.'),
            ],
        )
        db.commit()
        found, cursors, stall, good, _ = gs.ShadowLoop.read_live(s.loop, NOW)
        got = [(a['action'], a.get('who'), a.get('kind')) for a in found]
        self.assertEqual(
            got,
            [
                ('restart', 'manager.watchdog', 'recovery'),
                ('reload', 'manager.idle', 'recovery'),
                ('start', 'manual.start', 'manual'),
                ('probe', 'stall.probe', 'recovery'),
                ('purge', 'optimizer.switch-purge', 'recovery'),
                ('notify', 'stall.hold', 'recovery'),  # the good-news notice is left out
            ],
        )
        self.assertEqual(cursors, {'decisions': 4, 'events': 7})
        self.assertEqual([k for k, _, _ in stall], ['stall-probe', 'stall-nudge'])
        s.loop.cursors = cursors
        self.assertEqual(gs.ShadowLoop.read_live(s.loop, NOW)[0], [])

    def test_a_session_that_never_served_reads_its_model_s_demand_itself(self):
        """G3 reads demand only for a base_only verdict (never on a shared account, nor in a
        session's first quiet minutes), so H1's never-served rule reads the model's demand from
        opt_network: present, and the stall ladder's restart gate (requests per warm provider),
        once a minute at most and only while a warm session has served no job. Replay:
        SharedAccountReplay (G11 never saw its stall before)."""
        s = Script()
        db = s.history.db
        db.execute(
            'CREATE TABLE opt_network(at INTEGER,model TEXT,active REAL,queued REAL,warm REAL,'
            'routable REAL,PRIMARY KEY(model,at))'
        )
        rows = [(int(NOW) - 600 + 15 * i, GEMMA, 100, 5, 150, 150) for i in range(41)]
        db.executemany('INSERT INTO opt_network VALUES(?,?,?,?,?,?)', rows)
        db.commit()
        def raw(at, served=0):
            return {
                'pid': 7,
                'written_at': at - 2,
                'started_at': NOW - 1500,
                'advertised_models': [GEMMA],
                'warm_models': [GEMMA],
                'trust': {'status': 'online', 'trust_level': 'hardware'},
                'stats': {'requests_served': served},
            }

        shared = {'code': 'unknown', 'reasons': ['account_shared', 'no_paid_jobs']}
        reads = []
        real = s.loop.read_db
        s.loop.read_db = lambda sql, *a, **k: reads.append(sql) or real(sql, *a, **k)
        stall = s.loop.stall_inputs(raw(NOW), shared, {}, NOW)
        self.assertEqual((stall['demandPresent'], stall['demandPressure']), (True, 0.7))
        self.assertEqual(stall['sessionJobs'], 0)
        s.loop.stall_inputs(raw(NOW + 30), shared, {}, NOW + 30)
        self.assertEqual(len(reads), 1)  # once a minute at most
        # A thin model: present, but under the restart gate.
        db.execute('UPDATE opt_network SET active=5, queued=5')
        db.commit()
        stall = s.loop.stall_inputs(raw(NOW + 61), shared, {}, NOW + 61)
        self.assertEqual((stall['demandPresent'], stall['demandPressure']), (True, 0.067))
        # G3's own reading wins for `present`; a session that served reads nothing.
        g3 = dict(shared, demand={'present': False, 'held': None})
        self.assertIs(s.loop.stall_inputs(raw(NOW + 90), g3, {}, NOW + 90)['demandPresent'], False)
        before = len(reads)
        stall = s.loop.stall_inputs(raw(NOW + 400, served=12), shared, {}, NOW + 400)
        found = (stall['demandPresent'], stall['demandPressure'], len(reads))
        self.assertEqual(found, (None, None, before))

    def test_a_lone_small_job_in_a_young_session_reads_its_credits_and_demand(self):
        """AUTOPILOT-READINESS.md (Oct 1 23:10:34): a young session whose only paid job is small
        gets its credits (sessionCredits) and its model's demand, so the plan's never-served rule
        can read it as one; with real work, or past 20 minutes, nothing extra is read."""
        s = Script()
        db = s.history.db
        db.execute(
            'CREATE TABLE opt_network(at INTEGER,model TEXT,active REAL,queued REAL,warm REAL,'
            'routable REAL,PRIMARY KEY(model,at))'
        )
        db.executemany(
            'INSERT INTO opt_network VALUES(?,?,?,?,?,?)',
            [(int(NOW) - 600 + 15 * i, GEMMA, 100, 5, 150, 150) for i in range(41)],
        )
        db.execute('CREATE TABLE IF NOT EXISTS credits(account TEXT,id INTEGER,at REAL,model TEXT,'
                   'micro_usd INTEGER,output_tokens INTEGER,PRIMARY KEY(account,id))')  # fmt: skip
        started = NOW - 760
        db.execute("INSERT INTO credits VALUES('acct',1,?,'base_reward',1792,0)", (started + 400,))
        db.execute("INSERT INTO credits VALUES('acct',2,?,?,25,26)", (started + 422, GEMMA))
        db.execute("INSERT INTO credits VALUES('acct',3,?,?,300,900)", (started - 300, GEMMA))
        db.commit()
        raw = {
            'pid': 7,
            'written_at': NOW - 2,
            'started_at': started,
            'advertised_models': [GEMMA],
            'warm_models': [GEMMA],
            'trust': {'status': 'online', 'trust_level': 'hardware'},
            'stats': {'requests_served': 1},
        }
        g3 = {'code': 'earning', 'lastJobAt': started + 422, 'accountShared': False}
        live = {'account': 'acct'}
        stall = s.loop.stall_inputs(raw, g3, live, NOW)
        self.assertEqual(
            stall['sessionCredits'],
            {'count': 1, 'lastAt': started + 422, 'microUsd': 25, 'tokens': 26},
        )
        self.assertEqual((stall['sessionJobs'], stall['demandPresent']), (1, True))
        # Real work: a second job. No demand read for a session that served.
        db.execute("INSERT INTO credits VALUES('acct',4,?,?,176,32)", (started + 700, GEMMA))
        db.commit()
        later = {**raw, 'written_at': NOW + 59, 'stats': {'requests_served': 2}}
        stall = s.loop.stall_inputs(later, g3, live, NOW + 61)
        self.assertEqual(stall['sessionCredits']['count'], 2)
        self.assertIsNone(stall['demandPresent'])
        # An older session reads no credits.
        old = {**raw, 'written_at': NOW + 120, 'started_at': NOW - 1300}
        old = s.loop.stall_inputs(old, g3, live, NOW + 122)
        self.assertIsNone(old['sessionCredits'])

    def test_a_served_switch_probe_is_a_test_request_not_a_job(self):
        """B15 (friday-set): live sends a test request through Darkbloom right after each start
        (a 'switch-probe' event). Served, Darkbloom counts it in requests_served, but it is no
        job: like the stall ladder's own, it is left out of sessionJobs (so H1's never-served
        rule still fires) and is the ladder's last test request. It is not paired with G11's
        probe, which only the stall ladder's is. Replays: LockOutShadow (Manual),
        SharedAccountShadow."""
        s = Script()
        db = s.history.db
        db.execute(
            'CREATE TABLE opt_events(id INTEGER PRIMARY KEY, account TEXT, device TEXT, at REAL, '
            'kind TEXT, model TEXT, detail TEXT, downtime REAL DEFAULT 0)'
        )
        started = NOW - 900
        served = 'New session on %s: one test request so Darkbloom measures this Mac right away. '
        served += 'Test request through Darkbloom was served.'
        db.execute(
            'INSERT INTO opt_events(at,kind,model,detail) VALUES(?,?,?,?)',
            (started + 120, 'switch-probe', GEMMA, served % GEMMA),
        )
        db.commit()
        raw = {
            'pid': 7,
            'written_at': NOW - 2,
            'started_at': started,
            'advertised_models': [GEMMA],
            'warm_models': [GEMMA],
            'trust': {'status': 'online', 'trust_level': 'hardware'},
            'stats': {'requests_served': 1},
        }
        shared = {'code': 'unknown', 'reasons': ['account_shared', 'no_paid_jobs']}
        before = s.loop.stall_inputs(raw, shared, {}, NOW)
        self.assertEqual((before['sessionJobs'], before['lastProbeAt']), (1, None))  # not read
        s.loop.cursors = {'decisions': 0, 'events': 0}
        found, cursors, stall, _, _ = gs.ShadowLoop.read_live(s.loop, NOW)
        self.assertEqual([a['action'] for a in found], [])  # never paired with G11's probe
        self.assertEqual([k for k, _, _ in stall], ['switch-probe'])
        for kind, at, detail in stall:
            s.loop.note_stall(kind, at, detail)
        after = s.loop.stall_inputs(raw, shared, {}, NOW)
        self.assertEqual((after['sessionJobs'], after['lastProbeAt']), (0, started + 120))
        self.assertIsNone(s.loop.nudge)  # the key's readiness is the stall ladder's nudge only
        # A restart of the loop reads it back the same way (seed_events).
        s.loop.probes, s.loop.cursors = [], cursors
        s.loop.seed_events()
        self.assertEqual(s.loop.probes, [started + 120])

    def test_a_load_error_the_model_was_ready_after_is_stale(self):
        """B21 as live's manager.loaded_since_error reads it: a ready minute of the error's model
        that began after the error and after the session started. Sep 30: session 00:02, a
        memory refusal at 00:04:28, gemma ready from 00:05."""
        s = Script()
        db = s.history.db
        db.execute(
            'CREATE TABLE IF NOT EXISTS opt_ready_minutes(account TEXT,device TEXT,at INTEGER,'
            'model TEXT,seconds REAL,jobs REAL,tokens REAL,busy REAL,'
            'PRIMARY KEY(account,device,at,model))'
        )
        started, error = NOW - 66 * MIN, NOW - 66 * MIN + 148
        raw = {
            'started_at': started,
            'advertised_models': [PLAN_GEMMA],
            'last_model_load_error': {
                'model': PLAN_GEMMA,
                'at': error,
                'message': 'Insufficient memory',
            },
        }
        live = {'account': 'acct', 'device': 'mac'}
        read = s.loop.loaded_since_error
        self.assertFalse(read(raw, {}, live, NOW))  # no ready minute yet
        db.execute(
            'INSERT INTO opt_ready_minutes VALUES(?,?,?,?,?,?,?,?)',
            ('acct', 'mac', int(started), PLAN_GEMMA, 60, 0, 0, 0),  # before the error: no
        )
        s.loop.since_error['at'] = None
        self.assertFalse(read(raw, {}, live, NOW))
        db.execute(
            'INSERT INTO opt_ready_minutes VALUES(?,?,?,?,?,?,?,?)',
            ('acct', 'mac', int(error) + 32, PLAN_GEMMA, 60, 3, 0, 0),  # 00:05
        )
        self.assertFalse(read(raw, {}, live, NOW + 30))  # False is read again a minute later
        self.assertTrue(read(raw, {}, live, NOW + 61))
        self.assertIsNone(read({}, {}, live, NOW))  # no error: unknown
        self.assertTrue(read(raw, {}, {}, NOW + 3600))  # True holds for that error, no read
        newer = dict(raw, last_model_load_error=dict(raw['last_model_load_error'], at=NOW - 30))
        self.assertFalse(read(newer, {'account': 'acct', 'device': 'mac'}, {}, NOW))

    def test_its_readings_never_take_a_second_lock_or_wait_long(self):
        """A history lock held elsewhere delays a step's reads by LOCK_WAIT_SECONDS at most."""
        s = Script()
        held = threading.Event()
        release = threading.Event()

        def hold():
            with s.history.lock:
                held.set()
                release.wait(5)

        thread = threading.Thread(target=hold)
        thread.start()
        held.wait(5)
        try:
            started = time.perf_counter()
            self.assertIsNone(s.loop.read_db('SELECT 1'))
            self.assertLess(time.perf_counter() - started, gs.LOCK_WAIT_SECONDS + 0.5)
            self.assertEqual(s.loop.source_errors['view_busy'], 1)  # outside a step
            s.loop.local.reads = {'wait': 0.0, 'busy': 0, 'skipped': 0}  # inside one
            try:
                self.assertIsNone(s.loop.read_db('SELECT 1'))
                self.assertIsNone(s.loop.read_db('SELECT 2'))  # skipped: no second wait
                reads = s.loop.local.reads
            finally:
                s.loop.local.reads = None
            self.assertEqual(s.loop.source_errors['db_busy'], 1)
            self.assertEqual((reads['busy'], reads['skipped']), (1, 1))
            self.assertLess(reads['wait'], gs.LOCK_WAIT_SECONDS + 0.5)
        finally:
            release.set()
            thread.join()


class AccessorTests(unittest.TestCase):
    def test_the_verdict_s_latest_result_never_computes(self):
        g = guardian_verdict.GuardianVerdict(History(':memory:'), clock=lambda: NOW)
        with mock.patch.object(g, 'analyze', side_effect=AssertionError('computed')):
            self.assertIsNone(g.latest(NOW))
            g.result = {'at': NOW - 100, 'verdict': {'code': 'earning'}}
            self.assertIs(g.latest(NOW), g.result)
            self.assertIsNone(g.latest(NOW + 60))  # 160 s old
            self.assertIsNone(g.latest(NOW - 200))  # from the future
        v = gs.verdict_input(
            {
                'at': NOW,
                'verdict': {'code': 'base_only', 'at': NOW, 'model': GEMMA, 'demand': None},
                'ledger': {'accountShared': True},
                'settlementOffsetSec': 172.0,
            }
        )
        self.assertEqual(v['code'], 'base_only')
        self.assertTrue(v['accountShared'])
        self.assertEqual(v['demand'], {'present': None, 'held': None})

    def test_the_budget_snapshot_and_caps_agree_with_the_budget(self):
        """caps() (pure) says what budget_reason would say, for random attempt histories."""
        rng = random.Random(7)
        budget = guardian_budget.RestartBudget(History(':memory:'))
        for _ in range(300):
            now = NOW
            attempts = []
            for _ in range(rng.randint(0, 9)):
                attempts.append(
                    {
                        'at': now - rng.uniform(-100, 2 * 86400),
                        'kind': rng.choice(['recovery', 'voluntary', 'manual']),
                        'action': rng.choice(['restart', 'start', 'switch', 'bootstrap', 'stop']),
                        'bypass': rng.random() < 0.2,
                    }
                )
            retry = now + rng.uniform(-600, 600) if rng.random() < 0.5 else None
            budget.state['attempts'] = attempts
            budget.state['backoff'] = {'count': 1, 'retryAt': retry} if retry else {'count': 0}
            snapshot = budget.snapshot()
            snapshot['attempts'].append({'at': now, 'kind': 'recovery', 'action': 'restart'})
            self.assertEqual(budget.state['attempts'], attempts)  # a copy
            snapshot['attempts'].pop()
            caps = guardian_budget.caps(snapshot, now)
            for down in (True, False):
                refused, bypass = budget.budget_reason('recovery', now, down, False)
                code = refused[0] if refused else None
                if caps['dayLeft'] <= 0:
                    self.assertEqual(code, 'day-cap')
                elif caps['hourLeft'] <= 0 and not (down and caps['downPass']):
                    self.assertEqual(code, 'hour-cap')
                elif caps['retryAt'] is not None:
                    self.assertEqual(code, 'backoff')
                else:
                    self.assertIsNone(code)
                    self.assertEqual(bypass, caps['hourLeft'] <= 0)
        budget.state['purges'] = [{'at': NOW - 30, 'manual': False}, {'at': NOW - 100}]
        caps = guardian_budget.caps(budget.snapshot(), NOW)
        self.assertEqual((caps['purgeAt'], caps['purgesLeft']), (NOW + 30, 4))

    def test_the_budget_s_update_hold_reaches_the_plan_when_the_budget_has_one(self):
        """B19 (guardian_budget.update_hold, spike-lane): the snapshot carries the hold the gate
        would apply, from the cached watchdog.log lines (nothing read), and the loop hands it to
        the plan as update.hold. Before B19 the key is absent and the plan keeps its own rule."""
        budget = guardian_budget.RestartBudget(
            History(':memory:'), home=tempfile.mkdtemp(), clock=lambda: NOW
        )
        change = {'at': NOW - 17 * 60, 'what': 'v0.9.11 replaced v0.9.10', 'version': '0.9.11'}
        budget.state['version']['change'] = change
        lines = [(NOW - 16 * 60, 'v0.9.11 failed start 1/3'), (NOW + 3600, 'later')]
        budget.watchdog_cache = ((1.0, 10), lines)
        if not hasattr(guardian_budget, 'update_hold'):
            self.assertNotIn('updateHold', budget.snapshot())
            self.assertEqual(gs.update_hold(budget.snapshot()), {})
        calls = []

        def hold(change, events, read):
            calls.append((change, events, read))
            return {'at': change['at'], 'what': 'x', 'until': NOW + 13 * 60}

        with mock.patch.object(guardian_budget, 'update_hold', hold, create=True):
            snapshot = budget.snapshot()
        self.assertEqual(calls, [(change, lines[:1], True)])  # up to now + 60 s, as B19 reads
        self.assertEqual(snapshot['updateHold']['until'], NOW + 13 * 60)
        self.assertEqual(
            gs.update_hold(snapshot),
            {'holdKnown': True, 'hold': {'at': NOW - 17 * 60, 'until': NOW + 13 * 60}},
        )
        self.assertEqual(gs.update_hold({'updateHold': None}), {'holdKnown': True, 'hold': None})
        self.assertEqual(gs.update_hold({'updateHold': {'at': 'soon'}}), {})  # its own rule
        self.assertEqual(gs.update_hold(None), {})

    def test_a_budget_exposing_its_hold_sets_g11_s_update_window(self):
        """UpdateWindowReplay's B19 shape through the loop: a (fake) budget whose snapshot holds
        until the promotion; G11's inputs carry it, and its plan waits for it."""
        mac = managed_mac()
        loop = attach_to(mac)
        run_with(mac, loop, 2 * MIN)
        now = mac.clock.now
        real = mac.app.guardian_budget
        hold = {'at': now - 17 * 60, 'what': 'v0.9.11 replaced v0.9.10', 'until': now + 13 * 60}
        fake = SimpleNamespace(snapshot=lambda: dict(real.snapshot(), updateHold=hold))
        with mock.patch.object(mac.app, 'guardian_budget', fake):
            inputs = loop.observe(now)
        self.assertEqual(
            inputs['update'],
            dict(inputs['update'], holdKnown=True, hold={'at': hold['at'], 'until': hold['until']}),
        )
        obs = gsp.observe(inputs)
        self.assertEqual(gsp.update_window(obs, now), (hold['at'], hold['until']))
        # Without it (a budget before B19): the fixed rule, and no hold in the inputs.
        old = {k: v for k, v in real.snapshot().items() if k != 'updateHold'}
        with mock.patch.object(mac.app, 'guardian_budget', SimpleNamespace(snapshot=lambda: old)):
            inputs = loop.observe(now)
        self.assertNotIn('holdKnown', inputs['update'])
        self.assertIsNone(gsp.update_window(gsp.observe(inputs), now))

    def test_g1_s_latest_readings_are_a_copy(self):
        with guardian_modes._latest_lock:
            saved = dict(guardian_modes._latest)
            guardian_modes._latest['disabled'] = False
        try:
            seen = guardian_modes.latest_inputs()
            seen['disabled'] = True
            self.assertIs(guardian_modes.latest_inputs()['disabled'], False)
        finally:
            with guardian_modes._latest_lock:
                guardian_modes._latest.clear()
                guardian_modes._latest.update(saved)


# ---- the comparison (§7) ------------------------------------------------------------------------


class CompareTests(unittest.TestCase):
    def test_both_reload_within_two_minutes_agree(self):
        s = Script()
        first = s.step(unloaded(NOW))
        self.assertEqual(first['decision']['action'], 'reload')
        result = s.step(unloaded(NOW + 60), [live('reload', NOW + 50)], at=NOW + 60)
        self.assertEqual(result['compared'], ['agree'])
        (row,) = s.rows("kind='decision' AND action='reload'")
        self.assertEqual(
            (row['category'], row['live_action'], row['live_who'], row['delta_s']),
            ('agree', 'reload', 'manager.idle', 50.0),
        )
        # The would-act row keeps the plan's inputs: they give its decision again.
        args = json.loads(row['inputs'])
        decision = gsp.plan(**args)[0]
        self.assertEqual(decision['action'], row['action'])
        self.assertEqual(decision['reasons'][: gs.REASONS_KEPT], json.loads(row['reasons']))
        self.assertLessEqual(len(row['inputs']), 3072)

    def test_the_same_act_minutes_apart_is_timing_with_its_sign(self):
        s = Script()
        s.step(unloaded(NOW))
        result = s.step(unloaded(NOW + 600), [live('reload', NOW + 590)], at=NOW + 600)
        self.assertEqual(result['compared'], ['timing'])
        (row,) = s.rows("category='timing'")
        self.assertEqual(row['delta_s'], 590.0)  # positive: G11 was earlier

    def test_live_acting_before_g11_s_own_deadline_is_timing_the_other_way(self):
        """Review S4: once live acts, G11 absorbs it and never takes the same repair itself, so
        live acting first read live_only. G11 was waiting for trust to mature (16 minutes);
        live restarts at 10: timing, 6 minutes the other way (a 'live' row, subtype
        deadline). A repair the wait doesn't lead to stays live_only."""
        s = Script()
        drop = dict(local__authorized=False, local__chainLink='trust')
        first = s.step(put(earning(NOW), **drop))['decision']
        self.assertEqual((first['action'], first['next']), ('wait', 'restart'))
        self.assertEqual(first['deadline'], NOW + 16 * MIN)
        s.step(put(earning(NOW + 9 * MIN), **drop), at=NOW + 9 * MIN)
        watchdog = [live('restart', NOW + 10 * MIN, who='manager.watchdog')]
        at = NOW + 10 * MIN + 15
        result = s.step(put(earning(at), **drop), watchdog, at=at)
        self.assertEqual(result['compared'], ['timing'])
        (row,) = s.rows("category='timing'")
        found = (row['kind'], row['action'], row['live_action'])
        self.assertEqual(found, ('live', 'restart', 'restart'))
        self.assertEqual(row['delta_s'], -360.0)  # negative: live was earlier
        self.assertEqual(json.loads(row['evidence'])['subtype'], 'deadline')
        self.assertEqual(s.loop.lives, [])
        # A reload is not what the trust wait leads to: live_only.
        s = Script()
        s.step(put(earning(NOW), **drop))
        s.step(put(earning(NOW + 60), **drop), [live('reload', NOW + 50)], at=NOW + 60)
        compared = s.step(put(earning(NOW + 32 * MIN), **drop), at=NOW + 32 * MIN)['compared']
        self.assertIn('live_only', compared)

    def test_a_lasting_problem_is_one_would_act_then_a_notice(self):
        """The shadow counterfactual (Sep 30): G11's would-restart counts as attempted. Its
        30-minute window ends with the problem still there, so it didn't help: G11 tells you
        and holds the cause (one restart per episode), as it would had it restarted. Before, it
        decided the restart again every 30 minutes (review S2 made that one row counting
        repeats; the Sep 30 night logged ~9 would-restarts). One row, with its hypothetical
        outcome on it and no verify row (it isn't a track-record attempt: it didn't happen);
        review S3 still holds: live acting at 35 minutes meets it, timing, G11 35 minutes
        earlier."""
        s = Script()
        compared, decided = [], []
        at = NOW
        while at <= NOW + 125 * MIN:
            d = s.step(closed(at), at=at)
            compared += d['compared']
            if d['decision']['action'] in gsp.ACTING and not d['decision']['repeat']:
                decided.append((d['decision']['action'], at))
            at += 60
        self.assertEqual(decided, [('restart', NOW), ('notify', NOW + 30 * MIN)])
        self.assertEqual(compared, ['shadow_only', 'shadow_only'])  # live never acted
        (row,) = s.rows("kind='decision' AND action='restart'")
        self.assertEqual(json.loads(row['evidence'])['outcome'], 'not_fixed')
        self.assertEqual(row['repeats'], 30)
        self.assertEqual(s.rows("kind='verify'"), [])
        self.assertEqual(s.loop.attempts, [])
        taken = s.loop.mem['episode']['taken']
        found = [(t['action'], t['outcome'], t.get('hypothetical')) for t in taken]
        self.assertEqual(found, [('restart', 'not_fixed', True)])
        s = Script()
        for minute in range(0, 35):
            s.step(closed(NOW + minute * MIN), at=NOW + minute * MIN)
        watchdog = [live('restart', NOW + 35 * MIN - 10, who='manager.watchdog')]
        result = s.step(closed(NOW + 35 * MIN), watchdog, at=NOW + 35 * MIN)
        self.assertEqual(result['compared'], ['timing'])
        (row,) = s.rows("category='timing'")
        self.assertEqual((row['kind'], row['delta_s']), ('decision', 35 * MIN - 10.0))
        self.assertEqual(s.rows("category='live_only'"), [])

    def test_a_would_act_is_charged_to_g11_s_own_budget_copy_never_the_live_budget(self):
        """The shadow counterfactual charges G11's would-restart to its own copy of the budget
        (the plan's mem), read from live's caps like the runtime's gather: the live
        RestartBudget's state, snapshot and caps are the same after an hour of would-acts, and
        none of its writing methods ran."""
        s = Script()
        budget = guardian_budget.RestartBudget(History(':memory:'))
        budget.state['attempts'] = [
            {'at': NOW - 7200, 'kind': 'recovery', 'action': 'restart', 'who': 'manager.watchdog'}
        ]
        before = json.loads(json.dumps(budget.state))

        def gather(now):
            inputs, commit = Script.gather(s, now)
            inputs['limits'] = guardian_budget.caps(budget.snapshot(), now)
            inputs['limits']['purgeAllowed'] = True
            return inputs, commit

        s.loop.gather = gather
        writes = [
            mock.patch.object(guardian_budget.RestartBudget, name, side_effect=AssertionError(name))
            for name in ('admit', 'record', 'purge', 'save', 'observe', 'judge', 'track_version')
        ]
        for patch in writes:
            patch.start()
            self.addCleanup(patch.stop)
        decided = []
        at = NOW
        while at <= NOW + 60 * MIN:
            d = s.step(closed(at), at=at)['decision']
            if d['action'] in gsp.ACTING and not d['repeat']:
                decided.append(d['action'])
            at += 60
        self.assertEqual(decided, ['restart', 'notify'])
        self.assertEqual(budget.state, before)
        caps = guardian_budget.caps(budget.snapshot(), at)
        self.assertEqual((caps['hourLeft'], caps['dayLeft']), (3, 999))  # live's: unchanged
        mine = gsp.shadow_limits(caps, s.loop.mem, NOW + 10 * MIN)
        self.assertEqual((mine['hourLeft'], mine['dayLeft']), (2, 998))  # G11's own copy

    def test_a_different_action_within_thirty_minutes_is_different(self):
        """Decided once neither met its own action within the half hour (live's restart can't
        take the place of a reload live might still send)."""
        s = Script()
        s.step(unloaded(NOW))
        watchdog = [live('restart', NOW + 290, who='manager.watchdog')]
        compared = s.step(unloaded(NOW + 300), watchdog, at=NOW + 300)['compared']
        self.assertEqual(compared, [])
        at = NOW + 300
        while at < NOW + 36 * MIN:
            at += 60
            compared += s.step(unloaded(at), at=at)['compared']
        self.assertEqual(compared, ['different'])
        (row,) = s.rows("category='different'")
        self.assertEqual(
            (row['action'], row['live_action'], row['delta_s']), ('reload', 'restart', 290.0)
        )

    def test_the_same_action_after_a_different_one_still_meets_g11_s(self):
        """FailedReloadReplay: G11 would restart after its reload failed; live reloads once
        more, then restarts 13 minutes after G11 would have. The restarts meet (timing, G11
        earlier), and live's extra reload is its own (live_only), not a 'different' that hides
        the restart."""
        s = Script()

        def dark(at):
            failed = {'model': [PLAN_GEMMA], 'at': NOW - 30, 'memory': False}
            return put(
                unloaded(at),
                local__loadError=failed,
                verdict__code='not_eligible',
                verdict__link='model_not_loaded',
                verdict__missedEpochs=2,
            )

        compared = s.step(unloaded(NOW - 300), at=NOW - 300)['compared']
        idle = [live('reload', NOW - 290, who='manager.idle')]
        compared += s.step(unloaded(NOW - 240), idle, at=NOW - 240)['compared']
        s.step(dark(NOW), at=NOW)  # the reload failed (a load error)
        self.assertEqual(s.step(dark(NOW + 60), at=NOW + 60)['decision']['action'], 'restart')
        for when, action, who in (
            (NOW + 9 * MIN, 'reload', 'manager.recovery'),
            (NOW + 14 * MIN, 'restart', 'manager.watchdog'),
        ):
            at = when + 10
            compared += s.step(dark(at), [live(action, when, who=who)], at=at)['compared']
        while at < NOW + 42 * MIN:
            at += 120
            compared += s.step(earning(at), at=at)['compared']
        self.assertEqual(sorted(compared), ['agree', 'live_only', 'timing'])
        (timing,) = s.rows("category='timing'")
        self.assertEqual((timing['action'], timing['live_action']), ('restart', 'restart'))
        self.assertGreater(timing['delta_s'], 12 * MIN)  # G11 was earlier
        (own,) = s.rows("category='live_only'")
        self.assertEqual((own['live_action'], own['live_who']), ('reload', 'manager.recovery'))

    def test_live_s_notice_before_g11_s_meets_it(self):
        """StuckStopReplay (BloomGauge's own Stop): live tells you at once and G11 a step
        later; they agree. A notice G11 never sends is dropped, never live_only."""
        s = Script()
        told = live('notify', NOW - 10, who='manager.notice', target=())
        s.step(earning(NOW), [told])
        stuck = put(closed(NOW + 15, owner='stop'), scope__scope='stopped', scope__stuck=True)
        result = s.step(stuck, at=NOW + 15)
        self.assertEqual(result['decision']['action'], 'notify')
        self.assertEqual(result['compared'], ['agree'])
        self.assertEqual(s.loop.lives, [])

    def test_a_would_act_live_never_matches_is_shadow_only(self):
        """Half an hour after G11 last decided it (here: an outage holds it from 5 minutes)."""
        s = Script()
        s.step(unloaded(NOW))
        at = NOW
        compared = []
        outage = {'since': NOW + 5 * MIN, 'scope': 'network'}
        while at < NOW + 37 * MIN:
            at += 60
            inputs = unloaded(at)
            if at >= NOW + 5 * MIN:
                inputs = put(inputs, network__outage=outage)
            compared += s.step(inputs, at=at)['compared']
        self.assertEqual(compared, ['shadow_only'])
        (row,) = s.rows("category='shadow_only'")
        self.assertEqual(json.loads(row['evidence'])['subtype'], 'no_live')
        self.assertGreater(row['repeats'], 1)  # one row, its repeats counted (no spam)

    def test_a_mac_that_recovers_by_itself_is_shadow_only_self_resolved(self):
        s = Script()
        s.step(unloaded(NOW))
        compared = []
        for at in (NOW + 60, NOW + 120, NOW + 180, NOW + 240):
            compared += s.step(earning(at), at=at)['compared']
        self.assertEqual(compared, ['shadow_only'])
        (row,) = s.rows("category='shadow_only'")
        self.assertEqual(json.loads(row['evidence'])['subtype'], 'self_resolved')

    def test_live_acting_while_g11_holds_is_live_only_with_the_reason(self):
        s = Script()
        outage = {'since': NOW - 600, 'scope': 'network'}
        s.step(put(unloaded(NOW), network__outage=outage), at=NOW)
        s.step(
            put(unloaded(NOW + 15), network__outage=outage),
            [live('restart', NOW + 10, who='manager.watchdog')],
            at=NOW + 15,
        )
        compared = []
        at = NOW + 15
        while at < NOW + 32 * MIN:
            at += 120
            compared += s.step(put(unloaded(at), network__outage=outage), at=at)['compared']
        self.assertEqual(compared, ['live_only'])
        (row,) = s.rows("category='live_only'")
        self.assertEqual(row['kind'], 'live')
        self.assertEqual(json.loads(row['evidence'])['subtype'], 'held:outage')
        self.assertEqual((row['live_action'], row['action']), ('restart', 'wait'))
        self.assertIsNotNone(row['inputs'])  # a disagreement keeps G11's inputs then

    def test_a_reload_between_two_steps_g11_never_saw_is_unseen(self):
        s = Script()
        s.step(earning(NOW), at=NOW)
        s.step(earning(NOW + 15), [live('reload', NOW + 8)], at=NOW + 15)
        s.step(earning(NOW + 31 * MIN), at=NOW + 31 * MIN)
        (row,) = s.rows("category='live_only'")
        self.assertEqual(json.loads(row['evidence'])['subtype'], 'unseen')

    def test_steps_that_deferred_to_live_s_own_reload_don_t_count_against_g11(self):
        """The manager's idle reload writes its event when the load ends; while it ran, its
        pending marker made G11 defer. G11's step before the reload began judges it."""
        s = Script()
        s.step(earning(NOW), at=NOW)
        pending = {'kind': 'manager-restore', 'at': NOW + 10}
        loading = put(unloaded(NOW + 15), controller__pending=pending)
        self.assertEqual(s.step(loading, at=NOW + 15)['decision']['reasons'][0], 'desire.defer')
        s.step(earning(NOW + 30), [live('reload', NOW + 28)], at=NOW + 30)
        s.step(earning(NOW + 31 * MIN), at=NOW + 31 * MIN)
        (row,) = s.rows("category='live_only'")
        self.assertEqual(json.loads(row['evidence'])['subtype'], 'unseen')
        self.assertEqual(json.loads(row['reasons'])[0], 'health.earning')  # before the reload

    def test_benb_s_long_request_is_no_disagreement(self):
        """benb, Oct 2: one long request on 0.9.14; live holds its ladder (serving_now) and so
        does G11 (gate.busy): no would-act, no live action, no disagreement row. Without the
        reading G11 would have probed, then restarted, into the request: two shadow_only."""
        for reading, want in ((True, []), (False, ['shadow_only', 'shadow_only'])):
            with self.subTest(reading=reading):
                s = Script()
                compared = []
                at = BENB_START + 12 * MIN
                while at < BENB_START + 55 * MIN:
                    compared += s.step(benb(at, reading=reading), at=at)['compared']
                    at += 60
                done = BENB_START + 55 * MIN
                for later in (done, done + 31 * MIN):
                    paid = put(earning(later), verdict__lastJobAt=done)
                    compared += s.step(paid, at=later)['compared']
                self.assertEqual(compared, want)
                if reading:
                    self.assertEqual(s.rows("category IS NOT NULL"), [])

    def test_your_commands_and_voluntary_moves_are_excluded(self):
        s = Script()
        result = s.step(
            earning(NOW),
            [
                live('start', NOW - 5, who='manual.start', kind='manual'),
                live('switch', NOW - 4, who='manager.switch', kind='voluntary'),
            ],
        )
        self.assertEqual(result['compared'], ['excluded', 'excluded'])
        found = s.rows("category='excluded'")
        self.assertEqual([r['live_who'] for r in found], ['manual.start', 'manager.switch'])
        self.assertTrue(all(r['inputs'] is None for r in found))

    def test_notices_only_meet_g11_s_own(self):
        s = Script()
        result = s.step(earning(NOW), [live('notify', NOW - 5, who='manager.notice', target=())])
        self.assertEqual(result['compared'], [])
        s.step(earning(NOW + 31 * MIN), at=NOW + 31 * MIN)
        self.assertEqual(s.rows("category IS NOT NULL"), [])

    def test_a_steady_mac_writes_no_decision_rows_after_the_first(self):
        s = Script()
        for i in range(240):
            s.step(earning(NOW + 15 * i), at=NOW + 15 * i)
        kinds = [r['kind'] for r in s.rows()]
        self.assertEqual(sorted(kinds), ['decision', 'desired'])
        self.assertLessEqual(set(kinds), set(gs.KINDS))
        (row,) = s.rows("kind='decision'")
        # A new wait or none is written once it held for a second step, then only counted.
        self.assertEqual((row['action'], row['repeats']), ('none', 239))
        self.assertEqual(row['last_at'], NOW + 15 * 239)
        self.assertIsNone(row['inputs'])  # nothing to act on: no inputs stored

    def test_flapping_waits_and_nones_are_capped(self):
        s = Script()
        for i in range(200):
            inputs = earning(NOW + 15 * i) if i % 4 < 2 else put(
                earning(NOW + 15 * i), verdict__code='base_only'
            )
            s.step(inputs, at=NOW + 15 * i)
        quiet = s.rows("kind IN ('decision','desired')")
        self.assertLessEqual(len(quiet), gs.QUIET_ROWS_PER_HOUR + 1)
        self.assertGreater(s.loop.dropped, 0)


# ---- writing, batching and trimming (§7) --------------------------------------------------------


class WriteTests(unittest.TestCase):
    def test_rows_are_written_in_batches_never_every_step(self):
        """About one row an hour on a steady Mac: its heartbeat."""
        mac = managed_mac()
        try:
            loop = attach_to(mac)
            flushes = []
            real = loop.flush
            loop.flush = lambda *a, **k: flushes.append(mac.clock.now) or real(*a, **k)
            run_with(mac, loop, 30 * MIN)
            first = len(rows(mac.history))
            start = mac.clock.now
            run_with(mac, loop, 4 * 3600)
            later = rows(mac.history, 'at>=?', (start,))
            steps = loop.view()['tick']['count']
            self.assertGreater(steps, 1000)
            self.assertLessEqual(len(flushes), 7)  # the first batch, then one an hour
            self.assertLessEqual(len(later), 5, [(r['kind'], r['action']) for r in later])
            self.assertEqual([r['kind'] for r in later if r['kind'] != 'heartbeat'], [])
            self.assertLessEqual(first, 4)
            beat = json.loads(rows(mac.history, "kind='heartbeat'")[-1]['evidence'])
            self.assertEqual(beat['errors'], 0)
            self.assertGreater(beat['steps'], 200)
            self.assertIsNotNone(beat['p99Ms'])
            self.assertGreaterEqual(beat['coverage'], 0.9)
        finally:
            mac.stop()

    def test_memory_and_cursors_survive_a_relaunch(self):
        with tempfile.TemporaryDirectory() as temp:
            path = pathlib.Path(temp) / 'history.sqlite3'
            history = History(path)
            collector = SimpleNamespace(
                optimizer=SimpleNamespace(home=pathlib.Path(temp)), history=history, home=temp
            )
            loop = gs.attach(collector, verdict_source=lambda now: None, clock=lambda: NOW)
            self.assertEqual(loop.data_dir.resolve(), pathlib.Path(temp).resolve())
            loop.gather = lambda now: (
                unloaded(now),
                {'cursors': dict(loop.cursors), 'stall': [], 'good': []},
            )
            self.assertEqual(loop.step(NOW)['decision']['action'], 'reload')
            loop.cursors = {'decisions': 41, 'events': 97}
            self.assertTrue(loop.flush(NOW, final=True))
            again = gs.attach(collector, verdict_source=lambda now: None, clock=lambda: NOW)
            self.assertEqual(again.cursors, {'decisions': 41, 'events': 97})
            self.assertEqual(again.mem, json.loads(json.dumps(loop.mem)))
            self.assertEqual([a['action'] for a in again.acts], ['reload'])
            self.assertIsNotNone(again.acts[0]['rowid'])  # a later match still finds its row
            history.close()

    def test_thirty_days_and_fifty_thousand_rows_at_most(self):
        s = Script()
        db = s.history.db
        old, young = NOW - 31 * 86400, NOW - 29 * 86400
        for at in (old, old, young):
            db.execute(
                "INSERT INTO guardian_shadow(at,last_at,kind) VALUES(?,?,'heartbeat')", (at, at)
            )
        db.commit()
        s.loop.flush(NOW)
        self.assertEqual([r['at'] for r in rows(s.history)], [young])
        with mock.patch.object(gs, 'MAX_ROWS', 10):
            for i in range(30):
                db.execute(
                    "INSERT INTO guardian_shadow(at,last_at,kind) VALUES(?,?,'heartbeat')",
                    (NOW, NOW),
                )
            db.commit()
            s.loop.trimmed_at = None
            s.loop.flush(NOW)
            self.assertLessEqual(len(rows(s.history)), 10)

    def test_a_failed_save_keeps_the_batch_and_never_writes_a_row_twice(self):
        s = Script()
        s.step(unloaded(NOW))
        self.assertTrue(s.loop.flush(NOW))
        # G11 holds for an outage now (no reload decided since NOW): shadow_only, an update.
        held = put(unloaded(NOW + 31 * MIN), network__outage={'since': NOW, 'scope': 'network'})
        s.step(held, at=NOW + 31 * MIN)
        yours = live('start', NOW + 32 * MIN, kind='manual')
        s.step(earning(NOW + 32 * MIN), [yours], at=NOW + 32 * MIN)
        pending = len(s.loop.pending)
        self.assertGreater(pending, 1)
        s.history.db.execute('ALTER TABLE guardian_shadow RENAME TO guardian_shadow_away')
        with self.assertLogs('bloom.guardian_shadow', 'ERROR'):
            self.assertFalse(s.loop.flush(NOW + 32 * MIN))
        self.assertEqual(len(s.loop.pending), pending)
        self.assertEqual(s.loop.view()['tick']['readingErrors'], {'flush': 1})
        s.history.db.execute('ALTER TABLE guardian_shadow_away RENAME TO guardian_shadow')
        self.assertTrue(s.loop.flush(NOW + 33 * MIN))
        self.assertEqual(s.loop.pending, [])
        found = s.rows()
        self.assertEqual(len(found), len({r['id'] for r in found}))
        categories = [r['category'] for r in found if r['category']]
        self.assertEqual(categories, ['shadow_only', 'excluded'])

    def test_a_hypothetical_outcome_is_never_a_track_record_attempt(self):
        """A would-act's hypothetical outcome goes on its own decision row; after a relaunch
        (that row no longer in memory) a verify row marked hypothetical carries it. Neither
        reaches the track record: the act didn't happen."""
        s = Script()
        self.assertEqual(s.step(unloaded(NOW))['decision']['action'], 'reload')
        s.loop.would_rows.clear()  # as after a relaunch
        d = s.step(unloaded(NOW + 5 * MIN), at=NOW + 5 * MIN)['decision']
        found = (d['verified']['outcome'], d['verified']['hypothetical'])
        self.assertEqual(found, ('not_fixed', True))
        (verify,) = s.rows("kind='verify'")
        e = json.loads(verify['evidence'])
        self.assertEqual((e['outcome'], e['hypothetical'], e['at']), ('not_fixed', True, NOW))
        (row,) = s.rows("kind='decision' AND action='reload'")
        self.assertNotIn('outcome', json.loads(row['evidence']))
        s.loop.refreshed_at = None
        s.step(unloaded(NOW + 6 * MIN), at=NOW + 6 * MIN)
        self.assertEqual(s.loop.attempts, [])
        self.assertEqual(s.loop.record, {})

    def test_the_track_record_keeps_outcomes_not_written_yet(self):
        """The track record's refresh (every 10 minutes) read only written rows, so an outcome
        still in the batch (up to 5 minutes) was forgotten until the next flush, and G11 would
        try a rung that had failed twice (HeadlessBootstrapShadow: a third bootstrap)."""
        s = Script()
        s.step(unloaded(NOW))
        s.step(unloaded(NOW + 60), [live('reload', NOW + 50)], at=NOW + 60)
        failed = {'model': [PLAN_GEMMA], 'at': NOW + 100, 'memory': False}
        d = s.step(put(unloaded(NOW + 120), local__loadError=failed), at=NOW + 120)
        self.assertEqual(d['decision']['verified']['outcome'], 'not_fixed')
        s.loop.refreshed_at = None  # the refresh is due, nothing written yet
        s.loop.refresh(NOW + 130)
        self.assertEqual([a['outcome'] for a in s.loop.attempts], ['not_fixed'])
        self.assertTrue(s.loop.flush(NOW + 140))
        s.loop.refreshed_at = None
        s.loop.refresh(NOW + 150)
        self.assertEqual([a['outcome'] for a in s.loop.attempts], ['not_fixed'])  # once

    def test_a_busy_history_lock_keeps_the_batch_for_later(self):
        s = Script()
        s.step(unloaded(NOW))
        with mock.patch.object(gs, 'FLUSH_LOCK_SECONDS', 0.05):
            done = threading.Event()
            release = threading.Event()

            def hold():
                with s.history.lock:
                    done.set()
                    release.wait(5)

            thread = threading.Thread(target=hold)
            thread.start()
            done.wait(5)
            try:
                self.assertFalse(s.loop.flush(NOW))
            finally:
                release.set()
                thread.join()
        self.assertTrue(s.loop.pending)
        self.assertTrue(s.loop.flush(NOW))
        self.assertEqual(s.loop.pending, [])


# ---- the switches and the trip (§1 rules 5-7) ----------------------------------------------------


def bundle(root, channel, edition):
    app = pathlib.Path(root) / 'BloomGauge.app'
    resources = app / 'Contents' / 'Resources'
    resources.mkdir(parents=True)
    (app / 'Contents' / 'Info.plist').write_bytes(plistlib.dumps({'BloomReleaseChannel': channel}))
    (resources / 'product-config.json').write_text(json.dumps({'edition': edition}))
    return resources


class SwitchTests(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.dict(os.environ, {gs.ENV: ''})
        patch.start()
        self.addCleanup(patch.stop)

    def collector(self):
        history = History(':memory:')
        home = pathlib.Path('/nonexistent-g11-home')
        return SimpleNamespace(optimizer=SimpleNamespace(home=home), history=history, home=home)

    def test_the_release_switch_keeps_g11_out_of_beta_and_release_builds(self):
        with tempfile.TemporaryDirectory() as temp:
            beta = bundle(pathlib.Path(temp) / 'b', 'beta', 'free')
            local = bundle(pathlib.Path(temp) / 'l', 'local', 'personal')
            self.assertTrue(gs.enabled())  # a run from source
            self.assertIsNotNone(gs.attach(self.collector()))
            with mock.patch.object(gs, 'ROOT', beta), mock.patch.object(
                gs, 'SHADOW_RELEASE_ENABLED', False
            ):  # the switch off: a beta or release build has no shadow loop
                self.assertFalse(gs.enabled())
                self.assertIsNone(gs.attach(self.collector()))
                with mock.patch.object(gs, 'SHADOW_RELEASE_ENABLED', True):
                    self.assertTrue(gs.enabled())
                    self.assertIsNotNone(gs.attach(self.collector()))
            with mock.patch.object(gs, 'ROOT', local):
                self.assertTrue(gs.enabled())  # Andrew's personal build

    def test_the_environment_turns_it_off(self):
        with mock.patch.dict(os.environ, {gs.ENV: '0'}):
            self.assertFalse(gs.enabled())
            self.assertIsNone(gs.attach(self.collector()))
        with mock.patch.dict(os.environ, {gs.ENV: '1'}):
            self.assertTrue(gs.enabled())

    def test_a_file_in_the_data_folder_pauses_it_and_removing_it_resumes(self):
        with tempfile.TemporaryDirectory() as temp:
            s = Script(data_dir=temp)
            self.assertIsNotNone(s.step(earning(NOW)))
            off = pathlib.Path(temp) / gs.OFF_FILE
            off.touch()
            self.assertFalse(gs.enabled(temp))
            self.assertIsNone(s.step(earning(NOW + 15), at=NOW + 15))
            self.assertFalse(s.loop.view()['enabled'])
            waits = iter([False, False, True])
            s.loop.loop(SimpleNamespace(wait=lambda delay: next(waits)))
            self.assertEqual(s.loop.steps, 1)  # nothing stepped while off
            self.assertTrue(s.loop.paused)
            off.unlink()
            self.assertIsNotNone(s.step(earning(NOW + 30), at=NOW + 30))

    def test_a_slow_step_skips_the_next_four_and_five_turn_it_off(self):
        s = Script()
        clock = [NOW]
        s.loop.clock = lambda: clock[0]
        calls = []

        def slow(now=None):
            calls.append(clock[0])
            return {'ms': gs.SLOW_STEP_MS + 50}

        s.loop.step = slow

        def wait(delay):
            clock[0] += gs.STEP_SECONDS
            return len(calls) > 100  # the trip ends the loop long before this

        s.loop.loop(SimpleNamespace(wait=wait))
        self.assertEqual(len(calls), gs.SLOW_TRIP)
        gaps = {round((b - a) / gs.STEP_SECONDS) for a, b in zip(calls, calls[1:])}
        self.assertEqual(gaps, {gs.SKIP_AFTER_SLOW + 1})
        view = s.loop.view()
        self.assertEqual(view['autoOff']['reason'], 'slow_steps')
        self.assertEqual(view['tick']['slowSteps'], gs.SLOW_TRIP)
        self.assertEqual(view['tick']['slowSkips'], gs.SKIP_AFTER_SLOW * (gs.SLOW_TRIP - 1))
        self.assertIsNone(gs.ShadowLoop.step(s.loop, NOW))  # off until relaunch
        errors = s.rows("kind='error'")
        self.assertEqual(json.loads(errors[-1]['evidence'])['autoOff'], 'slow_steps')

    def test_exceptions_stay_inside_and_three_in_ten_minutes_turn_it_off(self):
        s = Script()
        clock = [NOW]
        s.loop.clock = lambda: clock[0]
        calls = []

        def broken(now=None):
            calls.append(clock[0])
            raise RuntimeError('broken on purpose /Users/someone')

        s.loop.step = broken

        def wait(delay):
            clock[0] += gs.STEP_SECONDS
            return len(calls) > 20

        with self.assertLogs('bloom.guardian_shadow', 'ERROR') as logs:
            s.loop.loop(SimpleNamespace(wait=wait))  # never raises
        self.assertEqual(len(calls), gs.ERROR_TRIP)
        self.assertEqual(len([l for l in logs.output if 'step failed' in l]), 1)
        view = s.loop.view()
        self.assertEqual((view['autoOff']['reason'], view['tick']['errors']), ('exceptions', 3))
        errors = [json.loads(r['evidence']) for r in s.rows("kind='error'")]
        self.assertEqual(len(errors), 2)  # one an error row per 10 minutes, and the trip's
        self.assertEqual(errors[0], {'type': 'RuntimeError', 'where': 'loop'})
        self.assertNotIn('/Users', json.dumps(errors))

    def test_contained_errors_below_the_trip_leave_it_running(self):
        s = Script()
        clock = [NOW]
        s.loop.clock = lambda: clock[0]
        results = iter([RuntimeError('once'), None, None, RuntimeError('twice'), None])

        def sometimes(now=None):
            value = next(results, None)
            if isinstance(value, Exception):
                raise value
            return {'ms': 1.0}

        s.loop.step = sometimes
        waits = []

        def wait(delay):
            waits.append(delay)
            clock[0] += 11 * MIN  # errors 11+ minutes apart never add up to a trip
            return len(waits) > 6

        with self.assertLogs('bloom.guardian_shadow', 'ERROR'):
            s.loop.loop(SimpleNamespace(wait=wait))
        self.assertIsNone(s.loop.auto_off)
        self.assertEqual(waits[0], gs.FIRST_DELAY_SECONDS)
        self.assertEqual(set(waits[1:]), {gs.STEP_SECONDS})


# ---- slow is CPU time, not wall time (BK Main, Oct 1) --------------------------------------------


class CpuSlowTests(unittest.TestCase):
    """Night 1 had a step of 830 ms wall but 5 ms CPU (the Mac kept G11's thread waiting): that
    isn't G11 being slow. A step is judged on its CPU time; wall time is still reported."""

    def run_loop(self, s, steps):
        """s.loop.loop() for `steps` waits, the clock moving STEP_SECONDS each."""
        n = [0]

        def wait(delay):
            n[0] += 1
            s.now += gs.STEP_SECONDS
            return n[0] > steps

        s.loop.loop(SimpleNamespace(wait=wait))

    def test_a_wall_slow_cpu_fast_step_is_not_slow(self):
        s = Script()
        calls = []

        def waited(now=None):
            calls.append(now)
            return {'ms': 830.0, 'cpuMs': 5.0}  # night 1's step

        s.loop.step = waited
        self.run_loop(s, 12)
        self.assertEqual(len(calls), 12)  # no step skipped
        self.assertIsNone(s.loop.auto_off)  # 12 in 3 minutes: no trip
        tick = s.loop.view()['tick']
        self.assertEqual((tick['slowSteps'], tick['slowSkips']), (0, 0))

    def test_a_cpu_slow_step_is_slow_and_five_turn_it_off(self):
        s = Script()
        calls = []

        def busy(now=None):
            calls.append(now)
            return {'ms': gs.SLOW_STEP_MS + 20, 'cpuMs': gs.SLOW_STEP_MS + 10}

        s.loop.step = busy
        self.run_loop(s, 100)
        self.assertEqual(len(calls), gs.SLOW_TRIP)
        self.assertEqual(s.loop.auto_off['reason'], 'slow_steps')
        self.assertEqual(s.loop.view()['tick']['slowSteps'], gs.SLOW_TRIP)

    def test_slow_is_cpu_over_the_limit_or_wall_over_the_hang_cap(self):
        self.assertEqual((gs.SLOW_STEP_MS, gs.SHADOW_WALL_HANG_MS), (250, 5000))
        self.assertFalse(gs.slow_step({'ms': 830.0, 'cpuMs': 5.0}))  # night 1's step
        self.assertTrue(gs.slow_step({'ms': 6000.0, 'cpuMs': 0.1}))  # a hang
        self.assertFalse(gs.slow_step({'ms': gs.SHADOW_WALL_HANG_MS, 'cpuMs': 5.0}))
        self.assertTrue(gs.slow_step({'ms': 10.0, 'cpuMs': 300.0}))
        self.assertFalse(gs.slow_step({'ms': gs.SLOW_STEP_MS, 'cpuMs': gs.SLOW_STEP_MS}))
        # The reader's own time (wall less lock waits) is the wall figure where a step has it.
        self.assertFalse(gs.slow_step({'ms': 6000.0, 'ownMs': 40.0, 'cpuMs': 5.0}))
        self.assertTrue(gs.slow_step({'ms': 6000.0, 'ownMs': 5500.0, 'cpuMs': 5.0}))
        # A stand-in step without cpuMs: its wall figure against SLOW_STEP_MS, as before.
        self.assertTrue(gs.slow_step({'ms': 400.0}))
        self.assertFalse(gs.slow_step({'ms': 400.0, 'ownMs': 20.0}))
        self.assertTrue(gs.slow_step({'ms': 400.0, 'cpuMs': None}))

    def test_a_hung_step_is_slow(self):
        """6 s wall, almost no CPU: a hang counts as slow (and five of them turn G11 off)."""
        s = Script()
        calls = []

        def hung(now=None):
            calls.append(now)
            return {'ms': 6000.0, 'cpuMs': 0.2}

        s.loop.step = hung
        self.run_loop(s, 100)
        self.assertEqual(len(calls), gs.SLOW_TRIP)
        self.assertEqual(s.loop.auto_off['reason'], 'slow_steps')
        self.assertEqual(s.loop.view()['tick']['slowSteps'], gs.SLOW_TRIP)

    def test_a_real_step_past_the_hang_cap_is_slow(self):
        with mock.patch.object(gs, 'SHADOW_WALL_HANG_MS', gs.SLOW_STEP_MS + 50):  # a short cap
            s, result = self.real_steps(lambda: time.sleep((gs.SLOW_STEP_MS + 120) / 1000))
        self.assertLess(result['cpuMs'], gs.SLOW_STEP_MS)
        self.assertEqual(s.loop.view()['tick']['slowSteps'], 1)

    def real_steps(self, extra):
        """Two real loop steps with `extra()` run inside the plan step; their results."""
        s = Script()
        s.inputs = earning(NOW)
        results = []
        real_step, real_plan = s.loop.step, gsp.step

        def plan(inputs, mem):
            extra()
            return real_plan(inputs, mem)

        s.loop.step = lambda now=None: results.append(real_step(now)) or results[-1]
        with mock.patch.object(gs.gsp, 'step', plan):
            self.run_loop(s, 1)
        self.assertEqual(len(results), 1)
        return s, results[0]

    def test_a_real_step_that_waits_reports_its_wall_time_and_is_not_slow(self):
        """A step whose thread sleeps past the limit (a descheduled Mac, in effect): wall time
        over SLOW_STEP_MS, CPU time far under; not slow, and the wall time is still reported."""
        s, result = self.real_steps(lambda: time.sleep((gs.SLOW_STEP_MS + 80) / 1000))
        self.assertGreater(result['ms'], gs.SLOW_STEP_MS)
        self.assertLess(result['cpuMs'], gs.SLOW_STEP_MS)
        tick = s.loop.view()['tick']
        self.assertEqual((tick['slowSteps'], tick['slowSkips'], tick['wallSlowSteps']), (0, 0, 1))
        self.assertGreater(tick['maxMs'], gs.SLOW_STEP_MS)  # wall time still in diagnostics
        self.assertGreater(tick['p99Ms'], gs.SLOW_STEP_MS)
        self.assertIsNone(s.loop.auto_off)
        with s.loop.lock:
            s.loop.heartbeat(s.now)
        beat = json.loads(s.rows("kind='heartbeat'")[-1]['evidence'])
        self.assertEqual((beat['slowSteps'], beat['wallSlowSteps']), (0, 1))
        field = s.loop.report_field()  # the problem report's shape is unchanged
        self.assertIsNotNone(field)
        self.assertNotIn('wallSlowSteps', json.dumps(field))
        self.assertEqual(gs.valid_report(field), field)

    def test_a_real_step_that_burns_cpu_past_the_limit_is_slow(self):
        def burn():
            until = time.thread_time() + (gs.SLOW_STEP_MS + 30) / 1000
            while time.thread_time() < until:
                pass

        s, result = self.real_steps(burn)
        self.assertGreater(result['cpuMs'], gs.SLOW_STEP_MS)
        tick = s.loop.view()['tick']
        self.assertEqual(tick['slowSteps'], 1)
        self.assertEqual(s.loop.skip, gs.SKIP_AFTER_SLOW)
        self.assertEqual(tick['wallSlowSteps'], 1)  # its wall time was over the limit too


# ---- the endpoint (§7) and the hook (§8) ---------------------------------------------------------


class ViewTests(unittest.TestCase):
    def test_the_view_has_timing_and_the_comparison(self):
        s = Script()
        fixed = {'cause': 'model_not_loaded', 'action': 'reload', 'at': NOW - 999}
        fixed['outcome'] = 'fixed'
        s.step(put(unloaded(NOW), attempts=[fixed]))
        idle = [live('reload', NOW + 590, who='manager.idle')]
        s.step(put(unloaded(NOW + 600), attempts=[fixed]), idle, at=NOW + 600)
        view = s.loop.view(NOW + 600)
        self.assertEqual(
            sorted(view),
            sorted(
                [
                    'enabled', 'version', 'since', 'switches', 'paused', 'autoOff', 'tick',
                    'rows', 'now', 'open', 'waitingLive', 'counts', 'recent', 'trackRecord',
                ]
            ),
        )  # fmt: skip
        tick = view['tick']
        for key in ('count', 'p50Ms', 'p99Ms', 'maxMs', 'cpuP50Ms', 'cpuP99Ms', 'cpuMaxMs',
                    'errors', 'slowSteps', 'slowSkips', 'coverage24h'):  # fmt: skip
            self.assertIn(key, tick)
        self.assertEqual(tick['count'], 2)
        self.assertEqual(view['autoOff'], {'on': False, 'reason': None, 'at': None})
        self.assertEqual(view['counts']['24h']['timing'], 1)
        self.assertEqual(view['recent'][0]['category'], 'timing')
        self.assertEqual(view['version'], 'g11.1')
        self.assertIs(view['switches']['release'], gs.SHADOW_RELEASE_ENABLED)
        json.dumps(view, allow_nan=False)
        self.assertEqual(
            view['trackRecord']['model_not_loaded|reload'], {'n': 1, 'fixed': 1, 'p': 0.9}
        )


class RouteTests(RemoteHTTPBase):
    def test_the_route_is_the_mac_s_only_404_without_g11_503_on_error(self):
        collector = self.local.RequestHandlerClass.collector
        self.assertIsNotNone(collector.guardian_shadow)  # a run from source has G11
        body = json.loads(self.read(self.local, '/api/guardian/shadow').read())
        self.assertEqual(body['version'], 'g11.1')
        self.assertIn('p99Ms', body['tick'])
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.read(self.phone, '/api/guardian/shadow', self.headers)
        self.assertEqual(caught.exception.code, 404)  # no phone data (design §1)
        with mock.patch.object(collector.guardian_shadow, 'view', side_effect=OSError):
            with self.assertLogs('bloom.collector', 'ERROR'):
                with self.assertRaises(urllib.error.HTTPError) as caught:
                    self.read(self.local, '/api/guardian/shadow')
        self.assertEqual(caught.exception.code, 503)
        shadow, collector.guardian_shadow = collector.guardian_shadow, None
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.read(self.local, '/api/guardian/shadow')
        self.assertEqual(caught.exception.code, 404)
        collector.guardian_shadow = shadow
        collector.close()
        collector.history.close()


class HookTests(unittest.TestCase):
    def test_a_failing_final_save_never_stops_the_quit(self):
        from collector import Collector

        shadow = mock.Mock()
        shadow.flush.side_effect = RuntimeError('broken on purpose')
        names = ('support_reports', 'usage', 'discovery', 'machines')
        parts = {name: mock.Mock() for name in names}
        stop = threading.Event()
        quitting = SimpleNamespace(
            outside_alarm=None, guardian_shadow=shadow, stop=stop, helper=None, **parts
        )
        with self.assertLogs('bloom.collector', 'ERROR') as logs:
            Collector.close(quitting)
        shadow.flush.assert_called_once_with(final=True)
        self.assertTrue(stop.is_set())
        for part in parts.values():
            part.close.assert_called_once_with()
        self.assertIn('Shadow loop final save failed', logs.output[0])


# ---- the problem report's field (Andrew, Sep 29) -------------------------------------------------


class ReportFieldTests(unittest.TestCase):
    def field_after(self, script):
        script.loop.flush(script.now)
        return script.loop.report_field(script.now)

    def test_counts_and_codes_only_bounded_and_valid(self):
        s = Script()
        s.step(unloaded(NOW))
        watchdog = live('restart', NOW + 290, who='manager.watchdog')
        s.step(unloaded(NOW + 300), [watchdog], at=NOW + 300)
        yours = live('start', NOW + 390, who='manual.start', kind='manual')
        s.step(earning(NOW + 400), [yours], at=NOW + 400)
        s.step(earning(NOW + 530), at=NOW + 530)  # recovered: the reload met live's restart
        field = self.field_after(s)
        self.assertEqual(sorted(field), sorted(gs.REPORT_KEYS + gs.REPORT_OPTIONAL))
        self.assertEqual(type(field['cpuP99ms']), int)  # the worst hour's CPU p99, beta 57
        self.assertLessEqual(field['cpuP99ms'], gs.REPORT_MS_MAX)
        self.assertEqual(field['v'], 'g11.1')
        self.assertEqual((field['different'], field['excluded'], field['agree']), (1, 1, 0))
        self.assertEqual(field['top'], [['health.dark', 1]])
        self.assertEqual(field['steps'], 4)
        self.assertEqual(field['days'], 1)
        self.assertIs(gs.valid_report(field), field)
        self.assertEqual(support_reports.shadow_field(field), field)  # both checks agree
        text = json.dumps(field)
        self.assertNotIn(PLAN_GEMMA, text)  # no model names: the report has none
        self.assertLess(len(text), 400)

    def test_cpu_p99_is_optional_and_bounded(self):
        """cpuP99ms (beta 57) may be absent (older Macs, no CPU times yet); when there it is
        an int 0..60000 like p99ms, and no other extra key passes."""
        base = {k: 0 for k in gs.REPORT_COUNTS}
        base.update(v=gs.REPORT_VERSION, on=True, top=[], p99ms=12, autoOff=False)
        self.assertIs(gs.valid_report(base), base)
        self.assertEqual(support_reports.shadow_field(base), base)
        for cpu in (0, 41, gs.REPORT_MS_MAX):
            field = {**base, 'cpuP99ms': cpu}
            self.assertIs(gs.valid_report(field), field)
            self.assertEqual(support_reports.shadow_field(field), field)
        for bad in ({'cpuP99ms': 60001}, {'cpuP99ms': -1}, {'cpuP99ms': 1.5},
                    {'cpuP99ms': None}, {'cpuP99ms': '4'}, {'cpuP99ms': True}, {'wallP50ms': 3}):
            with self.subTest(bad=bad):
                self.assertIsNone(gs.valid_report({**base, **bad}))
                self.assertIsNone(support_reports.shadow_field({**base, **bad}))

    def test_the_hold_gates_are_sent_as_themselves_not_other(self):
        """gate.busy (serving now), gate.update and gate.update_wave (W2) and gate.demand (W8)
        lead decisions; the report field carries each by name (Oct 3)."""
        codes = ('gate.busy', 'gate.update', 'gate.update_wave', 'gate.demand')
        for code in codes:
            with self.subTest(code=code):
                self.assertIn(code, gs.REPORT_CODES)
                s = Script()
                s.history.db.execute(
                    "INSERT INTO guardian_shadow(at,last_at,kind,category,reasons) "
                    "VALUES(?,?,'live','live_only',?)",
                    (NOW, NOW, json.dumps([code, 'health.stall_confirmed'])),
                )
                s.history.db.commit()
                field = s.loop.report_field(NOW)
                self.assertEqual(field['top'], [[code, 1]])
                self.assertIs(gs.valid_report(field), field)
                self.assertEqual(support_reports.shadow_field(field), field)
        self.assertIn(gsp.DEMAND_GATE, gs.REPORT_CODES)  # the plan's own constant

    def test_an_unknown_code_is_other_and_counts_are_capped(self):
        s = Script()
        db = s.history.db
        for i in range(12):
            db.execute(
                "INSERT INTO guardian_shadow(at,last_at,kind,category,reasons) "
                "VALUES(?,?,'live','live_only',?)",
                (NOW - i, NOW - i, json.dumps(['something.new=%d' % i])),
            )
        db.commit()
        with mock.patch.object(gs, 'REPORT_COUNT_MAX', 5):
            field = s.loop.report_field(NOW)
        self.assertEqual(field['liveOnly'], 5)
        self.assertEqual(field['top'], [['other', 5]])
        self.assertIsNotNone(field)

    def test_only_a_problem_report_carries_it_and_only_with_g11(self):
        """The collector's own G11 gives the problem report its field (support_reports builds
        it); the Diagnostics export never carries it (review S5)."""
        import diagnostics
        from cache_permission import cache_permission
        from collector import Collector

        sudo = mock.Mock(return_value=mock.Mock(returncode=1, stdout=''))
        refused = lambda runner: cache_permission(sudo)  # never asks this Mac's sudo
        with tempfile.TemporaryDirectory() as temp, mock.patch(
            'manual_selection.cache_permission', refused
        ):
            collector = Collector(temp)
            try:
                self.assertIsNotNone(collector.guardian_shadow)
                collector.collect(time.time())
                field = support_reports.shadow_report(collector)
                self.assertIsNotNone(field)
                self.assertEqual(support_reports.shadow_field(field), field)
                self.assertNotIn('guardianShadow', diagnostics.build_report(collector))
                summary = support_reports.summary({'guardianShadow': field})
                self.assertNotIn('guardianShadow', summary)
                reports = support_reports.SupportReports(collector, capture=lambda remote: {})
                self.assertEqual(reports.shadow(), field)
                collector.guardian_shadow = None
                self.assertIsNone(support_reports.shadow_report(collector))
            finally:
                collector.close()
                collector.history.close()



class FixPassTests(unittest.TestCase):
    """The review's nits fixed in the fix pass (REVIEW-G11.md)."""

    def test_n1_the_drained_restore_is_filed_under_closed(self):
        self.assertIn("'optimizer.restore-drained'", (NATIVE / 'optimizer.py').read_text())
        self.assertEqual(gsp.WHO_CAUSE['optimizer.restore-drained'], 'closed')

    def test_n3_the_final_flush_never_waits_forever_on_a_stuck_one(self):
        s = Script()
        s.step(unloaded(NOW))
        s.loop.flush_lock.acquire()  # the loop's own flush, stuck in a busy wait
        try:
            with mock.patch.object(gs, 'FINAL_FLUSH_SECONDS', 0.05):
                self.assertFalse(s.loop.flush(NOW, final=True))
        finally:
            s.loop.flush_lock.release()
        self.assertEqual(s.loop.view(NOW)['tick']['readingErrors'], {'flush_busy': 1})
        self.assertTrue(s.loop.flush(NOW, final=True))

    def test_n4_a_failed_flush_waits_a_minute_before_the_next_try(self):
        s = Script()
        s.step(unloaded(NOW))
        s.history.db.execute('ALTER TABLE guardian_shadow RENAME TO guardian_shadow_away')
        later = NOW + gs.FLUSH_SECONDS + 1
        with self.assertLogs('bloom.guardian_shadow', 'ERROR'):
            s.loop.maybe_flush(later)
        self.assertEqual(s.loop.flush_failed_at, later)
        with mock.patch.object(s.loop, 'flush') as flush:
            s.loop.maybe_flush(later + 15)
            flush.assert_not_called()
            s.loop.maybe_flush(later + gs.FLUSH_RETRY_SECONDS)
            flush.assert_called_once()
        s.history.db.execute('ALTER TABLE guardian_shadow_away RENAME TO guardian_shadow')
        s.loop.maybe_flush(later + gs.FLUSH_RETRY_SECONDS)
        self.assertIsNone(s.loop.flush_failed_at)
        self.assertEqual(s.loop.pending, [])

    def test_n5_an_error_while_counting_an_error_never_ends_the_thread(self):
        s = Script()
        waits = iter([False, False, True])

        class Stop:
            def wait(self, delay):
                return next(waits)

        with mock.patch.object(s.loop, 'step', side_effect=RuntimeError('step')), mock.patch.object(
            s.loop, 'contain', side_effect=RuntimeError('contain')
        ) as contain:
            s.loop.loop(Stop(), first_delay=0)  # returns: the thread ends only when told
        self.assertEqual(contain.call_count, 2)

    def test_n6_a_comparison_settled_after_a_relaunch_keeps_its_subtype(self):
        with tempfile.TemporaryDirectory() as temp:
            history = History(pathlib.Path(temp) / 'history.sqlite3')
            collector = SimpleNamespace(
                optimizer=SimpleNamespace(home=pathlib.Path(temp)), history=history, home=temp
            )
            loop = gs.attach(collector, verdict_source=lambda now: None, clock=lambda: NOW)
            loop.gather = lambda now: (
                unloaded(now),
                {'cursors': dict(loop.cursors), 'stall': [], 'good': []},
            )
            loop.step(NOW)
            self.assertTrue(loop.flush(NOW, final=True))
            again = gs.attach(collector, verdict_source=lambda now: None, clock=lambda: NOW)
            act = again.acts[0]
            before = rows(history, 'id=?', (act['rowid'],))[0]
            act['subtype'] = 'no_live'
            again.settle(act, 'shadow_only')
            self.assertTrue(again.flush(NOW + 31 * MIN))
            after = rows(history, 'id=?', (act['rowid'],))[0]
            self.assertEqual(after['category'], 'shadow_only')
            evidence = json.loads(after['evidence'])
            self.assertEqual(evidence.pop('subtype'), 'no_live')
            self.assertEqual(evidence, json.loads(before['evidence'] or '{}'))
            history.close()

    def test_n8_only_a_served_test_request_makes_the_key_ready(self):
        s = Script()
        failed = 'Test request through Darkbloom failed (timeout).'
        s.loop.note_stall('stall-nudge', NOW, failed)
        self.assertIsNone(s.loop.nudge)
        s.loop.note_stall('stall-nudge', NOW, 'Test request through Darkbloom was served.')
        self.assertEqual(s.loop.nudge, 'self-route')
        s.loop.note_stall('stall-nudge', NOW, failed)  # it worked before: still ready
        self.assertEqual(s.loop.nudge, 'self-route')
        local = 'Test request to the local engine (no API key stored) was served.'
        s.loop.note_stall('stall-nudge', NOW, local)
        self.assertEqual(s.loop.nudge, 'local')

    def test_n11_a_build_without_g11_says_so_only_at_debug(self):
        collector = SimpleNamespace(optimizer=None, history=None)
        with mock.patch.object(gs, 'build_allows', return_value=False), self.assertLogs(
            'bloom.guardian_shadow', 'DEBUG'
        ) as logs:
            self.assertIsNone(gs.attach(collector))
        self.assertEqual([r.levelname for r in logs.records], ['DEBUG'])

    def test_n12_inputs_too_long_to_keep_are_counted(self):
        s = Script()
        self.assertIsNone(s.loop.inputs_text({'x': 'y' * gs.INPUTS_MAX}))
        self.assertIsNotNone(s.loop.inputs_text({'x': 'y'}))
        self.assertEqual(s.loop.view(NOW)['rows']['inputsDropped'], 1)

    def test_n14_a_live_row_noted_during_a_step_waits_for_the_next(self):
        s = Script()
        s.loop.note_live([live('reload', NOW - 30, who='shadow.reload')])
        late = live('restart', NOW - 5, who='shadow.restart')
        real = s.gather

        def racing(now):
            inputs, commit = real(now)
            commit['noted'] = len(inputs['live'])
            s.loop.note_live([late])  # after the step read its rows, before it commits
            return inputs, commit

        s.loop.gather = racing
        s.step(unloaded(NOW))
        self.assertEqual(s.loop.injected, [late])
        with s.loop.lock:
            found = gs.ShadowLoop.read_live(s.loop, NOW)
        self.assertEqual((found[0][-1], found[4]), (late, 1))


# ---- G11's own read-only reader (BK Main, Sep 30: G11-LIVE-DBBUSY.md §5) -------------------------


class BusyReader:
    """G11's real reader whose first `busy` reads wait `seconds` and fail as SQLite's busy
    error does (a WAL reader can't be made busy for real while other connections are open)."""

    def __init__(self, reader, busy=1, seconds=0.0):
        self.reader, self.busy, self.seconds, self.calls = reader, busy, seconds, 0

    def execute(self, sql, args=()):
        self.calls += 1
        if self.busy > 0:
            self.busy -= 1
            time.sleep(self.seconds)
            raise sqlite3.OperationalError('database is locked')
        return self.reader.execute(sql, args)

    def close(self):
        self.reader.close()


class Once:
    """A stop event: `before(n)` runs on the loop's thread before wait n (1-based); the loop
    steps once (wait 1), then ends (wait 2)."""

    def __init__(self, before=None):
        self.calls, self.before = 0, before

    def wait(self, delay):
        self.calls += 1
        if self.before:
            self.before(self.calls)
        return self.calls > 1


class ReaderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = pathlib.Path(self.temp.name).resolve() / 'history.sqlite3'
        self.history = History(self.path)
        self.addCleanup(self.history.db.close)
        db = self.history.db
        db.execute(
            'CREATE TABLE opt_events(id INTEGER PRIMARY KEY,account TEXT,device TEXT,at REAL,'
            'kind TEXT,model TEXT,detail TEXT,downtime REAL DEFAULT 0)'
        )
        db.commit()
        self.loop = self.attach(self.history)
        db.execute(  # a fixed reload in the track record: refresh() reads it
            "INSERT INTO guardian_shadow(at,last_at,kind,action,evidence) "
            "VALUES(?,?,'verify','reload',?)",
            (NOW - 600, NOW - 600, json.dumps({'at': NOW - 600, 'cause': 'x', 'outcome': 'ok'})),
        )
        self.event(NOW - 5)
        db.commit()

    def attach(self, history):
        home = pathlib.Path(self.temp.name)
        optimizer = SimpleNamespace(home=home)
        collector = SimpleNamespace(optimizer=optimizer, history=history, home=home)
        loop = gs.ShadowLoop(collector, lambda now: None, lambda: NOW, None)

        def gather(now):  # the plan's inputs from the test, the live rows from the database
            found, cursors, stall, good, noted = loop.read_live(now)
            inputs = earning(now)
            inputs['live'] = found
            return inputs, {'cursors': cursors, 'stall': stall, 'good': good, 'noted': noted}

        loop.gather = gather
        return loop

    def event(self, at):
        self.history.db.execute(
            "INSERT INTO opt_events(at,kind,model,detail) VALUES(?,'stall-probe',?,'')",
            (at, PLAN_GEMMA),
        )
        self.history.db.commit()

    def hold_history_lock(self):
        """The shared history lock, held by another thread until the returned event is set."""
        held, release = threading.Event(), threading.Event()

        def hold():
            with self.history.lock:
                held.set()
                release.wait(10)

        thread = threading.Thread(target=hold)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(release.set)
        self.assertTrue(held.wait(5))
        return release

    def test_its_own_reader_is_read_only_on_its_thread_and_closed_at_stop(self):
        """The loop opens the reader on its own thread; a step's reads use it while another
        thread holds the shared history lock (no wait, no busy read, not slow); it refuses a
        write and any other thread; the loop's end closes it. Writes still take the shared
        lock (the end's flush waits for the holder)."""
        release = self.hold_history_lock()
        seen, checked, stepped = {}, threading.Event(), threading.Event()

        def before(n):
            if n != 2:
                return
            reader = seen['reader'] = self.loop.reader
            seen['thread'] = (self.loop.reader_thread, threading.get_ident())
            with self.loop.lock:
                seen['tick'] = self.loop.timing()
            try:
                reader.execute("INSERT INTO cache VALUES('g11-test',1,'x')")
            except sqlite3.OperationalError as error:
                seen['write'] = str(error)
            stepped.set()
            checked.wait(10)
            release.set()  # the end's flush needs the shared lock

        thread = threading.Thread(
            target=self.loop.loop, args=(Once(before),), kwargs={'first_delay': 0}
        )
        thread.start()
        self.assertTrue(stepped.wait(10))
        with self.assertRaises(sqlite3.ProgrammingError):  # another thread: refused
            seen['reader'].execute('SELECT 1')
        self.assertEqual(self.loop.read_db('SELECT 1'), None)  # here: the shared lock, busy
        self.assertEqual(self.loop.source_errors['view_busy'], 1)
        checked.set()
        thread.join(10)
        self.assertFalse(thread.is_alive())
        self.assertEqual(seen['thread'][0], seen['thread'][1])
        self.assertIn('readonly', seen['write'])
        self.assertIsNone(self.loop.reader)
        with self.assertRaises(sqlite3.ProgrammingError):  # closed at the loop's end
            seen['reader'].execute('SELECT 1')
        last = self.loop.last
        self.assertEqual((last['busyReads'], last['skippedReads']), (0, 0))
        self.assertLess(last['waitMs'], 50)
        self.assertEqual(seen['tick']['reader'], 'own')
        self.assertEqual(seen['tick']['slowSteps'], 0)
        self.assertEqual([a['outcome'] for a in self.loop.attempts], ['ok'])  # read
        self.assertEqual(self.loop.cursors['events'], 1)
        self.assertEqual(self.loop.timing()['reader'], 'shared')
        self.history.db.commit()
        cached = self.history.db.execute('SELECT 1 FROM cache WHERE key=?', (gs.KEY,)).fetchall()
        self.assertEqual(len(cached), 1)  # the end's flush, through the shared connection
        self.assertEqual(
            self.history.db.execute("SELECT 1 FROM cache WHERE key='g11-test'").fetchall(), []
        )

    def test_a_busy_read_skips_the_rest_of_the_step_and_is_not_slow(self):
        """A busy read on its own reader: the step's other reads are skipped (its live rows
        are unknown this step: the cursor stays), the wait isn't G11's own time (no slow step
        even when the wait is longer than SLOW_STEP_MS), and view() reports it apart."""
        self.assertIsNotNone(self.loop.open_reader())
        self.addCleanup(self.loop.close_reader)
        wait = (gs.SLOW_STEP_MS + 100) / 1000
        self.loop.reader = busy = BusyReader(self.loop.reader, busy=1, seconds=wait)
        results = []
        real_step = self.loop.step
        self.loop.step = lambda now=None: results.append(real_step(now)) or results[-1]
        self.loop.run_steps(Once(), 0)
        result = results[0]
        self.assertEqual(busy.calls, 1)  # refresh's first read: busy; nothing else read
        self.assertEqual((result['busyReads'], result['skippedReads']), (1, 4))
        self.assertGreater(result['ms'], gs.SLOW_STEP_MS)
        self.assertGreaterEqual(result['waitMs'], wait * 1000 - 5)
        self.assertLess(result['ownMs'], gs.SLOW_STEP_MS)
        self.assertEqual(self.loop.cursors['events'], 0)  # unknown this step: read next step
        self.assertEqual(self.loop.attempts, [])
        tick = self.loop.view(NOW)['tick']
        self.assertEqual((tick['slowSteps'], tick['slowSkips']), (0, 0))
        self.assertEqual((tick['busyReads'], tick['busySteps'], tick['skippedReads']), (1, 1, 4))
        self.assertGreaterEqual(tick['lockWaitMaxMs'], wait * 1000 - 5)
        self.assertEqual(tick['lockWaitP99Ms'], tick['lockWaitMaxMs'])
        self.assertEqual(tick['readingErrors'], {'db_busy': 1})
        self.assertGreater(tick['maxMs'], gs.SLOW_STEP_MS)  # wall time still reported
        self.assertIsNone(self.loop.auto_off)
        self.loop.refreshed_at = None
        later = self.loop.step(NOW + 15)  # the next step reads them
        self.assertEqual((later['busyReads'], later['skippedReads']), (0, 0))
        self.assertEqual(self.loop.cursors['events'], 1)
        self.assertEqual([a['outcome'] for a in self.loop.attempts], ['ok'])

    def test_without_its_reader_a_held_shared_lock_is_one_wait_and_not_slow(self):
        """The fallback (no file to open read-only, or it can't be read): reads take the shared
        lock as before, but one busy read skips the rest, so a step waits LOCK_WAIT_SECONDS at
        most, and that wait isn't a slow step."""
        self.loop.db_path = str(pathlib.Path(self.temp.name) / 'missing' / 'history.sqlite3')
        self.assertIsNone(self.loop.open_reader())
        junk = pathlib.Path(self.temp.name) / 'junk.sqlite3'
        junk.write_bytes(b'not a database' * 100)
        self.loop.db_path = str(junk)
        self.assertIsNone(self.loop.open_reader())  # opens, can't be read: closed again
        self.assertIsNone(self.loop.reader)
        self.loop.db_path = None  # an in-memory history
        release = self.hold_history_lock()
        results = []
        real_step = self.loop.step
        self.loop.step = lambda now=None: results.append(real_step(now)) or results[-1]

        def before(n):
            if n == 2:
                release.set()

        self.loop.loop(Once(before), first_delay=0)
        result = results[0]
        self.assertEqual((result['busyReads'], result['skippedReads']), (1, 4))
        self.assertLess(result['ms'], 1000 * gs.LOCK_WAIT_SECONDS + 200)  # one wait, not five
        self.assertGreaterEqual(result['waitMs'], 1000 * gs.LOCK_WAIT_SECONDS - 10)
        self.assertLess(result['ownMs'], gs.SLOW_STEP_MS)
        tick = self.loop.view(NOW)['tick']
        self.assertEqual((tick['slowSteps'], tick['reader']), (0, 'shared'))
        self.assertEqual(tick['readingErrors'], {'db_busy': 1})
        self.loop.refreshed_at = None
        later = self.loop.step(NOW + 15)  # the lock is free: the shared path reads as before
        self.assertEqual((later['busyReads'], later['skippedReads']), (0, 0))
        self.assertEqual(self.loop.cursors['events'], 1)
        self.assertEqual([a['outcome'] for a in self.loop.attempts], ['ok'])

    def test_a_slow_step_of_its_own_still_counts(self):
        """Only the waits are taken out: G11's own time over SLOW_STEP_MS is still slow."""
        s = Script()
        s.loop.step = lambda now=None: {'ms': gs.SLOW_STEP_MS + 80, 'ownMs': gs.SLOW_STEP_MS + 10}
        s.loop.run_steps(Once(), 0)
        self.assertEqual(s.loop.slow_steps, 1)
        s = Script()
        s.loop.step = lambda now=None: {'ms': gs.SLOW_STEP_MS + 80, 'ownMs': gs.SLOW_STEP_MS - 10}
        s.loop.run_steps(Once(), 0)
        self.assertEqual(s.loop.slow_steps, 0)

    def test_its_writes_still_go_through_the_shared_lock(self):
        """With its reader open, a flush still writes through the history's own connection
        under the shared lock: it waits for the lock and gives up when it stays busy."""
        self.assertIsNotNone(self.loop.open_reader())
        self.addCleanup(self.loop.close_reader)
        self.loop.step(NOW)
        with self.loop.lock:
            self.loop.heartbeat(NOW + 60)
        release = self.hold_history_lock()
        with mock.patch.object(gs, 'FLUSH_LOCK_SECONDS', 0.05):
            self.assertFalse(self.loop.flush(NOW + 60))
        self.assertEqual(self.loop.source_errors['flush_busy'], 1)
        release.set()
        self.assertTrue(self.loop.flush(NOW + 60))
        self.history.db.commit()
        beats = self.loop.read_db("SELECT evidence FROM guardian_shadow WHERE kind='heartbeat'")
        self.assertEqual(len(beats), 1)  # written, and visible to its reader
        self.assertEqual(json.loads(beats[0][0])['busyReads'], 0)


class StuckProbeRuntimeTests(unittest.TestCase):
    """Beta 57: the runtime's serving.probe is the live ladder's own grounds for its test request
    through a request with no progress (stall_control.stuck_reading); live's first such test
    request is compared with G11's, its repeats are excluded as the ladder's other repeats."""

    def reading(self, grounds, hold='busy'):
        spell = {'basis': 'exact', 'since': NOW - 900, 'progressAt': NOW - 700, 'gpu': 0.0}
        loop = SimpleNamespace(o=SimpleNamespace(
            serving_now=SimpleNamespace(latest=lambda now: spell),
            stall=SimpleNamespace(stuck_reading=lambda now: grounds),
        ))  # fmt: skip
        with mock.patch.object(gs.serving_now, 'reading', return_value={'hold': hold}):
            return gs.ShadowLoop.serving_reading(loop, {}, NOW)

    def test_the_ladder_s_grounds_while_the_request_holds(self):
        self.assertEqual(self.reading(True)['probe'], gsp.BUSY_STUCK)
        for grounds in (False, None):
            self.assertIsNone(self.reading(grounds)['probe'])
        self.assertIsNone(self.reading(True, hold='busy-cap')['probe'])

    def test_live_s_first_stuck_probe_is_compared_its_repeat_excluded(self):
        import serving_now

        spell = {'basis': 'exact', 'since': NOW - 900, 'progressAt': NOW - 700, 'gpu': 0.0}
        first = serving_now.stuck_text(spell, NOW, 800)
        again = serving_now.stuck_text(spell, NOW, 800, repeat=True)
        self.assertEqual(gs.live_from_event((1, NOW, 'stall-probe', 'a', first))['who'],
                         'stall.probe')  # fmt: skip
        self.assertEqual(gs.live_from_event((2, NOW, 'stall-probe', 'a', again))['kind'], 'manual')


if __name__ == '__main__':
    unittest.main()
