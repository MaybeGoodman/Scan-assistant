"""P2.3 fault injection: real process kills, reloads from disk, and a counting stand-in for the host."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock
from zipfile import ZipFile

from PIL import Image, ImageDraw

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS))
from test_pipeline import document, fill, pipeline, read, write  # noqa: E402
import test_p1_figures as fixtures  # noqa: E402
import test_v130_regression as groups  # noqa: E402
from test_pdf_batches import make_pdf  # noqa: E402
from _common import TaskBusy, sha256, task_lock  # noqa: E402
import docx_render_review as pages  # noqa: E402
import exam_report  # noqa: E402
import figure_workflow as flow  # noqa: E402
import host_requests as requests  # noqa: E402
import pdf_batches  # noqa: E402
from crash_child import KILLED, fake_office  # noqa: E402
from prepare_pdf import prepare  # noqa: E402


def child(module, function, *args, kill=None, page_count=None, **kwargs):
    """Run in a new process. Returns None when the injected kill fired."""
    spec = dict(module=module, function=function, args=[str(a) for a in args], kwargs=kwargs, pages=page_count)
    if kill:
        spec['kill'] = dict(zip(('target', 'when', 'nth'), (*kill, 1)[:3]))
    done = subprocess.run([sys.executable, '-X', 'utf8', str(TESTS / 'crash_child.py'), json.dumps(spec)],
                          capture_output=True, text=True, encoding='utf-8')
    if done.returncode == KILLED:
        return None
    if done.returncode or not done.stdout.strip():
        raise AssertionError(done.stderr)
    return json.loads(done.stdout.strip().splitlines()[-1])


def picture(path, x=150):
    image = Image.new('RGB', (800, 600), 'white')
    ImageDraw.Draw(image).rectangle([x, 180, x + 300, 440], outline='black', width=6)
    image.save(path)
    return Path(path)


def word_parts(path):
    with ZipFile(path) as package:
        return {name: package.read(name) for name in package.namelist()
                if name == 'word/document.xml' or name.startswith('word/media/')}


class Case(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.doc = document(self.root)
        self.f = self.doc['figure_task']['figures'][0]
        self.state = self.root / 'exam-work/exam.state.json'
        self.source = self.root / 'source.png'

    def save(self):
        return write(self.root / 'input.json', self.doc)

    def options(self, fmt='docx', name='out', **extra):
        output = self.root / (name + ('.docx' if fmt == 'docx' else ''))
        return {**dict(source=str(self.source), fmt=fmt, word_confirmed=fmt == 'docx', image_mode='redraw',
                       output=str(output)), **extra}

    def run_exam(self, run_id='exam', **kwargs):
        return pipeline.run_command(self.save(), run_id, **self.options(**kwargs))

    def assertKilled(self, result):
        self.assertIsNone(result, 'the injected kill did not fire')

    def resumed(self, state=None):
        rows = pipeline.resume(self.root)['runs']
        return next(r for r in rows if r['state'] == str(state or self.state))


class HostRequestTests(Case):
    """Interruptions 2 and 3: between the host and the local files, before pipeline.py has even started."""

    def setUp(self):
        super().setUp()
        self.f.update(figure_type='illustration', drawing={})
        self.calls = []

    def host(self, operation, x=150):
        """The simulated paid call. Every invocation counts."""
        self.calls.append(operation['operation_id'])
        for index, path in enumerate(operation['save_as'].values()):
            picture(self.root / path, x + 20 * index)

    def plan(self):
        return requests.plan(self.save(), self.source)

    def send(self, *targets, **kwargs):
        return requests.send(self.save(), self.source, list(targets or ['f1']), **kwargs)

    def recover(self, times=2):
        """What a new session does: reconcile, then request only what the plan still calls missing."""
        for _ in range(times):
            requests.reconcile(self.root)
            todo = self.plan()['to_send']
            if todo:
                operation = self.send(*todo)
                self.host(operation)
                requests.receive(self.root, operation['operation_id'])
        return requests.overview(self.root)

    def test_uninterrupted_round_trip(self):
        self.assertFalse((self.root / requests.LEDGER).exists())
        self.assertEqual(self.recover()['requests'][0]['stage'], 'attachment_verified')
        self.assertEqual(len(self.calls), 1)
        bound = requests.bind(self.save(), self.source, self.root / 'bound.json')
        self.assertEqual(bound['attached'], ['f1'])
        self.assertEqual(requests.bind(self.save(), self.source, self.root / 'bound.json')['attached'], ['f1'])
        state = pipeline.run_command(self.root / 'bound.json', 'exam', **self.options())
        self.assertEqual(state['status'], 'awaiting_review')
        self.assertEqual(requests.overview(self.root)['requests'][0]['stage'], 'awaiting_review')
        pipeline.review_command(self.state, fill(state))
        self.assertEqual(requests.overview(self.root)['requests'][0]['stage'], 'completed')

    def test_killed_after_sending_never_resends(self):
        source = self.save()
        self.assertKilled(child('host_requests', 'send', source, self.source, targets=['f1'],
                                kill=('host_requests._save', 'after')))
        operation = read(self.root / requests.LEDGER)['operations'][0]
        for _ in range(2):
            view = self.recover(1)
            self.assertEqual(view['requests'][0]['stage'], 'request_unknown')
            self.assertEqual(self.plan()['jobs'][0]['reason'], 'request_unknown')
            self.assertEqual(self.send()['action'], 'blocked')
        self.assertEqual(self.calls, [])
        shown = pipeline.resume(self.root)['host_requests'][0]
        self.assertEqual((shown['unknown_requests'], shown['requests'][0]['target']), (1, 'f1'))
        # The result arrives late, twice, and under one request id.
        picture(self.root / operation['targets']['f1']['save_as'])
        first = requests.receive(self.root, operation['operation_id'], request_id='host-9')
        again = requests.receive(self.root, operation['operation_id'], request_id='host-9')
        self.assertEqual((first['results']['f1'], again['results']['f1']), ('recorded', 'already_recorded'))
        self.assertEqual(self.recover()['request_count'], 1)
        self.assertEqual(self.calls, [])

    def test_killed_before_registration_leaves_nothing_sent(self):
        self.assertKilled(child('host_requests', 'send', self.save(), self.source, targets=['f1'],
                                kill=('host_requests._save', 'before')))
        self.assertEqual(self.plan()['to_send'], ['f1'])

    def test_landed_file_is_bound_once(self):
        operation = self.send()
        self.host(operation)
        self.assertKilled(child('host_requests', 'receive', self.root, operation['operation_id'],
                                kill=('host_requests._save', 'before')))
        self.assertIn('reconcile', requests.overview(self.root)['requests'][0]['next_action'])
        self.assertEqual(requests.reconcile(self.root)['bound'], ['f1'])
        self.assertEqual(requests.reconcile(self.root)['bound'], [])
        self.recover()
        self.assertEqual(len(self.calls), 1)

    def test_normalizing_survives_a_kill_between_renames(self):
        operation = self.send()
        landed = self.root / operation['save_as']['f1']
        gray = Image.new('RGB', (800, 600), (242, 240, 235))
        ImageDraw.Draw(gray).rectangle([150, 180, 450, 440], outline=(30, 30, 30), width=6)
        gray.save(landed)
        self.assertEqual(requests.reconcile(self.root)['bound'], [])
        self.assertKilled(child('host_requests', 'receive', self.root, operation['operation_id'], normalize=True,
                                kill=('os.replace', 'after')))
        self.assertFalse(landed.exists())
        self.assertEqual(requests.reconcile(self.root, normalize=True)['bound'], ['f1'])
        self.assertTrue(landed.is_file())
        self.assertEqual(self.recover()['request_count'], 1)

    def test_bad_files_are_not_bound(self):
        operation = self.send()
        landed = self.root / operation['save_as']['f1']
        good = picture(self.root / 'good.png').read_bytes()
        for name, data in {'truncated': good[:len(good) // 2], 'copy': self.source.read_bytes(),
                           'text': b'not a picture at all, sorry about that'}.items():
            with self.subTest(name):
                landed.write_bytes(data)
                result = requests.reconcile(self.root)
                self.assertEqual((result['bound'], len(result['rejected'])), ([], 1))
                self.assertEqual(self.plan()['jobs'][0]['action'], 'hold')
        outside = picture(self.root.parent / f'{self.root.name}-outside.png')
        self.addCleanup(outside.unlink)
        for path in (outside, f'../{outside.name}'):
            with self.assertRaisesRegex(ValueError, '任务目录内'):
                requests.receive(self.root, operation['operation_id'], files={'f1': path})
        with self.assertRaisesRegex(ValueError, '登记'):
            requests.receive(self.root, 'ffffffffffff')
        landed.write_bytes(good)
        requests.receive(self.root, operation['operation_id'])
        with self.assertRaisesRegex(ValueError, '另一个附件'):
            requests.receive(self.root, operation['operation_id'], files={'f1': picture(self.root / 'x.png', 90)})
        self.assertEqual(self.plan()['jobs'][0]['action'], 'reuse')

    def test_lost_attachment_is_held_and_restorable(self):
        operation = self.send()
        self.host(operation)
        requests.receive(self.root, operation['operation_id'])
        landed = self.root / operation['save_as']['f1']
        data = landed.read_bytes()
        landed.unlink()
        self.assertEqual(self.plan()['jobs'][0]['reason'], 'attachment_missing')
        self.recover()
        self.assertEqual(len(self.calls), 1)
        landed.write_bytes(data)
        self.assertEqual(self.plan()['jobs'][0]['action'], 'reuse')

    def test_outcomes_and_request_limit(self):
        first = self.send()
        with self.assertRaisesRegex(ValueError, '用户'):
            requests.settle(self.root, first['operation_id'], 'abandoned', by='host', note='guess')
        for _ in range(2):
            requests.settle(self.root, first['operation_id'], 'not_sent', by='host', note='host log shows no call')
        self.assertEqual(self.plan()['jobs'][0]['attempt'], 1)
        second = self.send()
        requests.settle(self.root, second['operation_id'], 'failed', by='host', note='refused', reason='other')
        third = self.send()
        self.assertEqual(third['attempt'], 2)
        requests.settle(self.root, third['operation_id'], 'abandoned', by='user', note='user accepts a second charge')
        self.assertEqual(self.plan()['jobs'][0]['action'], 'exhausted')
        self.assertEqual(self.send()['action'], 'blocked')
        # Both written-off calls stay on the books, the one that never left does not.
        self.assertEqual(requests.overview(self.root)['request_count'], 2)

    def test_late_result_does_not_replace_a_newer_request(self):
        old = self.send()
        requests.settle(self.root, old['operation_id'], 'abandoned', by='user', note='resend approved')
        new = self.send()
        self.host(new, 100)
        requests.receive(self.root, new['operation_id'])
        self.host(old, 200)
        requests.receive(self.root, old['operation_id'])
        chosen = self.plan()['jobs'][0]
        self.assertEqual((chosen['action'], chosen['operation_id']), ('reuse', new['operation_id']))
        self.assertEqual(requests.overview(self.root)['request_count'], 2)

    def two_figures(self):
        other = deepcopy(self.f)
        other['figure_id'] = 'f2'
        self.doc['figure_task']['figures'].append(other)
        self.doc['blocks'].append({'type': 'image', 'figure_id': 'f2', 'path': 'source.png'})

    def test_one_call_for_several_figures_counts_once(self):
        self.two_figures()
        operation = self.send('f1', 'f2')
        self.host(operation)
        requests.receive(self.root, operation['operation_id'], files={'f1': operation['save_as']['f1']})
        self.assertEqual({r['target']: r['action'] for r in self.plan()['jobs']}, {'f1': 'reuse', 'f2': 'hold'})
        requests.receive(self.root, operation['operation_id'], request_id='shared')
        self.assertEqual(self.recover()['request_count'], 1)
        rows = requests.receipts(self.root, 'exam')
        self.assertEqual((len(rows), rows[0]['figures'], rows[0]['status']), (1, ['f1', 'f2'], 'ok'))
        self.assertEqual(len(self.calls), 1)

    def test_missing_part_of_a_shared_call_can_be_released(self):
        self.two_figures()
        operation = self.send('f1', 'f2')
        self.host(operation)
        requests.receive(self.root, operation['operation_id'], files={'f1': operation['save_as']['f1']})
        with self.assertRaises(ValueError):
            requests.settle(self.root, operation['operation_id'], 'failed', by='host', note='only one came back')
        requests.settle(self.root, operation['operation_id'], 'abandoned', by='user', note='redo f2 only')
        self.assertEqual({r['target']: r['action'] for r in self.plan()['jobs']}, {'f1': 'reuse', 'f2': 'send'})

    def test_wrong_figure_and_foreign_receipt(self):
        self.two_figures()
        a, b = self.send('f1'), self.send('f2')
        self.host(a)
        requests.receive(self.root, a['operation_id'], request_id='r-a')
        with self.assertRaisesRegex(ValueError, '错图'):
            requests.receive(self.root, b['operation_id'], files={'f2': a['save_as']['f1']})
        self.host(b, 60)
        with self.assertRaisesRegex(ValueError, '另一条登记'):
            requests.receive(self.root, b['operation_id'], request_id='r-a')
        with self.assertRaisesRegex(ValueError, '另一个请求编号'):
            requests.receive(self.root, a['operation_id'], request_id='r-b')
        self.assertEqual({r['target']: r['action'] for r in self.plan()['jobs']}, {'f1': 'reuse', 'f2': 'hold'})

    def test_same_figure_id_in_another_exam(self):
        self.recover()
        other = self.root / 'other.png'
        picture(other, 40)
        self.assertEqual(requests.plan(self.save(), other)['to_send'], ['f1'])

    def test_only_real_dependencies_invalidate_a_picture(self):
        fixtures.FigureImprovements.hybrid(self)
        self.f.update(figure_type='force', allow_generative=True, drawing={})
        self.recover()
        self.assertEqual(len(self.calls), 1)
        layer = self.f['understanding']['overlay_facts']
        layer['labels'] = [dict(id='F', target='arrow', text='F')]
        self.f['layout'] = {'mode': 'vertical'}
        self.f['target_width_mm'] = 90
        self.assertEqual(self.plan()['jobs'][0]['action'], 'reuse')
        for change in (lambda f: f['understanding'].update(objects=[{'id': 'box'}, {'id': 'wheel'}]),
                       lambda f: f.update(source_page=1, source_path='crop2.png')):
            saved, blocks = deepcopy(self.f), deepcopy(self.doc['blocks'])
            picture(self.root / 'crop2.png', 77)
            change(self.f)
            for block in self.doc['blocks']:
                if block.get('figure_id') == 'f1':
                    block['path'] = self.f['source_path']
            self.assertEqual(self.plan()['jobs'][0]['action'], 'send')
            self.f.clear()
            self.f.update(saved)
            self.doc['blocks'] = blocks
        self.assertEqual(self.plan()['jobs'][0]['action'], 'reuse')

    def test_withdrawn_authorization(self):
        self.recover()
        for change in ({'critical_uncertainty': True}, {'drawing': {'tool_unavailable': True}}):
            saved = deepcopy(self.f)
            self.f.update(change)
            self.assertEqual(self.plan()['jobs'], [])
            with self.assertRaisesRegex(ValueError, '授权'):
                self.send()
            self.f.update(saved)
        with self.assertRaisesRegex(ValueError, '授权'):
            self.send(image_format='svg')

    def test_two_recoveries_register_one_request(self):
        source, outcomes = self.save(), []
        gate = threading.Barrier(4)

        def attempt():
            gate.wait()
            try:
                outcomes.append(requests.send(source, self.source, ['f1'])['action'])
            except TaskBusy:
                outcomes.append('busy')
        workers = [threading.Thread(target=attempt) for _ in range(4)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()
        self.assertEqual(outcomes.count('send'), 1, outcomes)
        self.assertEqual(len(read(self.root / requests.LEDGER)['operations']), 1)

    def test_replacement_needs_a_saved_rejection(self):
        self.recover()
        requests.bind(self.save(), self.source, self.root / 'bound.json')
        state = pipeline.run_command(self.root / 'bound.json', 'exam', **self.options())
        with self.assertRaises((ValueError, KeyError)):
            self.send(rejected_by=self.state)
        state = pipeline.review_command(self.state, fill(state, 'major_issue', labels=False))
        self.assertEqual(state['status'], 'needs_retry')
        self.assertEqual(self.send()['action'], 'reuse')
        second = self.send(rejected_by=self.state)
        self.assertEqual((second['action'], second['attempt']), ('send', 2))
        self.assertEqual(self.send(rejected_by=self.state)['action'], 'blocked')
        self.host(second, 90)
        drawing = requests.receive(self.root, second['operation_id'])['drawings']['f1']
        state = pipeline.retry_command(self.state, drawings={'f1': write(self.root / 'p.json', {'drawing': drawing})})
        state = pipeline.review_command(self.state, fill(state))
        self.assertEqual(state['status'], 'completed')
        third = self.send(rejected_by=self.state, repair=True)
        self.assertEqual((third['action'], third['attempt']), ('send', 1))
        self.assertEqual(self.send(rejected_by=self.state, repair=True)['action'], 'blocked')

    def test_receipts_keep_unknowns_unknown(self):
        """PR #30: a missing host id is not proof of a first pass, and sharing the ledger changes no picture."""
        self.recover()
        requests.bind(self.save(), self.source, self.root / 'bound.json')
        inventory = {'scope': 'sample', 'source_sha256': sha256(self.source), 'items': [
            {'figure_id': 'f1', 'page': 1, 'question': '1', 'kind': 'illustration', 'expected': 'redraw'}]}
        state = pipeline.run_command(self.root / 'bound.json', 'exam', **self.options(),
                                     inventory_path=write(self.root / 'inventory.json', inventory))
        pipeline.review_command(self.state, fill(state))
        trace = read(self.root / 'exam-work/figure-events.json')

        def report():
            log = self.root / 'log.jsonl'
            log.write_text('\n'.join(map(json.dumps, requests.receipts(self.root, 'exam'))), encoding='utf-8')
            return exam_report.summarize(trace, log)['groups']
        self.assertEqual((report()['first_pass_rate'], report()['local_first_pass_rate']), ('UNAVAILABLE', 1.0))
        operation = read(self.root / requests.LEDGER)['operations'][0]['operation_id']
        requests.receive(self.root, operation, request_id='host-1')
        self.assertEqual(report()['first_pass_rate'], 1.0)

    def test_command_line_round_trip(self):
        def cli(*args, code=0):
            done = subprocess.run([sys.executable, '-X', 'utf8', str(Path(requests.__file__)), *map(str, args)],
                                  capture_output=True, text=True, encoding='utf-8')
            self.assertEqual(done.returncode, code, done.stdout + done.stderr)
            return json.loads(done.stdout)
        source, original = self.save(), ('--source', self.source)
        self.assertEqual(cli('plan', source, *original)['to_send'], ['f1'])
        operation = cli('send', source, *original, '--target', 'f1')
        self.assertEqual(cli('send', source, *original, '--target', 'f1')['action'], 'blocked')
        self.host(operation)
        cli('receive', self.root, '--operation', operation['operation_id'], '--request-id', 'h1',
            '--file', f"f1={operation['save_as']['f1']}")
        cli('settle', self.root, '--operation', operation['operation_id'], '--outcome', 'failed', '--by', 'host',
            '--note', 'too late', code=1)
        self.assertEqual(cli('reconcile', self.root)['requests'][0]['stage'], 'attachment_verified')
        self.assertEqual(cli('bind', source, *original, '--output', self.root / 'bound.json')['attached'], ['f1'])
        self.assertEqual(cli('receipts', self.root, '--run-id', 'exam')['status'], 'ok')
        self.assertEqual(cli('status', self.root)['request_count'], 1)

    def test_ledger_holds_no_exam_text(self):
        self.f['understanding']['stem_context'] = '学生张三的题干'
        self.recover()
        text = (self.root / requests.LEDGER).read_text(encoding='utf-8')
        self.assertNotIn('张三', text)
        self.assertNotIn(str(self.root), text)


