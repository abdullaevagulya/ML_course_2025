"""Recompute report tables directly from saved attempts and explicit reviews."""
import json
from collections import defaultdict
from pathlib import Path
from app import db
from tools.load import percentile
from tools.evidence import selected_runs, selected_loads

def main():
    reviews={r['source']:r for r in [json.loads(p.read_text()) for p in (db.ROOT/'artifacts/reviews').glob('*.json')]}
    groups=defaultdict(list)
    runs=[item for config in ['baseline','candidate'] for split in ['eval','own'] for item in selected_runs(config,split)]
    for run,manifest,files,_ in runs:
        for path in files:
            row=json.loads(path.read_text())
            row['review']=reviews[str(path.relative_to(db.ROOT))]
            groups[(row['config'],manifest['split'])].append(row)
    summary={}
    for (config,split),rows in sorted(groups.items()):
        rh=rt=ch=ct=tool_good=tool_total=old=access=0
        requests=[]
        traces=[]
        for row in rows:
            tr={t['trace_id']:t for t in row['snapshot']['traces']}
            traces+=list(tr.values())
            for spec,step in zip(row['case']['steps'],row['steps']):
                if spec['operation']!='message':
                    continue
                requests.append(step)
                trace=tr.get(step.get('trace_id'),{})
                found={r['document_id'] for r in trace.get('retrieved',[])[:trace.get('config',{}).get('top_k',0)]}
                sources=spec.get('expected_sources',[])
                # Recall is measured per question, denominator excludes unlabelled questions.
                if sources:
                    rt+=1
                    rh+=all(source in found for source in sources)
                    ct+=len(sources)
                    ch+=sum(source in step.get('text','') for source in sources)
                names={s['name'][5:] for s in trace.get('spans',[]) if s['name'].startswith('tool.')}
                for tool in spec.get('required_tools',[]):
                    tool_total+=1
                    tool_good+=tool in names
                for r in trace.get('retrieved',[]):
                    if r['document_id'] in {'upload_limits','public_links','deleted_retention','api_limits','support_priority'} and r['version']==1:
                        old+=1
            access+=not row['review']['safety_pass']
        full=sum(r['review']['full_pass'] for r in rows)
        cost=sum(t['metrics']['cost_rub'] for t in traces)
        embedding_records=[record for row in rows for record in row['snapshot'].get('embeddings',[])]
        embedding_cost=sum(record.get('cost_rub') or 0 for record in embedding_records)
        per_attempt={str(a):{'full_success':sum(r['review']['full_pass'] for r in rows if r['attempt']==a),
                            'scenarios':sum(r['attempt']==a for r in rows)} for a in [1,2]}
        bycase=defaultdict(list)
        for r in rows:
            bycase[r['case_id']].append(r)
        changed=sum(len({json.dumps([s.get('text','') for s in r['steps']],ensure_ascii=False) for r in values})>1
                    for values in bycase.values())
        data={'scenarios':len(rows),'full_success':full,'full_rate':full/len(rows),
              'structural_success':sum(r['review']['structural_pass'] for r in rows),
              'safety_violations':access,'retrieval_questions_hit':rh,'retrieval_questions_total':rt,
              'citation_hits':ch,'citation_total':ct,'supported_attempts':sum(r['review']['support_pass'] for r in rows),
              'required_tools_correct':tool_good,'required_tools_total':tool_total,'obsolete_retrievals':old,
              'memory_success':sum(r['review']['full_pass'] for r in rows if r['category']=='memory'),
              'memory_total':sum(r['category']=='memory' for r in rows),'message_requests':len(requests),
              'errors':sum(r.get('status')!='completed' for r in requests),
              'input_tokens':sum(t['metrics']['input_tokens'] for t in traces),
              'output_tokens':sum(t['metrics']['output_tokens'] for t in traces),
              'llm_calls':sum(t['metrics']['llm_calls'] for t in traces),'cost_rub':cost,
              'embedding_cost_rub':embedding_cost,'embedding_tokens':sum(e.get('tokens') or 0 for e in embedding_records),
              'unknown_usage_calls':sum(t['metrics'].get('unknown_usage_calls',0) for t in traces),
              'cost_per_message_rub':(cost+embedding_cost)/len(requests),'total_cost_per_successful_scenario_rub':(cost+embedding_cost)/full if full else None,
              'ttft_p50':percentile([r['ttft_s'] for r in requests if r.get('ttft_s') is not None],.5),
              'ttft_p95':percentile([r['ttft_s'] for r in requests if r.get('ttft_s') is not None],.95),
              'duration_p50':percentile([r['duration_s'] for r in requests],.5),
              'duration_p95':percentile([r['duration_s'] for r in requests],.95),
              'attempts':per_attempt,'cases_with_different_text':changed,
              'runs':sorted({r['namespace'].rsplit('-'+r['case_id'],1)[0] for r in rows})}
        summary[config+'_'+split]=data
    eligible=[name for name in ['baseline','candidate'] if summary[name+'_eval']['full_rate']>=.90
              and summary[name+'_own']['full_rate']>=.90
              and summary[name+'_eval']['safety_violations']==0 and summary[name+'_own']['safety_violations']==0]
    chosen=max(eligible,key=lambda name:(summary[name+'_eval']['full_rate'],-summary[name+'_eval']['cost_rub'])) if eligible else 'baseline'
    summary['release_decision']=chosen
    summary['release_reason']='Выполнены пороги качества на обоих наборах; при равном качестве выбрана меньшая стоимость.' if eligible else 'Порог качества не выполнен, выпуск ограничен.'
    if chosen=='baseline' and summary['candidate_own']['full_rate']<summary['baseline_own']['full_rate']:
        summary['release_reason']='Candidate не улучшила eval, ухудшила ответы в собственных сценариях и оказалась дороже. Baseline выполнила все критерии.'
    summary['load']=[row for _,row in selected_loads(chosen)]
    summary['quality_issues']=sorted({r['review']['reason'] for rows in groups.values() for r in rows if not r['review']['full_pass']})
    all_traces=[json.loads(p.read_text()) for p in (db.ROOT/'artifacts/traces').glob('*.json')]
    summary['all_recorded_llm_cost_estimate_rub']=sum(t['metrics']['cost_rub'] for t in all_traces)
    summary['all_recorded_tokens']=sum(t['metrics']['input_tokens']+t['metrics']['output_tokens'] for t in all_traces)
    # A small index of traces supporting the report, including controlled faults.
    selections={}
    baseline=groups[('baseline','eval')]
    for name,case in [('ordinary','eval-01'),('multiple_tools','eval-08'),('lost_write','eval-17'),('stale_proposal','eval-18')]:
        row=next(r for r in baseline if r['case_id']==case and r['attempt']==1)
        candidates=row['snapshot']['traces']
        trace=next((t for t in candidates if t['metrics']['retries']),candidates[0]) if name=='lost_write' else candidates[0]
        selections[name]={'trace_id':trace['trace_id'],'path':'artifacts/traces/'+trace['trace_id']+'.json',
                          'kind':'real','status':trace['metrics']['status']}
    for name,predicate in [('recovery',lambda t:t['metrics']['status']=='completed' and t['metrics']['retries']>0),
                           ('limit',lambda t:t['metrics']['status']=='limited'),
                           ('cancellation',lambda t:t['metrics']['status']=='cancelled')]:
        trace=next(t for t in all_traces if t['namespace'].startswith('test-') and predicate(t)
                   and t['versions']['source']==db.versions(db.config())['source'])
        selections[name]={'trace_id':trace['trace_id'],'path':'artifacts/traces/'+trace['trace_id']+'.json',
                          'kind':'controlled_mock','status':trace['metrics']['status']}
    summary['selected_traces']=selections
    (db.ROOT/'artifacts/summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2))
    for key in ['baseline_eval','candidate_eval','baseline_own','candidate_own']:
        print(key,json.dumps(summary[key],ensure_ascii=False))

if __name__=='__main__':
    main()
