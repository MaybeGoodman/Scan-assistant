"""Run from repository root with python tests/benchmark_p1.py. Uses only temporary fixtures."""
from copy import deepcopy
import json, time, tempfile
from pathlib import Path
from test_p1_refine import document, par, phys, graph, generate
from figure_accel import measuring
from figure_components import preflight

def run(trial):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        doc = document(root, count=25, pages=10)
        for i, item in enumerate(doc['figure_task']['figures']):
            kind, facts, dr = deepcopy([par, phys, graph][i%3])
            if kind == 'function':
                a = (i+1)/25
                dr['recipe']['plots'][0]['coefficients'][0] = a
                facts['data_space']['key_points'][0]['point'][1] = 4*a
            item.update(figure_type=kind, understanding=facts, drawing=dr)
        inp = root/'task.json'
        inp.write_text(json.dumps(doc), encoding='utf8')
        for name in (['cold','preview','warm'] if trial != 1 else ['preview','warm','cold']):
            if name=='cold' and (root/'.scan-preflight').exists():
                (root/'.scan-preflight').rename(root/'held')
            with measuring() as stats:
                start = time.perf_counter()
                if name == 'preview':
                    result = preflight(inp, root/name)
                    assert result['ok'], str(result)[:400]
                else:
                    result = generate(doc, root, root/name, mode='redraw')
                    assert all(r['state']=='awaiting_validation' for r in result['records'])
                print(trial,name, round(time.perf_counter()-start,3),stats.get('render',{}).get('calls',0),flush=True)

if __name__ == '__main__':
    for trial in range(3):
        run(trial)