class PipelineCrashTests(Case):
    """Interruptions 4 and 5, plus the local transitions around them."""

    def crash_run(self, kill, **kwargs):
        self.assertKilled(child('pipeline', 'run_command', self.save(), 'exam', kill=kill, **self.options(**kwargs)))

    def test_killed_run_is_redone_locally(self):
        reference = self.run_exam('plain')
        for number, kill in enumerate([('pipeline.select_file', 'after'), ('pipeline.generate', 'after'),
                                       ('pipeline.replace_atomic', 'after')]):
            with self.subTest(kill):
                name = f'k{number}'
                self.assertKilled(child('pipeline', 'run_command', self.save(), name, kill=kill,
                                        **self.options(name=name)))
                path = self.root / f'{name}-work/{name}.state.json'
                self.assertTrue(self.resumed(path)['interrupted'])
                state = pipeline.continue_command(path)
                self.assertEqual((state['status'], state['attempt']), ('awaiting_review', reference['attempt']))
                with self.assertRaisesRegex(ValueError, 'pending'):
                    pipeline.continue_command(path)
                self.assertEqual(pipeline.review_command(path, fill(state))['status'], 'completed')

    def reject(self):
        state = self.run_exam()
        pipeline.review_command(self.state, fill(state, 'major_issue', labels=False))
        drawing = deepcopy(self.f['drawing'])
        drawing['scene']['width'] += 10
        return write(self.root / 'patch.json', {'drawing': drawing})

    def test_killed_retry_keeps_its_chance(self):
        for how in ('continue', 'resubmit'):
            with self.subTest(how):
                self.setUp()
                patch = self.reject()
                self.assertKilled(child('pipeline', 'retry_command', self.state, drawings={'f1': str(patch)},
                                        kill=('pipeline.generate', 'after')))
                self.assertTrue(self.resumed()['interrupted'])
                state = (pipeline.continue_command(self.state) if how == 'continue'
                         else pipeline.retry_command(self.state, drawings={'f1': patch}))
                self.assertEqual((state['status'], state['attempt'], state['failed_figures']),
                                 ('awaiting_review', 2, []))
                ledger = read(self.root / state['files']['ledger'])
                self.assertEqual(len(ledger['records'][0]['attempts']), 2)
                self.assertEqual(pipeline.review_command(self.state, fill(state))['delivery'], 'final')

    def test_partial_group_resumes_only_open_parts(self):
        self.doc = groups.FigureReviewTests.group(self)
        reference = self.run_exam('plain', name='plain')
        plain = self.root / 'plain-work/plain.state.json'
        while reference['status'] == 'awaiting_review':
            reference = pipeline.review_command(plain, fill(reference))
        state = self.run_exam()
        rows = read(fill(state))
        write(self.root / 'some.json', {'reviews': rows['reviews'][:2]})
        rejected = deepcopy(rows['reviews'][2])
        rejected.update(status='major_issue')
        rejected['checks']['labels'] = False
        pipeline.review_command(self.state, self.root / 'some.json')
        state = pipeline.review_command(self.state, write(self.root / 'last.json', {'reviews': [rejected]}))
        self.assertEqual(state['needs_retry'], ['f1:third'])
        ledger = read(self.root / state['files']['reviewed_ledger'])
        before = {s['subfigure_id']: s['attempts'][-1]['svg_sha256'] for s in ledger['records'][0]['subfigures']}
        drawing = self.doc['figure_task']['figures'][0]['subfigures'][2]['drawing']
        patch = write(self.root / 'patch.json', {'drawing': drawing})
        self.assertKilled(child('pipeline', 'retry_command', self.state, drawings={'f1:third': str(patch)},
                                kill=('pipeline.generate', 'after')))
        state = pipeline.continue_command(self.state)
        self.assertEqual([row.get('subfigure_id') for row in read(self.root / state['files']['review_template'])
                          ['reviews']], ['third'])
        # Killed again while the group picture is on disk but not in the ledger.
        self.assertKilled(child('pipeline', 'review_command', self.state, fill(state),
                                kill=('figure_workflow.compose_group_tiles', 'after')))
        for _ in range(2):
            state = pipeline.review_command(self.state, fill(state)) if state['status'] == 'awaiting_review' else state
        self.assertEqual((state['status'], state['delivery'], state['failed_figures']), ('completed', 'final', []))
        ledger = read(self.root / state['files']['reviewed_ledger'])
        subs = ledger['records'][0]['subfigures']
        self.assertEqual({s['subfigure_id']: len(s['attempts']) for s in subs}, {'first': 1, 'second': 1, 'third': 2})
        self.assertEqual({s['subfigure_id']: s['attempts'][-1]['svg_sha256'] for s in subs}, before)
        self.assertEqual(word_parts(state['output']), word_parts(reference['output']))

    def test_killed_export_is_adopted_or_finished(self):
        reference = self.run_exam('plain', name='plain')
        reference = pipeline.review_command(self.root / 'plain-work/plain.state.json', fill(reference))
        for number, kill in enumerate([('pipeline.export_result', 'before'), ('export_docx.export_docx', 'before'),
                                       ('export_docx.export_docx', 'after'), ('pipeline.publish', 'before'),
                                       ('pipeline.publish', 'after')]):
            with self.subTest(kill):
                name = f'e{number}'
                state = self.run_exam(name, name=name)
                path = self.root / f'{name}-work/{name}.state.json'
                output = self.root / f'{name}.docx'
                self.assertKilled(child('pipeline', 'review_command', path, fill(state), kill=kill))
                published = sha256(output) if output.exists() else None
                self.assertEqual(published is not None, kill == ('pipeline.publish', 'after'))
                for _ in range(2):
                    state = pipeline.continue_command(path)
                    self.assertEqual((state['status'], state['delivery']), ('completed', 'final'))
                self.assertIn(published, (None, sha256(output)))
                self.assertEqual(word_parts(output), word_parts(reference['output']))
                self.assertEqual(list((self.root / f'{name}-work').glob('*.staged.docx')), [])

    def test_export_never_replaces_a_user_file(self):
        state = self.run_exam()
        output = self.root / 'out.docx'
        self.assertKilled(child('pipeline', 'review_command', self.state, fill(state), kill=('pipeline.publish', 'before')))
        output.write_bytes(b'my own notes')
        with self.assertRaises(FileExistsError):
            pipeline.continue_command(self.state)
        self.assertEqual(output.read_bytes(), b'my own notes')
        output.unlink()
        self.assertEqual(pipeline.continue_command(self.state)['status'], 'completed')

    def test_word_exported_by_an_older_version_is_adopted(self):
        """1.7.1 wrote the document and report first, and died before saving the state."""
        from export_docx import export_docx
        state = self.run_exam()
        child('pipeline', 'review_command', self.state, fill(state), kill=('pipeline.export_result', 'before'))
        output = self.root / 'out.docx'
        export_docx(self.root / 'exam.figures-reviewed.json', output, word_confirmed=True,
                    report_path=self.root / 'exam-work/exam.word.review.json')
        digest = sha256(output)
        self.assertEqual(pipeline.continue_command(self.state)['status'], 'completed')
        self.assertEqual(sha256(output), digest)

    def test_html_and_image_folders(self):
        for fmt, target in (('html', 'export_page.export_result'), ('images', 'pipeline.export_images_only')):
            with self.subTest(fmt):
                state = self.run_exam(fmt, fmt=fmt, name=fmt)
                path = self.root / f'{fmt}-work/{fmt}.state.json'
                self.assertKilled(child('pipeline', 'review_command', path, fill(state), kill=(target, 'after')))
                self.assertEqual(pipeline.continue_command(path)['status'], 'completed')
                self.assertEqual(pipeline.continue_command(path)['status'], 'completed')
                self.assertTrue(any((self.root / fmt).iterdir()))

    def test_exported_word_still_needs_page_review(self):
        def office():
            original = pages._libreoffice_pdf
            self.addCleanup(setattr, pages, '_libreoffice_pdf', original)
            fake_office(3)
            return mock.patch.object(pages, 'render_review', wraps=pages.render_review)
        state = self.run_exam(visual_review=True, renderer='libreoffice')
        self.assertKilled(child('pipeline', 'review_command', self.state, fill(state), page_count=3,
                                kill=('pipeline._render_word', 'before')))
        digest = sha256(self.root / 'out.docx')
        with office() as render:
            for _ in range(2):
                state = pipeline.continue_command(self.state)
                self.assertEqual((state['status'], state['delivery']), ('awaiting_visual_review', 'partial'))
            self.assertEqual(render.call_count, 1)
        self.assertEqual(sha256(self.root / 'out.docx'), digest)
        template = read(self.root / state['files']['render_template'])
        for row in template['reviews']:
            row.update(review_status='pass')
        some = write(self.root / 'some.json', {**template, 'reviews': template['reviews'][:2]})
        rest = write(self.root / 'rest.json', {**template, 'reviews': template['reviews'][2:]})
        # The page receipts reach their ledger, the state file does not.
        self.assertKilled(child('pipeline', 'visual_review_command', self.state, some,
                                kill=('docx_render_review.submit_reviews', 'after')))
        with office() as render:
            state = pipeline.continue_command(self.state)
            self.assertEqual(len(state['visual_review']['pending_page_files']), 1)
            self.assertNotEqual(state['status'], 'completed')
            state = pipeline.visual_review_command(self.state, rest)
            self.assertEqual(render.call_count, 0)
        self.assertEqual((state['status'], state['delivery']), ('completed', 'final'))
        self.assertEqual(pipeline.continue_command(self.state)['status'], 'completed')
        (self.root / 'out.docx').write_bytes(b'changed')
        self.assertEqual(self.resumed()['status'], 'evidence_changed')

    def test_killed_repair_and_finalize(self):
        pipeline.review_command(self.state, fill(self.run_exam()))
        drawing = deepcopy(self.f['drawing'])
        drawing['scene']['width'] += 10
        patch = write(self.root / 'patch.json', {'drawing': drawing})
        self.assertKilled(child('pipeline', 'repair_command', self.state, 'fix', targets=['f1'],
                                drawings={'f1': str(patch)}, output=str(self.root / 'fix.docx'),
                                kill=('pipeline.prepare_repair', 'after')))
        patch.unlink()
        path = self.root / 'fix-work/fix.state.json'
        state = pipeline.continue_command(path)
        self.assertEqual((state['status'], state['task_version']), ('awaiting_review', 2))
        self.assertEqual(pipeline.review_command(path, fill(state))['status'], 'completed')
        self.assertEqual(read(self.state)['status'], 'completed')

        source = write(self.root / 'text.json', {'blocks': [
            {'type': 'text', 'text': '1．看不清的内容', 'role': 'uncertain'}]})
        state = pipeline.run_command(source, 'text', source=self.source, fmt='docx', word_confirmed=True,
                                     output=self.root / 'draft.docx')
        self.assertEqual(state['delivery'], 'draft')
        items = read(self.root / state['files']['export_report'])['review_items']
        answers = write(self.root / 'answers.json', {'resolutions': [
            dict(key=item['key'], resolution='accepted', by='user', note='') for item in items]})
        path = self.root / 'text-work/text.state.json'
        self.assertKilled(child('pipeline', 'finalize_command', path, answers, str(self.root / 'final.docx'),
                                kill=('pipeline.write_new', 'after')))
        self.assertKilled(child('pipeline', 'finalize_command', path, answers, str(self.root / 'final.docx'),
                                kill=('pipeline.publish', 'after')))
        for _ in range(2):
            state = pipeline.continue_command(path)
            self.assertEqual((state['status'], state['delivery']), ('completed', 'final'))
        self.assertEqual(Path(state['output']).name, 'final.docx')

    def test_live_task_is_not_taken_over(self):
        state = self.run_exam()
        with task_lock(self.root / 'exam-work/exam.lock'):
            answers = []

            def other():
                try:
                    pipeline.review_command(self.state, fill(state))
                except TaskBusy as exc:
                    answers.append(str(exc))
                answers.append(self.resumed().get('active'))
            worker = threading.Thread(target=other)
            worker.start()
            worker.join()
        self.assertIn('另一个进程', answers[0])
        self.assertIs(answers[1], True)
        self.assertEqual(pipeline.review_command(self.state, fill(state))['status'], 'completed')

    def test_statistics_do_not_change_recovery(self):
        outcomes = []
        for name, trace in (('off', False), ('on', True)):
            kwargs = dict(name=name, trace_figures=trace)
            self.assertKilled(child('pipeline', 'run_command', self.save(), name, kill=('pipeline.generate', 'after'),
                                    **self.options(**kwargs)))
            path = self.root / f'{name}-work/{name}.state.json'
            state = pipeline.review_command(path, fill(pipeline.continue_command(path)))
            self.assertEqual((self.root / f'{name}-work/figure-events.json').exists(), trace)
            outcomes.append((state['status'], state['delivery'], word_parts(state['output'])))
        self.assertEqual(outcomes[0], outcomes[1])

    def test_state_written_by_an_older_version(self):
        state = self.run_exam()
        ledger_path = self.root / state['files']['ledger']
        ledger = read(ledger_path)
        for key in ('auto_format', 'clean_fallback', 'drawing_plan'):
            ledger.pop(key, None)
        write(ledger_path, ledger)
        (self.root / 'exam-work/exam.lock').unlink()
        self.assertEqual(self.resumed()['status'], 'awaiting_review')
        self.assertFalse((self.root / 'exam-work/exam.lock').exists())
        self.assertEqual(pipeline.review_command(self.state, fill(state))['status'], 'completed')
        # A repair started by 1.7.1 kept no copy of its patch: say so instead of guessing.
        old = read(self.state)
        old.update(run_id='old', status='running', parent_run_id='exam', files={})
        (self.root / 'old-work').mkdir()
        path = write(self.root / 'old-work/old.state.json', old)
        with self.assertRaisesRegex(ValueError, '旧版本'):
            pipeline.continue_command(path)

    def test_changed_source_blocks_recovery(self):
        self.crash_run(('pipeline.generate', 'after'))
        picture(self.source, 60)
        with self.assertRaisesRegex(ValueError, '来源已变更'):
            pipeline.continue_command(self.state)


