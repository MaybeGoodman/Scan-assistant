"""The runtime rules are code for the host model: links, names, examples and reading cost must stay correct."""
import json
from pathlib import Path
import re
import sys
import tempfile
import unittest

from PIL import Image, ImageDraw

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS))
from test_pipeline import pipeline, write  # noqa: E402
import figure_workflow as flow  # noqa: E402
from figure_components import COMPONENTS  # noqa: E402
from figure_drawing import CHECKS  # noqa: E402
from select_content import CATEGORIES, select_file  # noqa: E402

SKILLS = TESTS.parent / 'plugins/image-print-extractor/skills'
SKILL = SKILLS / 'image-print-extractor'
RULES = {path.relative_to(SKILL).as_posix(): path.read_text(encoding='utf-8')
         for path in [SKILL / 'SKILL.md', *sorted((SKILL / 'references').glob('*.md'))]}
SCRIPTS = '\n'.join(p.read_text(encoding='utf-8') for p in (SKILL / 'scripts').glob('*.py'))
LINK = re.compile(r'\]\(([^)#\s]+\.md)(#[^)]*)?\)')

# What a task reads. Ceilings leave about a tenth of headroom; raise one only for a rule that earns it.
CHAT = ('SKILL.md', 'references/main-content.md', 'references/formulas.md', 'references/rich-output.md')
WORD = (*CHAT, 'references/pdf-word.md', 'references/export-json.md')
REDRAW = (*WORD, 'references/figure-redraw.md', 'references/figure-scene.md')
BUDGET = {'chat': (CHAT, 18500), 'word': (WORD, 30500), 'word and redraw': (REDRAW, 45500)}


def rule(name):
    return RULES[f'references/{name}.md']


def blocks(text, language='json'):
    return re.findall(rf'```{language}\n(.*?)```', text, re.S)


class RuleStructure(unittest.TestCase):
    def test_links_resolve_and_everything_is_reachable(self):
        seen, queue = set(), ['SKILL.md']
        while queue:
            name = queue.pop()
            if name in seen:
                continue
            seen.add(name)
            for target, _ in LINK.findall(RULES[name]):
                path = ((SKILL / name).parent / target).resolve()
                self.assertTrue(path.is_file(), f'{name} -> {target}')
                if path.is_relative_to(SKILL):
                    queue.append(path.relative_to(SKILL).as_posix())
        self.assertEqual(seen, set(RULES))
        for path in (SKILLS / 'similar-question-generator').rglob('*.md'):
            for target, _ in LINK.findall(path.read_text(encoding='utf-8')):
                self.assertTrue((path.parent / target).resolve().is_file(), f'{path.name} -> {target}')

    def test_commands_and_flags_exist(self):
        for name, text in RULES.items():
            for script in re.findall(r'([a-z_]+\.py)\b', text):
                self.assertTrue((SKILL / 'scripts' / script).is_file(), f'{name}: {script}')
            for flag in set(re.findall(r'(?<![\w-])--[a-z][a-z-]+', text)):
                self.assertIn(f"'{flag}'", SCRIPTS, f'{name}: {flag}')

    def test_names_match_the_code(self):
        scene = rule('figure-scene')
        for name in COMPONENTS:
            documented = any(re.search(rf'\b{re.escape(name)}\b', rule(f)) for f in ('figure-scene', 'figure-p1'))
            self.assertTrue(documented, f'component {name} is not documented')
        self.assertIn('glass_tube', scene)
        for check in CHECKS:
            self.assertIn(check, rule('figure-redraw'))
        for category in CATEGORIES:
            self.assertIn(category, rule('main-content'))
        for kind in flow.TYPES:
            self.assertIn(kind, rule('figure-redraw'))
        for status in ('completed', 'awaiting_review', 'needs_retry', 'awaiting_visual_review', 'render_blocked',
                       'error', 'running', 'interrupted', 'draft', 'final'):
            self.assertIn(f'`{status}`' if status not in ('draft', 'final') else status, RULES['SKILL.md'])

    def test_reading_cost(self):
        for name, (files, ceiling) in BUDGET.items():
            self.assertLessEqual(sum(len(RULES[f]) for f in files), ceiling, name)

    def test_one_home_per_rule(self):
        """No long passage is copied between files. Code samples and inline commands are exempt."""
        size, seen = 60, {}
        for name, text in RULES.items():
            text = re.sub(r'\s+', '', re.sub(r'```.*?```|`[^`]*`', '', text, flags=re.S))
            for i in range(len(text) - size):
                piece = text[i:i + size]
                self.assertIn(seen.setdefault(piece, name), (name,), f'{name}: {piece}')

    def test_rules_that_must_not_get_lost(self):
        expected = {
            'SKILL.md': ('一次性询问全部缺项', '沉默不视为确认', '不能当作两项都确认', '也不执行', '不得依据答案填写真实空白',
                         'SVG 可选', '禁止补答案或改正错误选项', '超过 5 页', '必须如实来自当前聊天', '必须说明是草稿'),
            'references/figure-redraw.md': (
                '不替学生纠正', '不补答案', '不得声称脚本已调用生图', '不为探测能力额外付费发图', '结果未知时不重发',
                '不用位图绕过', '最多绘制两次', '不得为让候选通过而修改', '默认 `--image-format auto`', '用户显式指定的格式优先',
                'undecided_photos', '手写限制优先于选项 D', '不能替代组合复核', 'overlay_facts'),
            'references/figure-repair.md': ('label_moves', '底图从原台账绑定', '不计绘图次数', '锁定 understanding'),
            'references/figure-scene.md': ('不按理想接法修正题设', '不得作为复核输入', 'font_fallback'),
            'references/figure-resume.md': ('不得调用', '只有用户明确接受可能重复计费'),
            'references/main-content.md': ('唯一例外', '不得把水印框作为删除蒙版', '补写说明'),
            'references/pdf-word.md': ('必须分批处理', '不得判通过', 'LibreOffice'),
            'references/export-json.md': ('禁止把整段主体标为广告', 'QR_PROMOTION'),
        }
        for name, phrases in expected.items():
            for phrase in phrases:
                self.assertIn(phrase, RULES[name], name)
        for name, text in RULES.items():
            self.assertNotRegex(text, r'默认(生成|输出)[^。]{0,12}SVG', f'{name}: format must stay automatic')


