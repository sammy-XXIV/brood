from __future__ import annotations

import argparse
import hashlib
import json
import time
from pathlib import Path

from bench.grade import snapshot
from bench.sprite_grade import SpriteGrader
from brood.genome import load
from brood.ledger import Ledger
from brood.limits import Limits, Refused
from brood.live import LiveRunner, tree_digest
from brood.mating import fingerprint
from brood.sprites_adapter import CLI, connector_url


def main():
    parser=argparse.ArgumentParser(description='Measure a frozen parent on eligible dev tasks; never read held-out descriptions into an agent.')
    parser.add_argument('--cli',default='sprite');parser.add_argument('--org')
    parser.add_argument('--genome',type=Path,required=True);parser.add_argument('--broker',required=True)
    parser.add_argument('--worker',type=Path,required=True);parser.add_argument('--judge',type=Path,required=True)
    parser.add_argument('--manifest',type=Path,required=True);parser.add_argument('--eligibility',type=Path,required=True)
    parser.add_argument('--task-root',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--demo-proof',type=Path);parser.add_argument('--demo-attempt',type=Path)
    parser.add_argument('--birth',action='store_true')
    args=parser.parse_args()
    genome=load(args.genome);genome_hash=fingerprint(genome)
    tasks=[r for r in json.loads(args.manifest.read_text()) if r['split']=='dev']
    if len(tasks)!=16:raise ValueError('exactly sixteen dev tasks required')
    eligibility=json.loads(args.eligibility.read_text())
    if isinstance(eligibility,dict):eligibility=eligibility['tasks']
    eligible={r['id']:r for r in eligibility if r.get('reference_passed') is True}
    cli=CLI(args.cli,args.org);worker=json.loads(args.worker.read_text());judge=json.loads(args.judge.read_text())
    for resource in (worker,judge):
        if cli.get(resource['worker'])['id']!=resource['id']:raise ValueError('resource ownership mismatch')
    ledger=Ledger(Path('.runtime/live-events.jsonl'));limits=Limits(Path('.runtime/live-control'),ledger)
    code={p:hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in ('brood/agent.py','brood/bridge.py','bench/grade.py')}
    registry={'genome_sha256':genome_hash,'code_sha256':code,'token_cap':32000,'timeout':180,'max_steps':20,'seed':0}
    args.output.mkdir(parents=True,exist_ok=True)
    registration=args.output/'registration.json'
    if registration.exists() and json.loads(registration.read_text())!=registry:raise ValueError('dev scoring registration changed')
    registration.write_text(json.dumps(registry,indent=2))
    records=args.output/'attempts.jsonl'
    rows=[json.loads(line) for line in records.read_text().splitlines()] if records.exists() else []
    discovery=json.loads(cli.exec(args.broker,['curl','--fail','--silent','--max-time','20','https://api.sprites.dev/v1/gateway/list']))
    gateway=connector_url(discovery,'openrouter')
    runner=LiveRunner(cli,Path('.'),worker,limits,ledger)
    for task in tasks:
        if task['id'] not in eligible:continue
        task={**task,'source':str(args.task_root/task['id']/'source')}
        digest=tree_digest(snapshot(Path(task['source'])))
        proof=eligible[task['id']]
        if proof.get('source_sha256')!=digest:raise ValueError('eligible dev source hash missing or changed')
        if any(r['task_id']==task['id'] and r.get('complete') and r['source_sha256']==digest for r in rows):continue
        if fingerprint(load(args.genome))!=genome_hash or any(hashlib.sha256(Path(p).read_bytes()).hexdigest()!=h for p,h in code.items()):raise ValueError('frozen dev contestant or runner changed')
        ledger.log('dev_attempt_started',agent=genome.meta['id'],genome_sha256=genome_hash,task_id=task['id'])
        try:
            demo=json.loads(args.demo_proof.read_text()) if args.demo_proof and args.demo_proof.exists() else None
            if demo and demo['task_id']==task['id'] and demo['genome_sha256']==genome_hash:
                attempt=json.loads(args.demo_attempt.read_text())
                if attempt['run_id']!=demo['run_id']:raise ValueError('demo run mismatch')
                grade=demo['grade']
                ledger.log('dev_demo_reused',agent=genome.meta['id'],task_id=task['id'],run_id=attempt['run_id'])
            else:
                attempt=runner.run(genome,task,gateway=gateway,broker=args.broker,transport='exec',purpose='birth' if args.birth else 'dev',registered_dev_ids=[t['id'] for t in tasks])
                grader=SpriteGrader(Path(task['source']),task['targets'],cli=cli,worker=judge['worker'],checkpoint=judge['checkpoint'],limits=limits,ledger=ledger,python=judge['python'])
                deadline=time.monotonic()+600
                while True:
                    try:
                        grade=grader.grade(Path(attempt['candidate']));break
                    except Refused as error:
                        if str(error)!='execution Sprite is busy' or time.monotonic()>=deadline:raise
                        time.sleep(1)
            record={'task_id':task['id'],'kind':task['kind'],'source_sha256':digest,'genome_sha256':genome_hash,'complete':True,'passed':grade['passed'],'attempt':attempt,'grade':grade}
        except Exception as error:
            record={'task_id':task['id'],'source_sha256':digest,'genome_sha256':genome_hash,'complete':False,'error':type(error).__name__}
        with records.open('a',encoding='utf-8') as stream:stream.write(json.dumps(record)+'\n')
        rows.append(record)
        ledger.log('dev_attempt_recorded',agent=genome.meta['id'],**{k:v for k,v in record.items() if k not in ('attempt','grade')})
        print(json.dumps({k:v for k,v in record.items() if k not in ('attempt','grade')}),flush=True)
        if not record['complete']:raise SystemExit('Dev scoring interrupted; preserve all attempts and repair before resuming.')
    required={t['id'] for t in tasks}
    completed={r['task_id']:r for r in rows if r.get('complete') and r['task_id'] in required}
    summary={'genome_sha256':genome_hash,'complete':required<=set(completed),'measured':len(completed),'required':16}
    if summary['complete']:
        summary['scores']={kind:sum(completed[t['id']]['passed'] for t in tasks if t['kind']==kind)/sum(t['kind']==kind for t in tasks) for kind in ('A','B','Mixed')}
    (args.output/'summary.json').write_text(json.dumps(summary,indent=2))
    print(json.dumps(summary),flush=True)


if __name__=='__main__':main()