class BatchCrashTests(unittest.TestCase):
    """Interruption 1: a committed PDF batch, including a question that continues in the next batch."""

    def prepare(self, name):
        root = self.root / name
        root.mkdir()
        make_pdf(root / 'exam.pdf', 6)
        prepare(root / 'exam.pdf', root / 'pages', 72)
        pdf_batches.init(root / 'pages/pages.json', root / 'progress.json', batch_size=5)
        first = write(root / 'b1.json', {
            'batch': 1, 'pages': [1, 2, 3, 4, 5],
            'blocks': [{'type': 'text', 'id': f'p{n}-1', 'text': f'{n}．第{n}题'} for n in range(1, 6)],
            'handoff': {'open': [{'kind': 'question', 'id': 'q5', 'block_ids': ['p5-1'], 'tail_context': '第5题'}]}})
        second = write(root / 'b2.json', {
            'batch': 2, 'pages': [6],
            'blocks': [{'type': 'text', 'id': 'p6-0', 'text': '续文', 'join_previous': True},
                       {'type': 'text', 'id': 'p6-1', 'text': '6．第6题'}],
            'questions': [{'question_id': 'q5', 'blocks': ['p5-1', 'p6-0']}]})
        return root, first, second

    def test_committed_batch_survives_and_is_not_repeated(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        root, first, second = self.prepare('plain')
        pdf_batches.commit(root / 'progress.json', 1, first)
        pdf_batches.commit(root / 'progress.json', 2, second)
        plain = pdf_batches.merge(root / 'progress.json', root / 'all.json')

        root, first, second = self.prepare('killed')
        progress = root / 'progress.json'
        self.assertIsNone(child('pdf_batches', 'commit', progress, batch=1, blocks_file=str(first),
                                kill=('pdf_batches.replace_atomic', 'after')))
        for _ in range(2):
            view = pipeline.resume(self.root)['batches'][0]
            self.assertEqual((view['done_pages'], view['next_batch']), (5, {'batch': 2, 'pages': [6]}))
            self.assertEqual(view['handoff_summary']['open'][0]['id'], 'q5')
            with self.assertRaisesRegex(ValueError, '已提交'):
                pdf_batches.commit(progress, 1, first)
        self.assertIsNone(child('pdf_batches', 'commit', progress, batch=2, blocks_file=str(second),
                                kill=('pdf_batches.replace_atomic', 'before')))
        pdf_batches.commit(progress, 2, second)
        self.assertIsNone(child('pdf_batches', 'merge', progress, str(root / 'all.json'),
                                kill=('pdf_batches.write_new', 'after')))
        merged = pdf_batches.merge(progress, root / 'all.json')
        for key in ('blocks', 'questions'):
            self.assertEqual(merged[key], plain[key])
        write(root / 'all.json', {'blocks': []})
        with self.assertRaises(FileExistsError):
            pdf_batches.merge(progress, root / 'all.json')


class LeftoverTests(Case):
    """P2.2 defects found while reviewing 1.7.1."""

    def test_auto_format_allows_a_host_picture_after_a_scene(self):
        for grouped in (False, True):
            with self.subTest(grouped=grouped):
                self.setUp()
                if grouped:
                    self.doc = groups.FigureReviewTests.group(self)
                    self.doc['figure_task']['figures'][0]['subfigures'][0]['figure_type'] = 'illustration'
                else:
                    self.f['figure_type'] = 'illustration'
                state = self.run_exam()
                self.assertEqual(state['options']['image_format'], 'svg')
                rows = read(fill(state))
                rows['reviews'][0]['status'] = 'major_issue'
                rows['reviews'][0]['checks']['labels'] = False
                state = pipeline.review_command(self.state, write(self.root / 'r.json', rows))
                picture(self.root / 'host.png')
                patch = write(self.root / 'p.json', {'drawing': {'generated_png': 'host.png'}})
                state = pipeline.retry_command(self.state, drawings={state['needs_retry'][0]: patch})
                while state['status'] == 'awaiting_review':
                    state = pipeline.review_command(self.state, fill(state))
                self.assertEqual((state['status'], state['failed_figures']), ('completed', []))

    def test_explicit_svg_still_refuses_bitmaps(self):
        self.f['figure_type'] = 'illustration'
        state = pipeline.review_command(self.state, fill(self.run_exam(image_format='svg'), 'major_issue', labels=False))
        picture(self.root / 'host.png')
        patch = write(self.root / 'p.json', {'drawing': {'generated_png': 'host.png'}})
        state = pipeline.retry_command(self.state, drawings={'f1': patch})
        self.assertEqual(state['failed_figures'], ['f1'])

    def test_lost_attachment_can_be_restored_without_spending_the_drawing_budget(self):
        good = picture(self.root / 'good.png').read_bytes()
        for name, data in (('missing', None), ('truncated', good[:len(good) // 2])):
            with self.subTest(name):
                self.f.update(figure_type='illustration', drawing={'generated_png': f'{name}.png'})
                if data:
                    (self.root / f'{name}.png').write_bytes(data)
                state = self.run_exam(name, name=name)
                path = self.root / f'{name}-work/{name}.state.json'
                self.assertEqual((state['status'], state['needs_retry']), ('needs_retry', ['f1']))
                self.assertIn('attachment', state['render_errors']['f1'])
                (self.root / f'{name}.png').write_bytes(good)
                state = pipeline.retry_command(path, drawings={'f1': write(
                    self.root / 'p.json', {'drawing': {'generated_png': f'{name}.png'}})})
                ledger = read(self.root / state['files']['ledger'])
                self.assertEqual([a['attempt'] for a in ledger['records'][0]['attempts']], [1])
                self.assertEqual(pipeline.review_command(path, fill(state))['delivery'], 'final')

    def test_lost_attachment_is_bounded_and_spares_other_figures(self):
        other = deepcopy(self.f)
        other['figure_id'] = 'f2'
        self.doc['figure_task']['figures'].append(other)
        self.doc['blocks'].append({'type': 'image', 'figure_id': 'f2', 'path': 'source.png'})
        self.f.update(figure_type='illustration', drawing={'generated_png': 'gone.png'})
        state = pipeline.review_command(self.state, fill(self.run_exam()))
        self.assertEqual(state['needs_retry'], ['f1'])
        patch = write(self.root / 'p.json', {'drawing': {'generated_png': 'still-gone.png'}})
        state = pipeline.retry_command(self.state, drawings={'f1': patch})
        self.assertEqual((state['status'], state['failed_figures']), ('completed', ['f1']))
        self.assertIn('redraw', next(b for b in read(self.root / 'exam.figures-reviewed.json')['blocks']
                                     if b.get('figure_id') == 'f2'))

    def test_accepted_picture_outlives_its_lost_background(self):
        fixtures.FigureImprovements.hybrid(self)
        other = document(self.root)['figure_task']['figures'][0]
        other['figure_id'] = 'f2'
        self.doc['figure_task']['figures'].append(other)
        self.doc['blocks'].append({'type': 'image', 'figure_id': 'f2', 'path': 'source.png'})
        rows = read(fill(self.run_exam()))
        rows['reviews'][1]['status'] = 'major_issue'
        rows['reviews'][1]['checks']['labels'] = False
        state = pipeline.review_command(self.state, write(self.root / 'r.json', rows))
        self.assertEqual(state['needs_retry'], ['f2'])
        (self.root / 'background.png').unlink()
        drawing = deepcopy(other['drawing'])
        drawing['scene']['width'] += 10
        state = pipeline.retry_command(self.state, drawings={'f2': write(self.root / 'p.json', {'drawing': drawing})})
        self.assertEqual(state['failed_figures'], [])
        self.assertEqual(pipeline.review_command(self.state, fill(state))['delivery'], 'final')

    def test_clean_fallback_reaches_every_exporter_and_repair(self):
        gray = Image.new('RGB', (400, 300), (205, 205, 205))
        ImageDraw.Draw(gray).rectangle((100, 100, 180, 170), outline=(20, 20, 20), width=3)
        gray.save(self.source)
        broken = deepcopy(self.f)
        broken.update(figure_id='f2', redrawable=False)
        self.doc['figure_task']['figures'].append(broken)
        self.doc['blocks'].append({'type': 'image', 'figure_id': 'f2', 'path': 'source.png'})
        for fmt in ('docx', 'html'):
            with self.subTest(fmt):
                state = self.run_exam(fmt, fmt=fmt, name=fmt, image_fallback='original', clean_fallback=True)
                path = self.root / f'{fmt}-work/{fmt}.state.json'
                self.assertEqual(pipeline.review_command(path, fill(state))['fallback_figures'], ['f2'])
        state = pipeline.repair_command(path, 'fix', targets=['f1'], output=self.root / 'fix')
        pipeline.review_command(self.root / 'fix-work/fix.state.json', fill(state))
        block = next(b for b in read(self.root / 'fix.figures-reviewed.json')['blocks'] if b.get('figure_id') == 'f2')
        self.assertTrue(block['fallback']['cleaned'])
        self.assertEqual(sha256(self.root / block['path']), block['fallback']['cleaned_sha256'])
        self.assertNotEqual(block['fallback']['cleaned_sha256'], block['fallback']['source_sha256'])

    def test_photo_cleaning_keeps_gray_tones(self):
        """Found on the real papers: threshold cleaning turned a halftone photo into black and white noise."""
        from figure_drawing import clean_scan_image
        gradient = Image.new('RGB', (400, 300))
        gradient.putdata([(60 + x // 4, 66 + x // 4, 78 + x // 4) for _ in range(300) for x in range(400)])
        gradient.save(self.source)
        self.f.update(figure_type='photo', simple_schematic=False)
        state = self.run_exam(fmt='html', image_fallback='original', clean_fallback=True)
        self.assertEqual((state['status'], state['fallback_figures']), ('completed', ['f1']))
        self.assertNotIn('undecided_photos', state)
        block = next(b for b in read(self.root / 'exam.figures-reviewed.json')['blocks'] if b.get('type') == 'image')

        def tones(path):
            with Image.open(path) as image:
                histogram = image.convert('L').histogram()
                self.assertTrue(all(r == g == b for _, (r, g, b) in image.convert('RGB').getcolors(1 << 20)))
            return sum(count > 0 for count in histogram[40:216])
        self.assertGreater(tones(self.root / block['path']), 50)
        clean_scan_image(self.source, self.root / 'text.png', mode='fallback')
        self.assertLess(tones(self.root / 'text.png'), 50)

    def test_photos_must_be_judged(self):
        self.f['figure_type'] = 'photo'
        self.assertEqual(flow.plan(self.doc, mode='redraw')['undecided_photos'], ['f1'])
        self.assertNotIn('undecided_photos', flow.plan(self.doc, mode='preserve'))
        self.assertEqual(self.run_exam('open', name='open')['undecided_photos'], ['f1'])
        self.f['simple_schematic'] = True
        self.assertNotIn('undecided_photos', flow.plan(self.doc, mode='redraw'))
        self.assertEqual(self.run_exam()['status'], 'awaiting_review')

    def test_option_d_wording(self):
        import confirmation
        for answer in ('D', '按题意重绘，失败或复杂照片保留原图', '按题意重绘，失败或照片保留原图'):
            parsed = confirmation.parse(answer, ask=('image',))
            self.assertEqual((parsed['image_mode'], parsed['image_fallback']), ('redraw', 'original'), answer)

    def test_page_signature_ignores_the_clock(self):
        """1.7.1 hashed the export second, so unchanged pages were rasterized again on every real run."""
        import time
        import pypdfium2 as pdfium
        make_pdf(self.root / 'two.pdf', 2)
        with pdfium.PdfDocument(str(self.root / 'two.pdf')) as pdf:
            first = pages._page_signature(pdf, 0, pdf[0])
            other = pages._page_signature(pdf, 1, pdf[1])
            time.sleep(1.1)
            self.assertEqual(pages._page_signature(pdf, 0, pdf[0]), first)
        self.assertNotEqual(first, other)

    def test_missing_formula_module_is_reported(self):
        """Found on the real papers: LibreOffice without Math leaves formulas blank and said nothing."""
        program = self.root / 'program'
        program.mkdir()
        soffice = program / 'soffice'
        for name in ('soffice', 'libswlo.so'):
            (program / name).write_bytes(b'')
        self.assertTrue(pages._lacks_math(soffice))
        (program / 'libsmlo.so').write_bytes(b'')
        self.assertFalse(pages._lacks_math(soffice))
        self.assertFalse(pages._lacks_math(self.source))
        pipeline.review_command(self.state, fill(self.run_exam()))

        def export(source, target, timeout):
            make_pdf(target, 1)
            return {'version': 'x', 'math': False}
        with mock.patch.object(pages, '_libreoffice_pdf', export):
            record = pages.render_review(self.root / 'out.docx', self.root / 'pages.json', renderer='libreoffice')
        self.assertIn('公式组件', record['warnings'][0])
        self.assertEqual(record['environment']['math'], False)

    def test_plain_reagent_formulas_are_upright(self):
        from figure_drawing import label_styles
        self.assertEqual(label_styles({'text': 'KI'}), ['upright'])
        self.assertEqual(label_styles({'runs': [{'text': '淀粉'}, {'text': 'KI'}, {'text': '溶液'}]})[1], 'upright')
        for geometry in ('AB', 'BC', 'OP', 'KN'):
            self.assertEqual(label_styles({'text': geometry}), ['italic'])


if __name__ == '__main__':
    unittest.main()