class RuleExamples(unittest.TestCase):
    """Follow the documented JSON literally."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def picture(self, name):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        image = Image.new('RGB', (400, 300), 'white')
        ImageDraw.Draw(image).rectangle((100, 80, 260, 200), outline='black', width=4)
        image.save(path)
        return path

    def test_figure_task_example(self):
        document = json.loads(blocks(rule('figure-redraw'))[0])
        source = self.picture('work/source-f1.png')
        state = pipeline.run_command(write(self.root / 'c.json', document), 'r1', source=source, fmt='html',
                                     image_mode='redraw', output=self.root / 'out')
        self.assertEqual((state['status'], state['failed_figures']), ('awaiting_review', []))

    def test_export_examples(self):
        table, selection, expressions = map(json.loads, blocks(rule('export-json')))
        self.picture('figure-01.png')
        for name, document in (('table', table), ('expressions', expressions)):
            state = pipeline.run_command(write(self.root / f'{name}.json', document), name, fmt='docx',
                                         source=self.root / 'figure-01.png', word_confirmed=True,
                                         output=self.root / f'{name}.docx')
            self.assertEqual((state['status'], state['delivery']), ('completed', 'final'), name)
        select_file(write(self.root / 's.json', selection), self.root / 'r.json', self.root / 'report.json')
        kept = json.loads((self.root / 'r.json').read_text(encoding='utf-8'))['blocks']
        self.assertEqual(len(kept), 2)

    def test_series_recipe_example(self):
        document = json.loads(blocks(rule('figure-redraw'))[0])
        figure = document['figure_task']['figures'][0]
        figure.update(json.loads(blocks(rule('figure-p1'))[0]))
        self.picture('work/source-f1.png')
        ledger = flow.generate(document, self.root, self.root / 'images', mode='redraw')
        self.assertEqual(ledger['records'][0]['state'], 'awaiting_validation', ledger['records'][0].get('reason'))


if __name__ == '__main__':
    unittest.main()
